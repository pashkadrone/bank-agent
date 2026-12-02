import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { DraftDecision } from '../components/DraftSheet'
import type { PendingOtp } from '../components/OtpSheet'
import type { AgentResponse, PaymentDraft, ResponseKind } from '../types'
import { newId } from '../utils/id'

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  kind?: ResponseKind
  response?: AgentResponse
}

export interface PendingDraft {
  messageId: string
  draft: PaymentDraft
}

export interface ChatThread {
  id: string
  sessionId: string
  messages: ChatMessage[]
  pendingDraft: PendingDraft | null
  pendingOtp: PendingOtp | null
  decisions: Record<string, DraftDecision>
  updatedAt: string
}

interface ClientThreadBucket {
  threads: ChatThread[]
  activeId: string
}

export interface AssistantChatState {
  messages: ChatMessage[]
  busy: boolean
  pendingDraft: PendingDraft | null
  pendingOtp: PendingOtp | null
  decisions: Record<string, DraftDecision>
  threads: ChatThread[]
  activeThreadId: string
  send: (text: string) => void
  decide: (messageId: string, draft: PaymentDraft, approved: boolean) => void
  submitOtp: (code: string) => void
  resendOtp: () => void
  cancelOtp: () => void
  explain: () => void
  newChat: () => void
  selectChat: (threadId: string) => void
}

