import { useCallback, useRef, useState } from 'react'
import { api } from '../api'
import type { DraftDecision } from '../components/DraftSheet'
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
  decisions: Record<string, DraftDecision>
  send: (text: string) => void
  decide: (messageId: string, draftId: string, approved: boolean) => void
  explain: () => void
}

export function useAssistantChat(clientId: number): AssistantChatState {
  const [sessionId] = useState(() => crypto.randomUUID())
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [busy, setBusy] = useState(false)
  const [pendingDraft, setPendingDraft] = useState<PendingDraft | null>(null)
  const [decisions, setDecisions] = useState<Record<string, DraftDecision>>({})
  const busyRef = useRef(false)
  const decidedRef = useRef<Set<string>>(new Set())

  const run = useCallback(async (userText: string | null, call: () => Promise<AgentResponse>) => {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)

    if (userText) {
      setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: 'user', text: userText }])
    }

    try {
      const resp = await call()
      const assistantMsgId = crypto.randomUUID()
      setMessages((prev) => [
        ...prev,
        {
          id: assistantMsgId,
          role: 'assistant',
          text: resp.text,
          kind: resp.kind,
          response: resp,
        },
      ])
      if (resp.kind === 'confirmation_required' && resp.draft) {
        setPendingDraft({ messageId: assistantMsgId, draft: resp.draft })
      }
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          role: 'assistant',
          text: 'Помощник временно недоступен. Проверьте соединение с сервером и попробуйте снова.',
          kind: 'error',
        },
      ])
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }, [])

  const send = useCallback(
    (rawText: string) => {
      const text = rawText.trim()
      if (!text || busyRef.current) return
      void run(text, () => api.chat(sessionId, clientId, text))
    },
    [clientId, run, sessionId],
  )

  const decide = useCallback(
    (messageId: string, draftId: string, approved: boolean) => {
      if (decidedRef.current.has(messageId) || busyRef.current) return // защита от двойного нажатия
      decidedRef.current.add(messageId)
      setPendingDraft((current) => (current?.messageId === messageId ? null : current))
      setDecisions((prev) => ({ ...prev, [messageId]: approved ? 'approved' : 'cancelled' }))
      void run(null, () => api.confirm(sessionId, draftId, approved))
    },
    [run, sessionId],
  )

  const explain = useCallback(() => {
    if (busyRef.current) return
    void run('Почему ты так решил?', () => api.explain(sessionId))
  }, [run, sessionId])

  return { messages, busy, pendingDraft, decisions, send, decide, explain }
}
