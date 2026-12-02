// Экран чата с AI-помощником (задачи F-03, F-04, F-05, F-13, F-14).
import { useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { DraftCard } from '../components/DraftCard'
import { DraftSheet } from '../components/DraftSheet'
import { OtpSheet } from '../components/OtpSheet'
import { TraceView } from '../components/TraceView'
import { VoiceRecorderButton } from '../components/VoiceRecorderButton'
import type { AssistantChatState } from '../hooks/useAssistantChat'

const QUICK_EXAMPLES = [
  'Сколько у меня денег и покажи последние платежи',
  'Найди последний платёж Дельте',
  'Найди мой последний платёж поставщику',
  'Повтори последний платёж Гамме',
  'Хватит ли денег до конца месяца?',
  'Переведи денег',
]

function isExplainSuggestion(text: string): boolean {
  return text.trim().toLowerCase().replace(/[?!.]+$/g, '') === 'почему ты так решил'
}

interface Props {
  chat: AssistantChatState
  onBack: () => void
}

export function AssistantScreen({ chat, onBack }: Props) {
  const [input, setInput] = useState('')
  const [voiceStatus, setVoiceStatus] = useState<string | null>(null)
  const [voiceError, setVoiceError] = useState<string | null>(null)
  const bottomRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [chat.messages.length, chat.busy])

  const handleVoiceStatus = useCallback((status: string | null, error: string | null) => {
    setVoiceStatus(status)
    setVoiceError(error)
  }, [])

  const handleTranscribed = useCallback((text: string) => {
    setVoiceError(null)
    setInput((prev) => (prev.trim() ? `${prev.trim()} ${text}` : text))
    inputRef.current?.focus()
  }, [])

  function handleSend() {
    const text = input.trim()
    if (!text || chat.busy) return
    setInput('')
    setVoiceError(null)
    chat.send(text)
  }

  let lastAssistantIndex = -1
  for (let i = chat.messages.length - 1; i >= 0; i--) {
    if (chat.messages[i].role === 'assistant' && chat.messages[i].response) {
      lastAssistantIndex = i
      break
    }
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

        {chat.messages.map((m, index) => {
          const kind = m.kind ?? m.response?.kind
          const isClarification = m.role === 'assistant' && kind === 'clarification'
          const isError = m.role === 'assistant' && kind === 'error'
          const rawSuggestions = m.response?.suggestions ?? []
          const trace = m.response?.trace ?? []
          const showExplainChip = index === lastAssistantIndex
          const suggestions = rawSuggestions.filter(
            (item, idx) =>
              rawSuggestions.indexOf(item) === idx && !(showExplainChip && isExplainSuggestion(item)),
          )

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

              {m.response?.draft && <DraftCard draft={m.response.draft} decision={chat.decisions[m.id]} />}

              {trace.length > 0 && <TraceView trace={trace} />}

              {(suggestions.length > 0 || showExplainChip) && (
                <div className="suggestions-row" aria-label="Подсказки">
                  {suggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      className="suggestion-chip"
                      disabled={chat.busy}
                      onClick={() =>
                        isExplainSuggestion(suggestion) ? chat.explain() : chat.send(suggestion)
                      }
                    >
                      {suggestion}
                    </button>
                  ))}
                  {showExplainChip && (
                    <button
                      type="button"
                      className="suggestion-chip explain-chip"
                      disabled={chat.busy}
                      onClick={() => chat.explain()}
                    >
                      Почему ты так решил?
                    </button>
                  )}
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

      <div className="chat-composer">
        <div className="chat-input-bar">
          <VoiceRecorderButton
            disabled={chat.busy}
            onTranscribed={handleTranscribed}
            onStatusChange={handleVoiceStatus}
          />
          <input
            ref={inputRef}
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

        {(voiceStatus || voiceError) && (
          <div
            className={`voice-feedback${voiceError ? ' voice-feedback--error' : ''}${!voiceError && voiceStatus?.startsWith('Распознаю') ? ' voice-feedback--transcribing' : ''}`}
            role={voiceError ? 'alert' : 'status'}
            aria-live="polite"
          >
            {!voiceError && voiceStatus?.startsWith('Распознаю') ? (
              <>
                <span className="voice-transcribing-spinner" aria-hidden="true" />
                <span>Распознаю</span>
                <span className="thinking-dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </span>
              </>
            ) : (
              (voiceError ?? voiceStatus)
            )}
          </div>
        )}
      </div>

      <DraftSheet
        draft={chat.pendingDraft?.draft ?? null}
        draftKey={chat.pendingDraft?.messageId ?? null}
        busy={chat.busy}
        onDecision={(approved) => {
          if (chat.pendingDraft) {
            chat.decide(chat.pendingDraft.messageId, chat.pendingDraft.draft, approved)
          }
        }}
      />

      <OtpSheet
        pendingOtp={chat.pendingOtp}
        busy={chat.busy}
        onSubmitCode={chat.submitOtp}
        onResend={chat.resendOtp}
        onCancel={chat.cancelOtp}
      />
    </section>
  )
}
