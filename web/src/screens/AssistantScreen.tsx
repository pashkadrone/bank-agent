// Чат с агентом — перенесён из App.tsx (задача F-01).
import { useState } from 'react'
import { api } from '../api'
import { DraftCard } from '../components/DraftCard'
import type { AgentResponse } from '../types'

interface Message {
  role: 'user' | 'assistant'
  text: string
  response?: AgentResponse
}

const CLIENT_ID = 2000000020 // TODO F-02: выбор клиента на Главной

interface Props {
  onBack: () => void
}

export function AssistantScreen({ onBack }: Props) {
  const [sessionId] = useState(() => crypto.randomUUID())
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [decided, setDecided] = useState<Set<string>>(new Set())

  async function run(userText: string | null, call: () => Promise<AgentResponse>) {
    setBusy(true)
    if (userText) setMessages((m) => [...m, { role: 'user', text: userText }])
    try {
      const resp = await call()
      setMessages((m) => [...m, { role: 'assistant', text: resp.text, response: resp }])
    } catch (e) {
      setMessages((m) => [...m, { role: 'assistant', text: String(e) }])
    } finally {
      setBusy(false)
    }
  }

  function send() {
    const text = input.trim()
    if (!text || busy) return
    setInput('')
    run(text, () => api.chat(sessionId, CLIENT_ID, text))
  }

  function decide(draftId: string, approved: boolean) {
    if (decided.has(draftId)) return // защита от двойного нажатия
    setDecided(new Set(decided).add(draftId))
    run(null, () => api.confirm(sessionId, draftId, approved))
  }

  return (
    <section className="assistant-screen">
      <header className="assistant-header">
        <button type="button" className="back-btn" onClick={onBack} aria-label="Назад">
          ←
        </button>
        <div>
          <h1 className="assistant-title">AI-помощник</h1>
          <div className="assistant-subtitle">AI-агент бизнес-банка</div>
        </div>
      </header>

      <div className="chat">
        {messages.length === 0 && (
          <div className="chat-empty">Напишите задачу, например: «Повтори последний платёж Гамме»</div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>
            <div className="bubble">{m.text}</div>
            {m.response?.draft && (
              <DraftCard
                draft={m.response.draft}
                disabled={decided.has(m.response.draft.draft_id)}
                onDecision={(ok) => decide(m.response!.draft!.draft_id, ok)}
              />
            )}
          </div>
        ))}
      </div>

      <div className="chat-input-bar">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && send()}
          placeholder="Например: Повтори последний платёж Гамме"
          disabled={busy}
        />
        <button type="button" className="btn-primary" onClick={send} disabled={busy}>
          Отправить
        </button>
      </div>
    </section>
  )
}
