import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { DraftDecision } from '../components/DraftSheet'
import type { PendingOtp } from '../components/OtpSheet'
import type {
  AgentResponse,
  Basis,
  PaymentDraft,
  ResponseKind,
  StepKind,
  TraceStep,
} from '../types'
import { newId } from '../utils/id'

const STORAGE_KEY = 'bank-agent:chats:v1'
const STORAGE_VERSION = 1
const MAX_THREADS_PER_CLIENT = 30
const MAX_MESSAGES_PER_THREAD = 200
const SAVE_DEBOUNCE_MS = 300

const VALID_RESPONSE_KINDS = new Set<ResponseKind>([
  'answer',
  'clarification',
  'confirmation_required',
  'otp_required',
  'error',
])

const VALID_STEP_KINDS = new Set<StepKind>([
  'intent',
  'clarify',
  'api_call',
  'validation',
  'calculation',
  'decision',
  'confirmation',
  'error',
])

const VALID_BASES = new Set<Basis>(['fact', 'assumption', 'gap', 'user'])

function isPaymentSignedResponse(resp: AgentResponse): boolean {
  if (resp.kind !== 'answer') return false
  if (resp.trace?.some((s) => s.title === 'Подписал платёж' || s.source?.endsWith('/sign'))) {
    return true
  }
  return resp.text.includes('Платёж подписан и передан в банк')
}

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
  title?: string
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

interface StoredAgentResponse {
  kind: ResponseKind
  text: string
  trace: TraceStep[]
  draft: PaymentDraft | null
  suggestions: string[]
  request_id: string | null
}

interface StoredChatMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  kind?: ResponseKind
  response?: StoredAgentResponse
}

interface StoredThread {
  id: string
  sessionId: string
  title: string
  updatedAt: string
  messages: StoredChatMessage[]
  decisions: Record<string, DraftDecision>
}

interface StoredClientBucket {
  threads: StoredThread[]
  activeId: string
}

