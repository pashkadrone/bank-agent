// Экран чата поддержки банка «Помощник» (F-03, F-04, F-05, F-13, F-14, F-15).
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import { api } from '../api'
import { ChatHistoryDrawer } from '../components/ChatHistoryDrawer'
import { DraftCard } from '../components/DraftCard'
import { DraftSheet } from '../components/DraftSheet'
import { OtpSheet } from '../components/OtpSheet'
import type { TabId } from '../components/TabBar'
import { TraceView } from '../components/TraceView'
import { VoiceRecorderButton } from '../components/VoiceRecorderButton'
import type { AssistantChatState } from '../hooks/useAssistantChat'
import type { ClientInfo, MorningBriefing } from '../types'
import { formatCents, formatMoney, parseCents, shortClientName, sumByCurrency } from '../utils/format'
import './AssistantScreen.css'

function formatBubbleText(text: string, hasDraft: boolean): string {
  let clean = text
    .replace(/\n*[ \t]*_Источник:[^\n]*_[ \t]*(?=\n|$)/g, '')
    .replace(/,\s*референс\s+[A-Za-z0-9_-]+/gi, '')
    .trim()
  if (hasDraft) {
    clean = clean.replace(
      /Черновик платежа подготовлен\. Подтвердите отправку\.[\s\S]*$/,
      (block) => {
        const extras = block
          .split('\n')
          .map((line) => line.trim())
          .filter((line) => line.startsWith('⚠️') || line.startsWith('Платёж не отправлен:'))
          .join('\n\n')
        const intro =
          'Черновик платежа подготовлен — нажмите на карточку ниже, чтобы проверить реквизиты и подписать.'
        return extras ? `${intro}\n\n${extras}` : intro
      },
    )
  }
  return clean.trim()
}

const QUICK_EXAMPLES = [
  'Сколько у меня денег и покажи последние платежи',
  'Найди последний платёж Дельте',
  'Найди мой последний платёж поставщику',
  'Повтори последний платёж Гамме',
  'Хватит ли денег до конца месяца?',
  'Переведи денег',
]

interface WelcomeAction {
  id: string
  title: string
  prompt: string
  iconClass: string
  icon: ReactNode
}

const WELCOME_ACTIONS: WelcomeAction[] = [
  {
    id: 'pay',
    title: 'Оплатить счёт',
    prompt: 'Переведи ООО Альфа',
    iconClass: 'welcome-card-icon--pay',
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.1"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M7 17 17 7" />
        <path d="M8 7h9v9" />
      </svg>
    ),
  },
  {
    id: 'forecast',
    title: 'Прогноз до конца месяца',
    prompt: 'Хватит ли денег до конца месяца?',
    iconClass: 'welcome-card-icon--forecast',
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.1"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M3 17l6-6 4 4 8-8" />
        <path d="M15 7h6v6" />
      </svg>
    ),
  },
  {
    id: 'scheduled',
    title: 'Плановые платежи',
    prompt: 'Покажи плановые платежи',
    iconClass: 'welcome-card-icon--scheduled',
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <rect x="3" y="5" width="18" height="16" rx="3" />
        <path d="M16 3v4" />
        <path d="M8 3v4" />
        <path d="M3 10h18" />
      </svg>
    ),
  },
  {
    id: 'repeat',
    title: 'Повторить платёж',
    prompt: 'Повтори последний платёж Гамме',
    iconClass: 'welcome-card-icon--repeat',
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M17 2l4 4-4 4" />
        <path d="M3 11V9a4 4 0 0 1 4-4h14" />
        <path d="M7 22l-4-4 4-4" />
        <path d="M21 13v2a4 4 0 0 1-4 4H3" />
      </svg>
    ),
  },
  {
    id: 'recent',
    title: 'Последние платежи',
    prompt: 'Сколько у меня денег и покажи последние платежи',
    iconClass: 'welcome-card-icon--recent',
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </svg>
    ),
  },
]

function isExplainSuggestion(text: string): boolean {
  return text.trim().toLowerCase().replace(/[?!.]+$/g, '') === 'почему ты так решил'
}

function pluralAccounts(count: number): string {
  const abs = Math.abs(count)
  const mod100 = abs % 100
  const mod10 = abs % 10
  if (mod100 >= 11 && mod100 <= 14) return `${count} счетов`
  if (mod10 === 1) return `${count} счёт`
  if (mod10 >= 2 && mod10 <= 4) return `${count} счёта`
  return `${count} счетов`
}

