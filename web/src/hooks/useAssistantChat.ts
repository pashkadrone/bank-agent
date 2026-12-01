import { useCallback, useRef, useState } from 'react'
import { api } from '../api'
import type { AgentResponse, ResponseKind } from '../types'

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  kind?: ResponseKind
  response?: AgentResponse
}

export interface AssistantChatState {
  messages: ChatMessage[]
  busy: boolean
  decided: Set<string>
  send: (text: string) => void
  decide: (draftId: string, approved: boolean) => void
}

export function useAssistantChat(clientId: number): AssistantChatState {
  const [sessionId] = useState(() => crypto.randomUUID())
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [busy, setBusy] = useState(false)
  const [decided, setDecided] = useState<Set<string>>(() => new Set())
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
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          role: 'assistant',
          text: resp.text,
          kind: resp.kind,
          response: resp,
        },
      ])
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
    (draftId: string, approved: boolean) => {
      if (decidedRef.current.has(draftId) || busyRef.current) return // защита от двойного нажатия
      const next = new Set(decidedRef.current)
      next.add(draftId)
      decidedRef.current = next
      setDecided(next)
      void run(null, () => api.confirm(sessionId, draftId, approved))
    },
    [run, sessionId],
  )

  return { messages, busy, decided, send, decide }
}