interface StoredPayload {
  version: typeof STORAGE_VERSION
  clients: Record<string, StoredClientBucket>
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
  deleteChat: (threadId: string) => void
  clearChats: () => void
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function formatTimeNow(): string {
  const now = new Date()
  const hh = String(now.getHours()).padStart(2, '0')
  const mm = String(now.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

function deriveThreadTitle(thread: Pick<ChatThread, 'messages' | 'pendingDraft' | 'pendingOtp'>): string {
  const pending = thread.pendingOtp?.draft ?? thread.pendingDraft?.draft
  if (pending?.recipient_name.trim()) {
    return pending.recipient_name.trim()
  }
  for (let i = thread.messages.length - 1; i >= 0; i--) {
    const recipient = thread.messages[i].response?.draft?.recipient_name.trim()
    if (recipient) return recipient
  }
  const firstUser = thread.messages.find((m) => m.role === 'user')?.text.trim()
  if (firstUser) {
    return firstUser.length <= 28 ? firstUser : `${firstUser.slice(0, 28).trimEnd()}…`
  }
  return 'Новый диалог'
}

function createEmptyThread(): ChatThread {
  return {
    id: newId(),
    sessionId: newId(),
    title: 'Новый диалог',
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

function trimMessagesAndDecisions(
  messages: ChatMessage[],
  decisions: Record<string, DraftDecision>,
): { messages: ChatMessage[]; decisions: Record<string, DraftDecision> } {
  const trimmedMessages =
    messages.length > MAX_MESSAGES_PER_THREAD
      ? messages.slice(-MAX_MESSAGES_PER_THREAD)
      : messages
  const messageIds = new Set(trimmedMessages.map((m) => m.id))
  const trimmedDecisions: Record<string, DraftDecision> = {}
  for (const [msgId, decision] of Object.entries(decisions)) {
    if (messageIds.has(msgId) && (decision === 'approved' || decision === 'cancelled')) {
      trimmedDecisions[msgId] = decision
    }
  }
  return { messages: trimmedMessages, decisions: trimmedDecisions }
}

function sanitizeDraft(raw: unknown): PaymentDraft | null {
  if (!isRecord(raw)) return null
  if (
    typeof raw.draft_id !== 'string' ||
    typeof raw.client_id !== 'number' ||
    !Number.isFinite(raw.client_id) ||
    typeof raw.payer_account !== 'string' ||
    typeof raw.amount !== 'string' ||
    typeof raw.currency !== 'string' ||
    typeof raw.recipient_name !== 'string' ||
    typeof raw.recipient_unp !== 'string' ||
    typeof raw.recipient_account !== 'string' ||
    typeof raw.purpose !== 'string'
  ) {
    return null
  }
  return {
    draft_id: raw.draft_id,
    client_id: raw.client_id,
    payer_account: raw.payer_account,
    amount: raw.amount,
    currency: raw.currency,
    recipient_name: raw.recipient_name,
    recipient_unp: raw.recipient_unp,
    recipient_account: raw.recipient_account,
    recipient_bank: typeof raw.recipient_bank === 'string' ? raw.recipient_bank : null,
    purpose: raw.purpose,
    based_on_document_id:
      typeof raw.based_on_document_id === 'number' && Number.isFinite(raw.based_on_document_id)
        ? raw.based_on_document_id
        : null,
    warnings: Array.isArray(raw.warnings)
      ? raw.warnings.filter((w): w is string => typeof w === 'string')
      : [],
  }
}

function sanitizeTraceStep(raw: unknown): TraceStep | null {
  if (!isRecord(raw)) return null
  if (
    typeof raw.n !== 'number' ||
    !Number.isFinite(raw.n) ||
    typeof raw.kind !== 'string' ||
    !VALID_STEP_KINDS.has(raw.kind as StepKind) ||
    typeof raw.title !== 'string' ||
    typeof raw.detail !== 'string' ||
    typeof raw.basis !== 'string' ||
    !VALID_BASES.has(raw.basis as Basis)
  ) {
    return null
  }
  return {
    n: raw.n,
    kind: raw.kind as StepKind,
    title: raw.title,
    detail: raw.detail,
    basis: raw.basis as Basis,
    source: typeof raw.source === 'string' ? raw.source : null,
    http_status:
      typeof raw.http_status === 'number' && Number.isFinite(raw.http_status)
        ? raw.http_status
        : null,
    data: isRecord(raw.data) ? raw.data : {},
  }
}

function sanitizeResponseForStorage(resp: AgentResponse): StoredAgentResponse {
  // Намеренно НЕ сохраняем otp (challenge / demo_code / phone_masked) в localStorage.
  return {
    kind: resp.kind,
    text: resp.text,
    trace: resp.trace,
    draft: resp.draft,
    suggestions: resp.suggestions,
    request_id: resp.request_id,
  }
}

function parseStoredResponse(raw: unknown): AgentResponse | undefined {
  if (!isRecord(raw)) return undefined
  if (
    typeof raw.kind !== 'string' ||
    !VALID_RESPONSE_KINDS.has(raw.kind as ResponseKind) ||
    typeof raw.text !== 'string'
  ) {
    return undefined
  }
  const trace: TraceStep[] = Array.isArray(raw.trace)
    ? raw.trace.map(sanitizeTraceStep).filter((s): s is TraceStep => s !== null)
    : []
  const suggestions = Array.isArray(raw.suggestions)
    ? raw.suggestions.filter((s): s is string => typeof s === 'string')
    : []
  const draft = raw.draft === null || raw.draft === undefined ? null : sanitizeDraft(raw.draft)

  return {
    kind: raw.kind as ResponseKind,
    text: raw.text,
    trace,
    draft,
    // otp сознательно никогда не восстанавливаем из localStorage
    suggestions,
    request_id: typeof raw.request_id === 'string' ? raw.request_id : null,
  }
}

function parseStoredMessage(raw: unknown): ChatMessage | null {
  if (!isRecord(raw)) return null
  if (
    typeof raw.id !== 'string' ||
    !raw.id.trim() ||
    (raw.role !== 'user' && raw.role !== 'assistant') ||
    typeof raw.text !== 'string'
  ) {
    return null
  }
  const kind =
    typeof raw.kind === 'string' && VALID_RESPONSE_KINDS.has(raw.kind as ResponseKind)
      ? (raw.kind as ResponseKind)
      : undefined
  const response = raw.response !== undefined ? parseStoredResponse(raw.response) : undefined
  return {
    id: raw.id,
    role: raw.role,
    text: raw.text,
    ...(kind ? { kind } : {}),
    ...(response ? { response } : {}),
  }
}

function parseStoredThread(raw: unknown): ChatThread | null {
  if (!isRecord(raw)) return null
  if (
    typeof raw.id !== 'string' ||
    !raw.id.trim() ||
    typeof raw.sessionId !== 'string' ||
    !raw.sessionId.trim() ||
    typeof raw.updatedAt !== 'string' ||
    !Array.isArray(raw.messages)
  ) {
    return null
  }
  const parsedMessages = raw.messages
    .map(parseStoredMessage)
    .filter((m): m is ChatMessage => m !== null)
  const rawDecisions: Record<string, DraftDecision> = {}
  if (isRecord(raw.decisions)) {
    for (const [msgId, val] of Object.entries(raw.decisions)) {
      if (val === 'approved' || val === 'cancelled') {
        rawDecisions[msgId] = val
      }
    }
  }
  const { messages, decisions } = trimMessagesAndDecisions(parsedMessages, rawDecisions)
  const title =
    typeof raw.title === 'string' && raw.title.trim()
      ? raw.title.trim()
      : deriveThreadTitle({ messages, pendingDraft: null, pendingOtp: null })

  return {
    id: raw.id,
    sessionId: raw.sessionId,
    title,
    messages,
    // После перезагрузки шторки подтверждения и SMS-кода никогда не открываются сами.
    pendingDraft: null,
    pendingOtp: null,
    decisions,
    updatedAt: raw.updatedAt || formatTimeNow(),
  }
}

function loadBucketsFromStorage(initialClientId: number): Record<number, ClientThreadBucket> {
  const fallback: Record<number, ClientThreadBucket> = {
    [initialClientId]: createInitialBucket(),
  }
  if (typeof window === 'undefined' || !window.localStorage) {
    return fallback
  }
  try {
    const rawText = window.localStorage.getItem(STORAGE_KEY)
    if (!rawText) return fallback
    const parsed: unknown = JSON.parse(rawText)
    if (!isRecord(parsed) || parsed.version !== STORAGE_VERSION || !isRecord(parsed.clients)) {
      return fallback
    }
    const loaded: Record<number, ClientThreadBucket> = {}
    for (const [rawClientId, rawBucket] of Object.entries(parsed.clients)) {
      const parsedClientId = Number(rawClientId)
      if (!Number.isInteger(parsedClientId) || parsedClientId <= 0 || !isRecord(rawBucket)) {
        continue
      }
      if (!Array.isArray(rawBucket.threads)) continue
      const seenIds = new Set<string>()
      const validThreads: ChatThread[] = []
      for (const item of rawBucket.threads) {
        const thread = parseStoredThread(item)
        if (!thread || seenIds.has(thread.id)) continue
        seenIds.add(thread.id)
        validThreads.push(thread)
        if (validThreads.length >= MAX_THREADS_PER_CLIENT) break
      }
      if (validThreads.length === 0) continue
      const activeId =
        typeof rawBucket.activeId === 'string' && validThreads.some((t) => t.id === rawBucket.activeId)
          ? rawBucket.activeId
          : validThreads[0].id
      loaded[parsedClientId] = { threads: validThreads, activeId }
    }
    if (!loaded[initialClientId]) {
      loaded[initialClientId] = createInitialBucket()
    }
    return loaded
  } catch {
    return fallback
  }
}

function serializeBuckets(buckets: Record<number, ClientThreadBucket>): StoredPayload {
  const clients: Record<string, StoredClientBucket> = {}
  for (const [rawClientId, bucket] of Object.entries(buckets)) {
    const limitedThreads = bucket.threads.slice(0, MAX_THREADS_PER_CLIENT)
    const serializedThreads: StoredThread[] = limitedThreads.map((thread) => {
      const { messages, decisions } = trimMessagesAndDecisions(thread.messages, thread.decisions)
      return {
        id: thread.id,
        sessionId: thread.sessionId,
        title: deriveThreadTitle(thread),
        updatedAt: thread.updatedAt,
        messages: messages.map((m) => ({
          id: m.id,
          role: m.role,
          text: m.text,
          ...(m.kind ? { kind: m.kind } : {}),
          ...(m.response ? { response: sanitizeResponseForStorage(m.response) } : {}),
        })),
        decisions,
      }
    })
    if (serializedThreads.length === 0) continue
    const activeId = serializedThreads.some((t) => t.id === bucket.activeId)
      ? bucket.activeId
      : serializedThreads[0].id
    clients[rawClientId] = {
      threads: serializedThreads,
      activeId,
    }
  }
  return {
    version: STORAGE_VERSION,
    clients,
  }
}

function writeBucketsToStorage(buckets: Record<number, ClientThreadBucket>): void {
  if (typeof window === 'undefined' || !window.localStorage) return
  try {
    const payload = serializeBuckets(buckets)
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(payload))
  } catch {
    // Тихо игнорируем переполнение квоты или запрет localStorage
  }
}

function collectInitialDecidedIds(buckets: Record<number, ClientThreadBucket>): Set<string> {
  const decided = new Set<string>()
  for (const bucket of Object.values(buckets)) {
    for (const thread of bucket.threads) {
      for (const msgId of Object.keys(thread.decisions)) {
        decided.add(msgId)
      }
    }
  }
  return decided
}

export function useAssistantChat(clientId: number): AssistantChatState {
  const [buckets, setBuckets] = useState<Record<number, ClientThreadBucket>>(() =>
    loadBucketsFromStorage(clientId),
  )
  const [busyByThread, setBusyByThread] = useState<Record<string, boolean>>({})

  const bucketsRef = useRef<Record<number, ClientThreadBucket>>(buckets)
  const busyRef = useRef<Set<string>>(new Set())
  const decidedRef = useRef<Set<string>>(collectInitialDecidedIds(buckets))
  const saveTimerRef = useRef<number | null>(null)
  const dirtyRef = useRef(false)

  const persistNow = useCallback((snapshot: Record<number, ClientThreadBucket>) => {
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current)
      saveTimerRef.current = null
    }
    dirtyRef.current = false
    writeBucketsToStorage(snapshot)
  }, [])

  const schedulePersist = useCallback(() => {
    dirtyRef.current = true
    if (typeof window === 'undefined') return
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current)
    }
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null
      dirtyRef.current = false
      writeBucketsToStorage(bucketsRef.current)
    }, SAVE_DEBOUNCE_MS)
  }, [])

  // Сбрасываем отложенную запись перед закрытием/перезагрузкой вкладки (F5)
  useEffect(() => {
    function flushPendingSave() {
      if (dirtyRef.current) {
        persistNow(bucketsRef.current)
      }
    }
    window.addEventListener('beforeunload', flushPendingSave)
    window.addEventListener('pagehide', flushPendingSave)
    return () => {
      window.removeEventListener('beforeunload', flushPendingSave)
      window.removeEventListener('pagehide', flushPendingSave)
      flushPendingSave()
    }
  }, [persistNow])

  // Гарантируем, что у нового clientId всегда есть хотя бы один диалог
  useEffect(() => {
    if (bucketsRef.current[clientId]) return
    const fresh = createInitialBucket()
    const next = { ...bucketsRef.current, [clientId]: fresh }
    bucketsRef.current = next
    setBuckets(next)
    schedulePersist()
  }, [clientId, schedulePersist])

  const setThreadBusy = useCallback((threadId: string, value: boolean) => {
    if (value) {
      busyRef.current.add(threadId)
    } else {
      busyRef.current.delete(threadId)
    }
    setBusyByThread((prev) => ({ ...prev, [threadId]: value }))
  }, [])

  const updateThread = useCallback(
    (
      targetClientId: number,
      threadId: string,
      updater: (thread: ChatThread) => ChatThread,
      options?: { bumpToTop?: boolean },
    ) => {
      setBuckets((prev) => {
        const bucket = prev[targetClientId]
        if (!bucket) return prev
        const idx = bucket.threads.findIndex((t) => t.id === threadId)
        if (idx === -1) return prev

        const updatedRaw = updater(bucket.threads[idx])
        const { messages, decisions } = trimMessagesAndDecisions(
          updatedRaw.messages,
          updatedRaw.decisions,
        )
        const updated: ChatThread = {
          ...updatedRaw,
          messages,
          decisions,
          title: deriveThreadTitle({
            messages,
            pendingDraft: updatedRaw.pendingDraft,
            pendingOtp: updatedRaw.pendingOtp,
          }),
        }

        let nextThreads: ChatThread[]
        if (options?.bumpToTop && idx > 0) {
          nextThreads = [
            updated,
            ...bucket.threads.slice(0, idx),
            ...bucket.threads.slice(idx + 1),
          ]
        } else {
          nextThreads = bucket.threads.map((thread, i) => (i === idx ? updated : thread))
        }

        if (nextThreads.length > MAX_THREADS_PER_CLIENT) {
          nextThreads = nextThreads.slice(0, MAX_THREADS_PER_CLIENT)
        }

        const next = {
          ...prev,
          [targetClientId]: { ...bucket, threads: nextThreads },
        }
        bucketsRef.current = next
        schedulePersist()
        return next
      })
    },
    [schedulePersist],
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
    schedulePersist()
    return { clientId, thread: fresh.threads[0] }
  }, [clientId, schedulePersist])

  const appendAssistant = useCallback(
    (targetClientId: number, threadId: string, resp: AgentResponse): string => {
      const id = newId()
      const now = formatTimeNow()
      updateThread(
        targetClientId,
        threadId,
        (thread) => ({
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
        }),
        { bumpToTop: true },
      )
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
      updateThread(
        targetClientId,
        thread.id,
        (curr) => ({
          ...curr,
          updatedAt: now,
          messages: [...curr.messages, { id: newId(), role: 'user', text }],
        }),
        { bumpToTop: true },
      )

      void api
        .chat(thread.sessionId, targetClientId, text)
        .then((resp) => {
          const msgId = appendAssistant(targetClientId, thread.id, resp)
          if (resp.kind === 'confirmation_required' && resp.draft) {
            updateThread(targetClientId, thread.id, (curr) => ({
              ...curr,
              decisions: curr.pendingDraft
                ? { ...curr.decisions, [curr.pendingDraft.messageId]: 'cancelled' }
                : curr.decisions,
              pendingDraft: { messageId: msgId, draft: resp.draft! },
            }))
          } else if (resp.kind === 'otp_required' && resp.otp) {
            updateThread(targetClientId, thread.id, (curr) => {
              if (curr.pendingOtp) {
                return {
                  ...curr,
                  pendingOtp: {
                    ...curr.pendingOtp,
                    challenge: resp.otp!,
                    errorText: resp.text,
                    errorSeq: curr.pendingOtp.errorSeq + 1,
                  },
                }
              }
              if (curr.pendingDraft) {
                return {
                  ...curr,
                  pendingDraft: null,
                  pendingOtp: {
                    messageId: curr.pendingDraft.messageId,
                    draft: curr.pendingDraft.draft,
                    challenge: resp.otp!,
                    errorText: null,
                    errorSeq: 0,
                    pushSeq: 1,
                  },
                }
              }
              return curr
            })
          } else {
            updateThread(targetClientId, thread.id, (curr) => {
              if (!curr.pendingDraft) return curr
              const prevId = curr.pendingDraft.messageId
              if (isPaymentSignedResponse(resp)) {
                return {
                  ...curr,
                  pendingDraft: null,
                  decisions: { ...curr.decisions, [prevId]: 'approved' },
                }
              }
              const lower = resp.text.toLowerCase()
              const expiredOrCancelled =
                lower.includes('не подтвердили черновик') ||
                lower.includes('платёж отменён') ||
                lower.includes('платеж отменен') ||
                lower.includes('не отправлен') ||
                resp.kind === 'error'
              if (expiredOrCancelled) {
                return {
                  ...curr,
                  pendingDraft: null,
                  decisions: { ...curr.decisions, [prevId]: 'cancelled' },
                }
              }
              return curr
            })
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
                  [messageId]: isPaymentSignedResponse(resp) ? 'approved' : 'cancelled',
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
              [currentOtp.messageId]: isPaymentSignedResponse(resp) ? 'approved' : 'cancelled',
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
            [currentOtp.messageId]: isPaymentSignedResponse(resp) ? 'approved' : 'cancelled',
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
    updateThread(
      targetClientId,
      thread.id,
      (curr) => ({
        ...curr,
        updatedAt: now,
        messages: [...curr.messages, { id: newId(), role: 'user', text: 'Почему ты так решил?' }],
      }),
      { bumpToTop: true },
    )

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
        schedulePersist()
        return next
      }
      const fresh = createEmptyThread()
      const nextThreads = [fresh, ...bucket.threads].slice(0, MAX_THREADS_PER_CLIENT)
      const nextBucket: ClientThreadBucket = {
        threads: nextThreads,
        activeId: fresh.id,
      }
      const next = { ...prev, [clientId]: nextBucket }
      bucketsRef.current = next
      schedulePersist()
      return next
    })
  }, [clientId, schedulePersist])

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
        schedulePersist()
        return next
      })
    },
    [clientId, schedulePersist],
  )

  const deleteChat = useCallback(
    (threadId: string) => {
      // Закрываем открытые шторки (черновик / SMS-код) локально и удаляем чат без запросов на сервер.
      busyRef.current.delete(threadId)
      setBusyByThread((prev) => {
        if (!prev[threadId]) return prev
        const nextBusy = { ...prev }
        delete nextBusy[threadId]
        return nextBusy
      })

      setBuckets((prev) => {
        const bucket = prev[clientId]
        if (!bucket) return prev
        if (!bucket.threads.some((t) => t.id === threadId)) return prev

        const remaining = bucket.threads.filter((t) => t.id !== threadId)
        let nextBucket: ClientThreadBucket
        if (remaining.length === 0) {
          const fresh = createEmptyThread()
          nextBucket = { threads: [fresh], activeId: fresh.id }
        } else {
          const nextActiveId =
            bucket.activeId === threadId ? remaining[0].id : bucket.activeId
          nextBucket = { threads: remaining, activeId: nextActiveId }
        }

        const next = { ...prev, [clientId]: nextBucket }
        bucketsRef.current = next
        persistNow(next)
        return next
      })
    },
    [clientId, persistNow],
  )

  const clearChats = useCallback(() => {
    const existingThreads = bucketsRef.current[clientId]?.threads ?? []
    for (const thread of existingThreads) {
      busyRef.current.delete(thread.id)
    }
    setBusyByThread((prev) => {
      const nextBusy = { ...prev }
      for (const thread of existingThreads) {
        delete nextBusy[thread.id]
      }
      return nextBusy
    })

    setBuckets((prev) => {
      const fresh = createEmptyThread()
      const nextBucket: ClientThreadBucket = {
        threads: [fresh],
        activeId: fresh.id,
      }
      const next = { ...prev, [clientId]: nextBucket }
      bucketsRef.current = next
      persistNow(next)
      return next
    })
  }, [clientId, persistNow])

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
    deleteChat,
    clearChats,
  }
}