function pluralIncoming(count: number): string {
  if (count <= 0) return 'поступлений пока нет'
  const mod100 = count % 100
  const mod10 = count % 10
  if (mod100 >= 11 && mod100 <= 14) return `поступило ${count} платежей`
  if (mod10 === 1) return `поступил ${count} платёж`
  if (mod10 >= 2 && mod10 <= 4) return `поступило ${count} платежа`
  return `поступило ${count} платежей`
}

function pluralScheduled(count: number): string {
  if (count <= 0) return 'плановых к оплате нет'
  const mod100 = count % 100
  const mod10 = count % 10
  if (mod10 === 1 && mod100 !== 11) return `к оплате ${count} плановый`
  return `к оплате ${count} плановых`
}

function formatSignedForecast(raw: string | null, currency: string): { text: string; tone: 'ok' | 'warn' | 'muted' } {
  if (raw === null) {
    return { text: 'недостаточно истории', tone: 'muted' }
  }
  const cents = parseCents(raw)
  const absFormatted = formatCents(Math.abs(cents))
  if (cents > 0) {
    return { text: `+${absFormatted} ${currency}`, tone: 'ok' }
  }
  if (cents < 0) {
    return { text: `−${absFormatted} ${currency}`, tone: 'warn' }
  }
  return { text: `0,00 ${currency}`, tone: 'ok' }
}

interface Props {
  chat: AssistantChatState
  client: ClientInfo | null
  onBack: () => void
  onNavigate: (tab: TabId) => void
}

