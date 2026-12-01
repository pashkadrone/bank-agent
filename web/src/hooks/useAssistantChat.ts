import { useCallback, useRef, useState } from 'react'
import { api } from '../api'
import type { DraftDecision } from '../components/DraftSheet'
import type { PendingOtp } from '../components/OtpSheet'
import type { AgentResponse, PaymentDraft, ResponseKind } from '../types'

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

export interface AssistantChatState {
  messages: ChatMessage[]
  busy: boolean
  pendingDraft: PendingDraft | null
  pendingOtp: PendingOtp | null
  decisions: Record<string, DraftDecision>
  send: (text: string) => void
  decide: (messageId: string, draft: PaymentDraft, approved: boolean) => void
  submitOtp: (code: string) => void
  resendOtp: () => void
  cancelOtp: () => void
  explain: () => void
}

export function useAssistantChat(clientId: number): AssistantChatState {
  const [sessionId] = useState(() => crypto.randomUUID())
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [busy, setBusy] = useState(false)
  const [pendingDraft, setPendingDraft] = useState<PendingDraft | null>(null)
  const [pendingOtp, setPendingOtp] = useState<PendingOtp | null>(null)
  const [decisions, setDecisions] = useState<Record<string, DraftDecision>>({})
  const busyRef = useRef(false)
  const decidedRef = useRef<Set<string>>(new Set())
  const pendingOtpRef = useRef<PendingOtp | null>(null)

  const setOtpState = useCallback((next: PendingOtp | null | ((prev: PendingOtp | null) => PendingOtp | null)) => {
    setPendingOtp((prev) => {
      const resolved = typeof next === 'function' ? next(prev) : next
      pendingOtpRef.current = resolved
      return resolved
    })
  }, [])

  const appendAssistant = useCallback((resp: AgentResponse) => {
    const id = crypto.randomUUID()
    setMessages((prev) => [
      ...prev,
      {
        id,
        role: 'assistant',
        text: resp.text,
        kind: resp.kind,
        response: resp,
      },
    ])
    return id
  }, [])

  const appendOfflineError = useCallback(() => {
    setMessages((prev) => [
      ...prev,
      {
        id: crypto.randomUUID(),
        role: 'assistant',
        text: 'Помощник временно недоступен. Проверьте соединение с сервером и попробуйте снова.',
        kind: 'error',
      },
    ])
  }, [])

  const send = useCallback(
    (rawText: string) => {
      const text = rawText.trim()
      if (!text || busyRef.current) return
      busyRef.current = true
      setBusy(true)
      setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: 'user', text }])

      void api
        .chat(sessionId, clientId, text)
        .then((resp) => {
          const msgId = appendAssistant(resp)
          if (resp.kind === 'confirmation_required' && resp.draft) {
            setPendingDraft({ messageId: msgId, draft: resp.draft })
          } else if (resp.kind === 'otp_required' && resp.otp && pendingOtpRef.current) {
            setOtpState((prev) =>
              prev
                ? { ...prev, challenge: resp.otp!, errorText: resp.text, errorSeq: prev.errorSeq + 1 }
                : null,
            )
          }
        })
        .catch(appendOfflineError)
        .finally(() => {
          busyRef.current = false
          setBusy(false)
        })
    },
    [appendAssistant, appendOfflineError, clientId, sessionId, setOtpState],
  )

  const decide = useCallback(
    (messageId: string, draft: PaymentDraft, approved: boolean) => {
      if (decidedRef.current.has(messageId) || busyRef.current) return // защита от двойного нажатия
      decidedRef.current.add(messageId)
      setPendingDraft((current) => (current?.messageId === messageId ? null : current))

      if (!approved) {
        setDecisions((prev) => ({ ...prev, [messageId]: 'cancelled' }))
      }

      busyRef.current = true
      setBusy(true)
      void api
        .confirm(sessionId, draft.draft_id, approved)
        .then((resp) => {
          if (approved && resp.kind === 'otp_required' && resp.otp) {
            appendAssistant(resp)
            setOtpState({
              messageId,
              draft,
              challenge: resp.otp,
              errorText: null,
              errorSeq: 0,
              pushSeq: 1,
            })
          } else {
            appendAssistant(resp)
            if (approved) {
              setDecisions((prev) => ({
                ...prev,
                [messageId]: resp.kind === 'error' ? 'cancelled' : 'approved',
              }))
            }
          }
        })
        .catch(() => {
          appendOfflineError()
          if (approved) {
            setDecisions((prev) => ({ ...prev, [messageId]: 'cancelled' }))
          }
        })
        .finally(() => {
          busyRef.current = false
          setBusy(false)
        })
    },
    [appendAssistant, appendOfflineError, sessionId, setOtpState],
  )

  const submitOtp = useCallback(
    (code: string) => {
      const current = pendingOtpRef.current
      if (!current || busyRef.current) return
      busyRef.current = true
      setBusy(true)

      void api
        .confirm(sessionId, current.draft.draft_id, true, code)
        .then((resp) => {
          if (resp.kind === 'otp_required' && resp.otp) {
            setOtpState((prev) =>
              prev
                ? {
                    ...prev,
                    challenge: resp.otp!,
                    errorText: resp.text,
                    errorSeq: prev.errorSeq + 1,
                  }
                : null,
            )
            return
          }
          setOtpState(null)
          appendAssistant(resp)
          setDecisions((prev) => ({
            ...prev,
            [current.messageId]: resp.kind === 'error' ? 'cancelled' : 'approved',
          }))
        })
        .catch(() => {
          setOtpState((prev) =>
            prev
              ? {
                  ...prev,
                  errorText: 'Помощник временно недоступен. Попробуйте ввести код ещё раз.',
                  errorSeq: prev.errorSeq + 1,
                }
              : null,
          )
        })
        .finally(() => {
          busyRef.current = false
          setBusy(false)
        })
    },
    [appendAssistant, sessionId, setOtpState],
  )

  const resendOtp = useCallback(() => {
    const current = pendingOtpRef.current
    if (!current || busyRef.current) return
    busyRef.current = true
    setBusy(true)

    void api
      .confirm(sessionId, current.draft.draft_id, true)
      .then((resp) => {
        if (resp.kind === 'otp_required' && resp.otp) {
          setOtpState((prev) =>
            prev
              ? {
                  ...prev,
                  challenge: resp.otp!,
                  errorText: null,
                  pushSeq: prev.pushSeq + 1,
                }
              : null,
          )
          return
        }
        setOtpState(null)
        appendAssistant(resp)
        setDecisions((prev) => ({
          ...prev,
          [current.messageId]: resp.kind === 'error' ? 'cancelled' : 'approved',
        }))
      })
      .catch(() => {
        setOtpState((prev) =>
          prev
            ? {
                ...prev,
                errorText: 'Не удалось отправить код повторно. Попробуйте ещё раз.',
                errorSeq: prev.errorSeq + 1,
              }
            : null,
        )
      })
      .finally(() => {
        busyRef.current = false
        setBusy(false)
      })
  }, [appendAssistant, sessionId, setOtpState])

  const cancelOtp = useCallback(() => {
    const current = pendingOtpRef.current
    if (!current || busyRef.current) return
    setOtpState(null)
    setDecisions((prev) => ({ ...prev, [current.messageId]: 'cancelled' }))
    busyRef.current = true
    setBusy(true)

    void api
      .confirm(sessionId, current.draft.draft_id, false)
      .then((resp) => {
        appendAssistant(resp)
      })
      .catch(appendOfflineError)
      .finally(() => {
        busyRef.current = false
        setBusy(false)
      })
  }, [appendAssistant, appendOfflineError, sessionId, setOtpState])

  const explain = useCallback(() => {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: 'user', text: 'Почему ты так решил?' }])

    void api
      .explain(sessionId)
      .then((resp) => {
        appendAssistant(resp)
      })
      .catch(appendOfflineError)
      .finally(() => {
        busyRef.current = false
        setBusy(false)
      })
  }, [appendAssistant, appendOfflineError, sessionId])

  return {
    messages,
    busy,
    pendingDraft,
    pendingOtp,
    decisions,
    send,
    decide,
    submitOtp,
    resendOtp,
    cancelOtp,
    explain,
  }
}
