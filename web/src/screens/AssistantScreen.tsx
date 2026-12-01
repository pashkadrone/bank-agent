// Экран чата с AI-помощником (задача F-03).
import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { DraftCard } from '../components/DraftCard'
import type { AssistantChatState } from '../hooks/useAssistantChat'

const QUICK_EXAMPLES = [
  'Найди мой последний платёж поставщику',
  'Повтори последний платёж Гамме',
  'Хватит ли денег до конца месяца?',
  'Переведи денег',
]

interface Props {
  chat: AssistantChatState
  onBack: () => void
}

export function AssistantScreen({ chat, onBack }: Props) {
  const [input, setInput] = useState('')
  const bottomRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [chat.messages.length, chat.busy])

  function handleSend() {
    const text = input.trim()
    if (!text || chat.busy) return
    setInput('')
    chat.send(text)
  }

  return (
    <section className="assistant-screen">
      <header className="assistant-header">
        <button type="button" className="back-btn" onClick={onBack} aria-label="Назад на Главную">
          ←
        </button>
        <div className="assistant-header-text">
          <h1 className="assistant-title">AI-помощник</h1>
          <div className="assistant-subtitle">
            <span className="secure-dot" aria-hidden="true" />
            <span>Работает в защищённом контуре банка</span>
          </div>
        </div>
      </header>

      <div className="chat">
        {chat.messages.length === 0 && (
          <div className="chat-welcome">
            <div className="chat-welcome-icon" aria-hidden="true">
              💬
            </div>
            <div className="chat-welcome-title">Чем помочь по счетам ИП?</div>
            <div className="chat-welcome-text">
              Найду прошлые платежи, подготовлю черновик перевода, проверю остатки и объясню каждый шаг.
            </div>
          </div>
        )}

        {chat.messages.map((m) => {
          const kind = m.kind ?? m.response?.kind
          const isClarification = m.role === 'assistant' && kind === 'clarification'
          const isError = m.role === 'assistant' && kind === 'error'
          const suggestions = m.response?.suggestions ?? []

          return (
            <div key={m.id} className={`msg ${m.role}`}>
              <div
                className={`bubble${isClarification ? ' bubble-clarification' : ''}${isError ? ' bubble-error' : ''}`}
              >
                {m.role === 'assistant' ? (
                  <div className="bubble-assistant-body">
                    {isClarification && (
                      <span className="bubble-kind-icon" aria-label="Требуется уточнение">
                        ❓
                      </span>
                    )}
                    {isError && (
                      <span className="bubble-kind-icon" aria-label="Ошибка">
                        ⚠️
                      </span>
                    )}
                    <div className="markdown-body">
                      <ReactMarkdown>{m.text}</ReactMarkdown>
                    </div>
                  </div>
                ) : (
                  m.text
                )}
              </div>

              {m.response?.draft && (
                <DraftCard
                  draft={m.response.draft}
                  disabled={chat.decided.has(m.response.draft.draft_id)}
                  onDecision={(ok) => chat.decide(m.response!.draft!.draft_id, ok)}
                />
              )}

              {suggestions.length > 0 && (
                <div className="suggestions-row" aria-label="Подсказки">
                  {suggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      className="suggestion-chip"
                      disabled={chat.busy}
                      onClick={() => chat.send(suggestion)}
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )
        })}

        {chat.busy && (
          <div className="msg assistant" role="status" aria-live="polite">
            <div className="bubble bubble-thinking">
              <span>Помощник работает</span>
              <span className="thinking-dots" aria-hidden="true">
                <span />
                <span />
                <span />
              </span>
            </div>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {/* Горизонтальные чипсы-примеры над полем ввода */}
      <div className="examples-strip" aria-label="Примеры запросов">
        {QUICK_EXAMPLES.map((example) => (
          <button
            key={example}
            type="button"
            className="example-chip"
            disabled={chat.busy}
            onClick={() => chat.send(example)}
          >
            {example}
          </button>
        ))}
      </div>

      <div className="chat-input-bar">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleSend()}
          placeholder="Напишите запрос помощнику…"
          disabled={chat.busy}
        />
        <button type="button" className="btn-primary chat-send-btn" onClick={handleSend} disabled={chat.busy}>
          Отправить
        </button>
      </div>
    </section>
  )
}