export function AssistantScreen({ chat, client, onBack, onNavigate }: Props) {
  const [input, setInput] = useState('')
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [openDraftId, setOpenDraftId] = useState<string | null>(null)
  const [voiceStatus, setVoiceStatus] = useState<string | null>(null)
  const [voiceError, setVoiceError] = useState<string | null>(null)
  const [briefingState, setBriefingState] = useState<{
    clientId: number
    data: MorningBriefing
  } | null>(null)
  const bottomRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)

  const hasMessages = chat.messages.length > 0
  const clientId = client?.id ?? null
  const balanceKey = client ? client.accounts.map((a) => a.balance).join('|') : ''

  useEffect(() => {
    if (clientId === null) return
    let cancelled = false
    api
      .briefing(clientId)
      .then((data) => {
        if (cancelled) return
        setBriefingState({ clientId, data })
      })
      .catch(() => {
        if (cancelled) return
        setBriefingState(null)
      })
    return () => {
      cancelled = true
    }
  }, [clientId, balanceKey])

  const activeBriefing =
    briefingState && clientId !== null && briefingState.clientId === clientId
      ? briefingState.data
      : null
  const forecastDisplay = activeBriefing
    ? formatSignedForecast(activeBriefing.projected_end_balance, activeBriefing.currency)
    : null

  useEffect(() => {
    if (chat.messages.length === 0) return
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [chat.messages.length, chat.busy, chat.activeThreadId])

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

  const currencyTotals = client ? sumByCurrency(client.accounts) : []
  const primaryTotal =
    currencyTotals.find((item) => item.currency === 'BYN') ?? currencyTotals[0] ?? null
  const secondaryTotals = primaryTotal
    ? currencyTotals.filter((item) => item.currency !== primaryTotal.currency)
    : []
  const [wholePart = '', fracPart = '00'] = primaryTotal ? primaryTotal.total.split(',') : []

  const clientMeta = client
    ? `${shortClientName(client.name)} · ${pluralAccounts(client.accounts.length)}`
    : 'Ваши счета'

  return (
    <section className="assistant-screen">
      <div className="assistant-blob assistant-blob--tl" aria-hidden="true" />
      <div className="assistant-blob assistant-blob--mr" aria-hidden="true" />

      <header className="assistant-header">
        <div className="assistant-header-left">
          <button
            type="button"
            className="frost assistant-icon-btn"
            onClick={onBack}
            aria-label="Назад на Главную"
            title="Назад на Главную"
          >
            <svg
              viewBox="0 0 24 24"
              width="18"
              height="18"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.1"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M19 12H5" />
              <path d="m11 18-6-6 6-6" />
            </svg>
          </button>

          <button
            type="button"
            className="frost assistant-icon-btn"
            onClick={() => setDrawerOpen(true)}
            aria-label="Список чатов"
            title="Список чатов"
          >
            <svg
              viewBox="0 0 24 24"
              width="18"
              height="18"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.1"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M4 7h16" />
              <path d="M4 12h16" />
              <path d="M4 17h12" />
            </svg>
            {chat.threads.length > 1 && (
              <span className="assistant-icon-badge" aria-hidden="true">
                {chat.threads.length}
              </span>
            )}
          </button>
        </div>

        {hasMessages ? (
          <div className="assistant-header-center">
            <h1 className="assistant-title">Помощник</h1>
            <div className="assistant-subtitle">Отвечаем по вашему счёту</div>
          </div>
        ) : (
          <div className="assistant-header-spacer" aria-hidden="true" />
        )}

        <button
          type="button"
          className="frost assistant-icon-btn"
          onClick={() => chat.newChat()}
          aria-label="Новый чат"
          title="Новый чат"
        >
          <svg
            viewBox="0 0 24 24"
            width="18"
            height="18"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M12 5v14" />
            <path d="M5 12h14" />
          </svg>
        </button>
      </header>

      <div className="chat">
        {!hasMessages && (
          <div className="assistant-welcome">
            <div className="welcome-summary">
              <div className="welcome-meta">{clientMeta}</div>

              {primaryTotal && (
                <div className="welcome-balance">
                  <div className="welcome-balance-primary">
                    <span className="welcome-balance-whole">{wholePart}</span>
                    <span className="welcome-balance-frac">
                      ,{fracPart} {primaryTotal.currency}
                    </span>
                  </div>
                  {secondaryTotals.length > 0 && (
                    <div className="welcome-balance-secondary">
                      {secondaryTotals
                        .map((item) =>
                          item.total.startsWith('−')
                            ? `${item.total} ${item.currency}`
                            : `+ ${item.total} ${item.currency}`,
                        )
                        .join(' · ')}
                    </div>
                  )}
                </div>
              )}
            </div>

            {activeBriefing && forecastDisplay && (
              <div className="frost welcome-briefing" role="region" aria-label="Утренний брифинг">
                <div className="welcome-briefing-header">
                  <span className="welcome-briefing-badge">
                    <span
                      className={`welcome-briefing-dot${activeBriefing.verdict === 'not_enough' ? ' welcome-briefing-dot--warn' : ''}`}
                      aria-hidden="true"
                    />
                    Утренний брифинг
                  </span>
                  <span className="welcome-briefing-date">{activeBriefing.today}</span>
                </div>

                <p className="welcome-briefing-text">
                  Сегодня:{' '}
                  <strong>{pluralIncoming(activeBriefing.incoming_count)}</strong>
                  {activeBriefing.incoming_count > 0 && (
                    <span className="welcome-briefing-amount">
                      {' '}
                      (+{formatMoney(activeBriefing.incoming_total)} {activeBriefing.currency})
                    </span>
                  )}
                  , <strong>{pluralScheduled(activeBriefing.scheduled_count)}</strong>
                  {activeBriefing.scheduled_count > 0 && (
                    <span className="welcome-briefing-muted">
                      {' '}
                      ({formatMoney(activeBriefing.scheduled_total)} {activeBriefing.currency})
                    </span>
                  )}
                  , прогноз на конец месяца{' '}
                  <strong className={`welcome-briefing-forecast welcome-briefing-forecast--${forecastDisplay.tone}`}>
                    {forecastDisplay.text}
                  </strong>
                  .
                </p>

                <div className="welcome-briefing-actions">
                  <button
                    type="button"
                    className="welcome-briefing-link"
                    disabled={chat.busy}
                    onClick={() => chat.send('Покажи плановые платежи')}
                  >
                    К плановым ›
                  </button>
                  <button
                    type="button"
                    className="welcome-briefing-link"
                    disabled={chat.busy}
                    onClick={() => chat.send('Хватит ли денег до конца месяца?')}
                  >
                    Детали прогноза ›
                  </button>
                </div>
              </div>
            )}

            <h1 className="welcome-heading">Чем займёмся сегодня?</h1>

            <div className="welcome-carousel" aria-label="Быстрые действия">
              {WELCOME_ACTIONS.map((action) => (
                <button
                  key={action.id}
                  type="button"
                  className="frost welcome-card"
                  disabled={chat.busy}
                  onClick={() => chat.send(action.prompt)}
                >
                  <span className={`welcome-card-icon ${action.iconClass}`}>{action.icon}</span>
                  <span className="welcome-card-title">{action.title}</span>
                </button>
              ))}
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
                      <span className="bubble-kind-icon bubble-kind-icon--info" aria-label="Требуется уточнение">
                        <svg
                          viewBox="0 0 24 24"
                          width="16"
                          height="16"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <circle cx="12" cy="12" r="9" />
                          <path d="M9.5 9.5a2.5 2.5 0 0 1 4.8.9c0 1.5-2.3 2-2.3 3.1" />
                          <circle cx="12" cy="16.8" r="0.6" fill="currentColor" />
                        </svg>
                      </span>
                    )}
                    {isError && (
                      <span className="bubble-kind-icon bubble-kind-icon--error" aria-label="Ошибка">
                        <svg
                          viewBox="0 0 24 24"
                          width="16"
                          height="16"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <circle cx="12" cy="12" r="9" />
                          <path d="M12 8v5" />
                          <circle cx="12" cy="16.3" r="0.6" fill="currentColor" />
                        </svg>
                      </span>
                    )}
                    <div className="markdown-body">
                      <ReactMarkdown>{formatBubbleText(m.text, Boolean(m.response?.draft))}</ReactMarkdown>
                    </div>
                  </div>
                ) : (
                  m.text
                )}
              </div>

              {m.response?.draft && (
                <DraftCard
                  draft={m.response.draft}
                  decision={chat.decisions[m.id]}
                  disabled={chat.busy}
                  isActivePending={
                    chat.pendingDraft?.messageId === m.id ||
                    chat.pendingOtp?.messageId === m.id
                  }
                  onOpen={
                    chat.pendingDraft?.messageId === m.id && !chat.pendingOtp
                      ? () => setOpenDraftId(m.id)
                      : undefined
                  }
                  onRecreate={() => {
                    const d = m.response!.draft!
                    chat.send(
                      `Переведи ${formatMoney(d.amount)} ${d.currency} ${d.recipient_name}`,
                    )
                  }}
                />
              )}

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
            <div className="bubble bubble-thinking">Печатает…</div>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {hasMessages && (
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
      )}

      <div className="chat-composer">
        {(voiceStatus || voiceError) && (
          <div
            className={`voice-feedback${voiceError ? ' voice-feedback--error' : ''}${!voiceError && voiceStatus?.startsWith('Распознаю') ? ' voice-feedback--transcribing' : ''}`}
            role={voiceError ? 'alert' : 'status'}
            aria-live="polite"
          >
            {!voiceError && voiceStatus?.startsWith('Распознаю') ? (
              <>
                <span className="voice-transcribing-spinner" aria-hidden="true" />
                <span>Распознаю…</span>
              </>
            ) : (
              (voiceError ?? voiceStatus)
            )}
          </div>
        )}

        <div className="frost chat-input-bar">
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
            placeholder="Напишите или скажите…"
            disabled={chat.busy}
          />
          <button
            type="button"
            className="chat-send-btn"
            onClick={handleSend}
            disabled={chat.busy || !input.trim()}
            aria-label="Отправить"
            title="Отправить"
          >
            <svg
              viewBox="0 0 24 24"
              width="18"
              height="18"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.3"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 19V5" />
              <path d="m6 11 6-6 6 6" />
            </svg>
          </button>
        </div>
      </div>

      <ChatHistoryDrawer
        open={drawerOpen}
        threads={chat.threads}
        activeThreadId={chat.activeThreadId}
        client={client}
        onSelectChat={(threadId) => {
          chat.selectChat(threadId)
          setDrawerOpen(false)
        }}
        onNewChat={() => {
          chat.newChat()
          setDrawerOpen(false)
        }}
        onDeleteChat={(threadId) => {
          chat.deleteChat(threadId)
        }}
        onClearChats={() => {
          chat.clearChats()
        }}
        onNavigate={(tab) => {
          setDrawerOpen(false)
          onNavigate(tab)
        }}
        onClose={() => setDrawerOpen(false)}
      />

      <DraftSheet
        draft={
          chat.pendingDraft && openDraftId === chat.pendingDraft.messageId
            ? chat.pendingDraft.draft
            : null
        }
        draftKey={
          chat.pendingDraft && openDraftId === chat.pendingDraft.messageId
            ? chat.pendingDraft.messageId
            : null
        }
        busy={chat.busy}
        onClose={() => setOpenDraftId(null)}
        onDecision={(approved) => {
          if (chat.pendingDraft && openDraftId === chat.pendingDraft.messageId) {
            const target = chat.pendingDraft
            setOpenDraftId(null)
            chat.decide(target.messageId, target.draft, approved)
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