function formatTimeNow(): string {
  const now = new Date()
  const hh = String(now.getHours()).padStart(2, '0')
  const mm = String(now.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

function createEmptyThread(): ChatThread {
  return {
    id: newId(),
    sessionId: newId(),
    messages: [],
    pendingDraft: null,
    pendingOtp: null,
    decisions: {},
    updatedAt: formatTimeNow(),
  }
}

function createInitialBucket(): ClientThreadBucket {
  const initial = createEmptyThread()
  return { threads: [initial], activeId: initial.id }
}

export function useAssistantChat(clientId: number): AssistantChatState {
  const [buckets, setBuckets] = useState<Record<number, ClientThreadBucket>>(() => ({
    [clientId]: createInitialBucket(),
  }))
  const [busyByThread, setBusyByThread] = useState<Record<string, boolean>>({})

  const bucketsRef = useRef<Record<number, ClientThreadBucket>>(buckets)
  const busyRef = useRef<Set<string>>(new Set())
  const decidedRef = useRef<Set<string>>(new Set())

  // Гарантируем, что у нового clientId всегда есть хотя бы один диалог
  useEffect(() => {
    if (bucketsRef.current[clientId]) return
    const fresh = createInitialBucket()
    const next = { ...bucketsRef.current, [clientId]: fresh }
    bucketsRef.current = next
    setBuckets(next)
  }, [clientId])

  const setThreadBusy = useCallback((threadId: string, value: boolean) => {
    if (value) {
      busyRef.current.add(threadId)
    } else {
      busyRef.current.delete(threadId)
    }
    setBusyByThread((prev) => ({ ...prev, [threadId]: value }))
  }, [])

  const updateThread = useCallback(
    (targetClientId: number, threadId: string, updater: (thread: ChatThread) => ChatThread) => {
      setBuckets((prev) => {
        const bucket = prev[targetClientId]
        if (!bucket) return prev
        let changed = false
        const nextThreads = bucket.threads.map((thread) => {
          if (thread.id !== threadId) return thread
          changed = true
          return updater(thread)
        })
        if (!changed) return prev
        const next = {
          ...prev,
          [targetClientId]: { ...bucket, threads: nextThreads },
        }
        bucketsRef.current = next
        return next
      })
    },
    [],
  )

  const getActiveContext = useCallback((): { clientId: number; thread: ChatThread } => {
    const existing = bucketsRef.current[clientId]
    if (existing) {
      const found = existing.threads.find((t) => t.id === existing.activeId) ?? existing.threads[0]
      if (found) return { clientId, thread: found }
    }
    const fresh = createInitialBucket()
    const next = { ...bucketsRef.current, [clientId]: fresh }
    bucketsRef.current = next
    setBuckets(next)
    return { clientId, thread: fresh.threads[0] }
  }, [clientId])

  const appendAssistant = useCallback(
    (targetClientId: number, threadId: string, resp: AgentResponse): string => {
      const id = newId()
      const now = formatTimeNow()
      updateThread(targetClientId, threadId, (thread) => ({
        ...thread,
        updatedAt: now,
        messages: [
          ...thread.messages,
          {
            id,
            role: 'assistant',
            text: resp.text,
            kind: resp.kind,
            response: resp,
          },
        ],
      }))
      return id
    },
    [updateThread],
  )

  const appendOfflineError = useCallback(
    (targetClientId: number, threadId: string) => {
      const now = formatTimeNow()
      updateThread(targetClientId, threadId, (thread) => ({
        ...thread,
        updatedAt: now,
        messages: [
          ...thread.messages,
          {
            id: newId(),
            role: 'assistant',
            text: 'Помощник временно недоступен. Проверьте соединение с сервером и попробуйте снова.',
            kind: 'error',
          },
        ],
      }))
    },
    [updateThread],
  )

  const send = useCallback(
    (rawText: string) => {
      const text = rawText.trim()
      if (!text) return
      const { clientId: targetClientId, thread } = getActiveContext()
      if (busyRef.current.has(thread.id)) return

      setThreadBusy(thread.id, true)
      const now = formatTimeNow()
      updateThread(targetClientId, thread.id, (curr) => ({
        ...curr,
        updatedAt: now,
        messages: [...curr.messages, { id: newId(), role: 'user', text }],
      }))

      void api
        .chat(thread.sessionId, targetClientId, text)
        .then((resp) => {
          const msgId = appendAssistant(targetClientId, thread.id, resp)
          if (resp.kind === 'confirmation_required' && resp.draft) {
            updateThread(targetClientId, thread.id, (curr) => ({
              ...curr,
              pendingDraft: { messageId: msgId, draft: resp.draft! },
            }))
          } else if (resp.kind === 'otp_required' && resp.otp) {
            updateThread(targetClientId, thread.id, (curr) =>
              curr.pendingOtp
                ? {
                    ...curr,
                    pendingOtp: {
                      ...curr.pendingOtp,
                      challenge: resp.otp!,
                      errorText: resp.text,
                      errorSeq: curr.pendingOtp.errorSeq + 1,
                    },
                  }
                : curr,
            )
          }
        })
        .catch(() => appendOfflineError(targetClientId, thread.id))
        .finally(() => {
          setThreadBusy(thread.id, false)
        })
    },
    [appendAssistant, appendOfflineError, getActiveContext, setThreadBusy, updateThread],
  )

  const decide = useCallback(
    (messageId: string, draft: PaymentDraft, approved: boolean) => {
      const { clientId: targetClientId, thread } = getActiveContext()
      if (decidedRef.current.has(messageId) || busyRef.current.has(thread.id)) return // защита от двойного нажатия
      decidedRef.current.add(messageId)

      updateThread(targetClientId, thread.id, (curr) => ({
        ...curr,
        pendingDraft: curr.pendingDraft?.messageId === messageId ? null : curr.pendingDraft,
        decisions: approved ? curr.decisions : { ...curr.decisions, [messageId]: 'cancelled' },
      }))

      setThreadBusy(thread.id, true)
      void api
        .confirm(thread.sessionId, draft.draft_id, approved)
        .then((resp) => {
          if (approved && resp.kind === 'otp_required' && resp.otp) {
            appendAssistant(targetClientId, thread.id, resp)
            updateThread(targetClientId, thread.id, (curr) => ({
              ...curr,
              pendingOtp: {
                messageId,
                draft,
                challenge: resp.otp!,
                errorText: null,
                errorSeq: 0,
                pushSeq: 1,
              },
            }))
          } else {
            appendAssistant(targetClientId, thread.id, resp)
            if (approved) {
              updateThread(targetClientId, thread.id, (curr) => ({
                ...curr,
                decisions: {
                  ...curr.decisions,
                  [messageId]: resp.kind === 'error' ? 'cancelled' : 'approved',
                },
              }))
            }
          }
        })
        .catch(() => {
          appendOfflineError(targetClientId, thread.id)
          if (approved) {
            updateThread(targetClientId, thread.id, (curr) => ({
              ...curr,
              decisions: { ...curr.decisions, [messageId]: 'cancelled' },
            }))
          }
        })
        .finally(() => {
          setThreadBusy(thread.id, false)
        })
    },
    [appendAssistant, appendOfflineError, getActiveContext, setThreadBusy, updateThread],
  )

  const submitOtp = useCallback(
    (code: string) => {
      const { clientId: targetClientId, thread } = getActiveContext()
      const currentOtp = thread.pendingOtp
      if (!currentOtp || busyRef.current.has(thread.id)) return

      setThreadBusy(thread.id, true)
      void api
        .confirm(thread.sessionId, currentOtp.draft.draft_id, true, code)
        .then((resp) => {
          if (resp.kind === 'otp_required' && resp.otp) {
            updateThread(targetClientId, thread.id, (curr) =>
              curr.pendingOtp
                ? {
                    ...curr,
                    pendingOtp: {
                      ...curr.pendingOtp,
                      challenge: resp.otp!,
                      errorText: resp.text,
                      errorSeq: curr.pendingOtp.errorSeq + 1,
                    },
                  }
                : curr,
            )
            return
          }
          appendAssistant(targetClientId, thread.id, resp)
          updateThread(targetClientId, thread.id, (curr) => ({
            ...curr,
            pendingOtp: null,
            decisions: {
              ...curr.decisions,
              [currentOtp.messageId]: resp.kind === 'error' ? 'cancelled' : 'approved',
            },
          }))
        })
        .catch(() => {
          updateThread(targetClientId, thread.id, (curr) =>
            curr.pendingOtp
              ? {
                  ...curr,
                  pendingOtp: {
                    ...curr.pendingOtp,
                    errorText: 'Помощник временно недоступен. Попробуйте ввести код ещё раз.',
                    errorSeq: curr.pendingOtp.errorSeq + 1,
                  },
                }
              : curr,
          )
        })
        .finally(() => {
          setThreadBusy(thread.id, false)
        })
    },
    [appendAssistant, getActiveContext, setThreadBusy, updateThread],
  )

  const resendOtp = useCallback(() => {
    const { clientId: targetClientId, thread } = getActiveContext()
    const currentOtp = thread.pendingOtp
    if (!currentOtp || busyRef.current.has(thread.id)) return

    setThreadBusy(thread.id, true)
    void api
      .confirm(thread.sessionId, currentOtp.draft.draft_id, true)
      .then((resp) => {
        if (resp.kind === 'otp_required' && resp.otp) {
          updateThread(targetClientId, thread.id, (curr) =>
            curr.pendingOtp
              ? {
                  ...curr,
                  pendingOtp: {
                    ...curr.pendingOtp,
                    challenge: resp.otp!,
                    errorText: null,
                    pushSeq: curr.pendingOtp.pushSeq + 1,
                  },
                }
              : curr,
          )
          return
        }
        appendAssistant(targetClientId, thread.id, resp)
        updateThread(targetClientId, thread.id, (curr) => ({
          ...curr,
          pendingOtp: null,
          decisions: {
            ...curr.decisions,
            [currentOtp.messageId]: resp.kind === 'error' ? 'cancelled' : 'approved',
          },
        }))
      })
      .catch(() => {
        updateThread(targetClientId, thread.id, (curr) =>
          curr.pendingOtp
            ? {
                ...curr,
                pendingOtp: {
                  ...curr.pendingOtp,
                  errorText: 'Не удалось отправить код повторно. Попробуйте ещё раз.',
                  errorSeq: curr.pendingOtp.errorSeq + 1,
                },
              }
            : curr,
        )
      })
      .finally(() => {
        setThreadBusy(thread.id, false)
      })
  }, [appendAssistant, getActiveContext, setThreadBusy, updateThread])

  const cancelOtp = useCallback(() => {
    const { clientId: targetClientId, thread } = getActiveContext()
    const currentOtp = thread.pendingOtp
    if (!currentOtp || busyRef.current.has(thread.id)) return

    updateThread(targetClientId, thread.id, (curr) => ({
      ...curr,
      pendingOtp: null,
      decisions: { ...curr.decisions, [currentOtp.messageId]: 'cancelled' },
    }))
    setThreadBusy(thread.id, true)

    void api
      .confirm(thread.sessionId, currentOtp.draft.draft_id, false)
      .then((resp) => {
        appendAssistant(targetClientId, thread.id, resp)
      })
      .catch(() => appendOfflineError(targetClientId, thread.id))
      .finally(() => {
        setThreadBusy(thread.id, false)
      })
  }, [appendAssistant, appendOfflineError, getActiveContext, setThreadBusy, updateThread])

  const explain = useCallback(() => {
    const { clientId: targetClientId, thread } = getActiveContext()
    if (busyRef.current.has(thread.id)) return

    setThreadBusy(thread.id, true)
    const now = formatTimeNow()
    updateThread(targetClientId, thread.id, (curr) => ({
      ...curr,
      updatedAt: now,
      messages: [...curr.messages, { id: newId(), role: 'user', text: 'Почему ты так решил?' }],
    }))

    void api
      .explain(thread.sessionId)
      .then((resp) => {
        appendAssistant(targetClientId, thread.id, resp)
      })
      .catch(() => appendOfflineError(targetClientId, thread.id))
      .finally(() => {
        setThreadBusy(thread.id, false)
      })
  }, [appendAssistant, appendOfflineError, getActiveContext, setThreadBusy, updateThread])

  const newChat = useCallback(() => {
    setBuckets((prev) => {
      const bucket = prev[clientId] ?? createInitialBucket()
      const current = bucket.threads.find((t) => t.id === bucket.activeId) ?? bucket.threads[0]
      // Если текущий чат уже пустой — остаёмся в нём
      if (current && current.messages.length === 0) {
        if (prev[clientId]) return prev
        const next = { ...prev, [clientId]: bucket }
        bucketsRef.current = next
        return next
      }
      const fresh = createEmptyThread()
      const nextBucket: ClientThreadBucket = {
        threads: [fresh, ...bucket.threads],
        activeId: fresh.id,
      }
      const next = { ...prev, [clientId]: nextBucket }
      bucketsRef.current = next
      return next
    })
  }, [clientId])

  const selectChat = useCallback(
    (threadId: string) => {
      setBuckets((prev) => {
        const bucket = prev[clientId]
        if (!bucket || !bucket.threads.some((t) => t.id === threadId)) return prev
        const next = {
          ...prev,
          [clientId]: { ...bucket, activeId: threadId },
        }
        bucketsRef.current = next
        return next
      })
    },
    [clientId],
  )

  const currentBucket = buckets[clientId]
  const threads = currentBucket?.threads ?? []
  const activeThread =
    threads.find((t) => t.id === currentBucket?.activeId) ?? threads[0] ?? null

  return {
    messages: activeThread?.messages ?? [],
    busy: activeThread ? Boolean(busyByThread[activeThread.id]) : false,
    pendingDraft: activeThread?.pendingDraft ?? null,
    pendingOtp: activeThread?.pendingOtp ?? null,
    decisions: activeThread?.decisions ?? {},
    threads,
    activeThreadId: activeThread?.id ?? '',
    send,
    decide,
    submitOtp,
    resendOtp,
    cancelOtp,
    explain,
    newChat,
    selectChat,
  }
}
