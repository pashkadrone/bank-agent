// Оверлей списка чатов в стиле матового стекла (задача F-15).
import { useEffect, useMemo, useState } from 'react'
import type { ChatMessage, ChatThread } from '../hooks/useAssistantChat'
import type { ClientInfo, PaymentDraft } from '../types'
import { formatMoney, shortClientName } from '../utils/format'
import type { TabId } from './TabBar'
import './ChatHistoryDrawer.css'

export interface ChatHistoryDrawerProps {
  open: boolean
  threads: ChatThread[]
  activeThreadId: string
  client: ClientInfo | null
  onSelectChat: (threadId: string) => void
  onNewChat: () => void
  onDeleteChat: (threadId: string) => void
  onClearChats: () => void
  onNavigate: (tab: TabId) => void
  onClose: () => void
}

type BadgeKind = 'approved' | 'pending' | 'unconfirmed' | 'error' | 'forecast' | 'default' | 'empty'

type ConfirmDialogState =
  | { kind: 'single'; threadId: string; title: string }
  | { kind: 'all' }
  | null

interface ThreadCardModel {
  thread: ChatThread
  title: string
  subtitle: string
  badgeKind: BadgeKind
}

const FORECAST_KEYWORDS = [
  'прогноз',
  'хватит ли',
  'плановые',
  'остаток',
  'последние платежи',
  'операц',
]

const LEGAL_FORMS = new Set(['ип', 'ооо', 'оао', 'зао', 'чуп', 'уп', 'одо', 'руп'])

const QUICK_NAV_ITEMS: { tab: TabId; label: string }[] = [
  { tab: 'home', label: 'Главная' },
  { tab: 'documents', label: 'Документы' },
  { tab: 'info', label: 'Инфо' },
]

function stripMarkdown(raw: string): string {
  return raw
    .replace(/\n*[ \t]*_Источник:[^\n]*_[ \t]*(?=\n|$)/g, ' ')
    .replace(/,\s*референс\s+[A-Za-z0-9_-]+/gi, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/^\s*[-*•]\s+/gm, '')
    .replace(/[*_~#>]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

function truncateText(text: string, maxLength: number): string {
  if (text.length <= maxLength) return text
  return `${text.slice(0, maxLength).trimEnd()}…`
}

function getLatestApprovedDraft(thread: ChatThread): PaymentDraft | null {
  for (let i = thread.messages.length - 1; i >= 0; i--) {
    const msg = thread.messages[i]
    if (msg.response?.draft && thread.decisions[msg.id] === 'approved') {
      return msg.response.draft
    }
  }
  return null
}

function getLatestUndecidedDraft(thread: ChatThread): PaymentDraft | null {
  for (let i = thread.messages.length - 1; i >= 0; i--) {
    const msg = thread.messages[i]
    if (msg.response?.draft && !thread.decisions[msg.id]) {
      return msg.response.draft
    }
  }
  return null
}

function getLatestDraft(thread: ChatThread): PaymentDraft | null {
  if (thread.pendingOtp?.draft) return thread.pendingOtp.draft
  if (thread.pendingDraft?.draft) return thread.pendingDraft.draft
  for (let i = thread.messages.length - 1; i >= 0; i--) {
    const draft = thread.messages[i].response?.draft
    if (draft) return draft
  }
  return null
}

function getLastAssistantMessage(thread: ChatThread): ChatMessage | null {
  for (let i = thread.messages.length - 1; i >= 0; i--) {
    if (thread.messages[i].role === 'assistant') {
      return thread.messages[i]
    }
  }
  return null
}

function buildThreadCard(thread: ChatThread): ThreadCardModel {
  const latestDraft = getLatestDraft(thread)
  const firstUserMsg = thread.messages.find((m) => m.role === 'user')
  const lastAssistant = getLastAssistantMessage(thread)

  const title = latestDraft?.recipient_name.trim()
    ? latestDraft.recipient_name.trim()
    : firstUserMsg?.text.trim()
      ? truncateText(firstUserMsg.text.trim(), 28)
      : 'Новый диалог'

  // Приоритет 1: подтверждённый платёж
  const approvedDraft = getLatestApprovedDraft(thread)
  if (approvedDraft) {
    return {
      thread,
      title,
      subtitle: `Отправлено · ${formatMoney(approvedDraft.amount)} ${approvedDraft.currency}`,
      badgeKind: 'approved',
    }
  }

  // Приоритет 2: черновик ожидает подтверждения или код прямо сейчас
  if (thread.pendingDraft || thread.pendingOtp) {
    const pending = thread.pendingOtp?.draft ?? thread.pendingDraft?.draft
    return {
      thread,
      title,
      subtitle: pending
        ? `Черновик ждёт «да» · ${formatMoney(pending.amount)} ${pending.currency}`
        : 'Черновик ждёт «да»',
      badgeKind: 'pending',
    }
  }

  // Приоритет 2б: черновик без решения после перезагрузки (шторка закрыта)
  const undecidedDraft = getLatestUndecidedDraft(thread)
  if (undecidedDraft) {
    return {
      thread,
      title,
      subtitle: `Не подтверждён · ${formatMoney(undecidedDraft.amount)} ${undecidedDraft.currency}`,
      badgeKind: 'unconfirmed',
    }
  }

  // Приоритет 3: ошибка или запрос вне полномочий
  if (lastAssistant) {
    const lowerText = lastAssistant.text.toLowerCase()
    const isOutOfScope =
      lowerText.includes('не входят в мои полномочия') ||
      lowerText.includes('не относится к моим полномочиям')
    const lastKind = lastAssistant.kind ?? lastAssistant.response?.kind
    if (lastKind === 'error' || isOutOfScope) {
      return {
        thread,
        title,
        subtitle: isOutOfScope ? 'Вне полномочий' : 'Ошибка запроса',
        badgeKind: 'error',
      }
    }
  }

  const assistantSnippet = lastAssistant
    ? truncateText(stripMarkdown(lastAssistant.text), 40)
    : ''

  // Приоритет 4: прогноз, остатки, операции, списки
  const hasForecastMention = thread.messages.some((m) => {
    const lower = m.text.toLowerCase()
    return FORECAST_KEYWORDS.some((kw) => lower.includes(kw))
  })
  if (hasForecastMention) {
    return {
      thread,
      title,
      subtitle: assistantSnippet || 'Аналитика и операции',
      badgeKind: 'forecast',
    }
  }

  // Приоритет 5: консультация или пустой диалог
  if (thread.messages.length === 0) {
    return {
      thread,
      title,
      subtitle: 'Новый диалог',
      badgeKind: 'empty',
    }
  }

  return {
    thread,
    title,
    subtitle: assistantSnippet || 'Диалог с помощником',
    badgeKind: 'default',
  }
}

function getClientInitials(client: ClientInfo | null): string {
  if (!client?.name.trim()) return 'СБ'
  const cleaned = shortClientName(client.name)
    .replace(/[«»"'„“()]/g, ' ')
    .trim()
  const words = cleaned.split(/\s+/).filter(Boolean)
  if (words.length === 0) return 'СБ'
  const meaningful = words.filter((word) => !LEGAL_FORMS.has(word.toLowerCase()))
  const source = meaningful.length > 0 ? meaningful : words
  if (source.length >= 2) {
    return `${source[0][0]}${source[1][0]}`.toUpperCase()
  }
  return source[0].slice(0, 2).toUpperCase()
}

function StatusBadge({ kind }: { kind: BadgeKind }) {
  const variantClass = kind === 'empty' ? 'chd-badge--default' : `chd-badge--${kind}`

  return (
    <span className={`chd-badge ${variantClass}`} aria-hidden="true">
      {kind === 'approved' && (
        <svg
          viewBox="0 0 24 24"
          width="18"
          height="18"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M5 12.5 9.8 17.2 19 8" />
        </svg>
      )}
      {kind === 'pending' && (
        <svg
          viewBox="0 0 24 24"
          width="18"
          height="18"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M12 7v6.5" />
          <circle cx="12" cy="17.2" r="1" fill="currentColor" stroke="none" />
        </svg>
      )}
      {kind === 'unconfirmed' && (
        <svg
          viewBox="0 0 24 24"
          width="17"
          height="17"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <circle cx="12" cy="12" r="7.5" />
          <path d="M12 8.5v4l2.5 1.5" />
        </svg>
      )}
      {kind === 'error' && (
        <svg
          viewBox="0 0 24 24"
          width="16"
          height="16"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.3"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M7 7l10 10" />
          <path d="M17 7 7 17" />
        </svg>
      )}
      {kind === 'forecast' && (
        <svg
          viewBox="0 0 24 24"
          width="18"
          height="18"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M6 17 17 6" />
          <path d="M9.5 6H17v7.5" />
        </svg>
      )}
      {kind === 'default' && (
        <svg
          viewBox="0 0 24 24"
          width="18"
          height="18"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M9.3 9.2a2.8 2.8 0 0 1 5.3 1c0 1.6-2.4 2.1-2.4 3.4" />
          <circle cx="12.2" cy="17" r="1" fill="currentColor" stroke="none" />
        </svg>
      )}
      {kind === 'empty' && (
        <svg
          viewBox="0 0 24 24"
          width="17"
          height="17"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M6.5 9h11" />
          <path d="M6.5 13h8" />
          <path d="M6.5 17h5" />
        </svg>
      )}
    </span>
  )
}

export function ChatHistoryDrawer({
  open,
  threads,
  activeThreadId,
  client,
  onSelectChat,
  onNewChat,
  onDeleteChat,
  onClearChats,
  onNavigate,
  onClose,
}: ChatHistoryDrawerProps) {
  const [query, setQuery] = useState('')
  const [confirmState, setConfirmState] = useState<ConfirmDialogState>(null)

  useEffect(() => {
    if (!open) {
      setQuery('')
      setConfirmState(null)
      return
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        if (confirmState !== null) {
          setConfirmState(null)
        } else {
          onClose()
        }
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, confirmState, onClose])

  const cards = useMemo(() => threads.map(buildThreadCard), [threads])

  const filteredCards = useMemo(() => {
    const normalized = query.trim().toLowerCase()
    if (!normalized) return cards
    return cards.filter(
      (item) =>
        item.title.toLowerCase().includes(normalized) ||
        item.subtitle.toLowerCase().includes(normalized) ||
        item.thread.messages.some((m) => m.text.toLowerCase().includes(normalized)),
    )
  }, [cards, query])

  if (!open) return null

  const clientShortName = client ? shortClientName(client.name) : 'СБ'
  const clientInitials = getClientInitials(client)

  return (
    <aside
      className="chat-history-drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="chd-heading"
    >
      <div className="chd-blob chd-blob--emerald" aria-hidden="true" />
      <div className="chd-blob chd-blob--mint" aria-hidden="true" />

      <header className="chd-header">
        <h2 id="chd-heading" className="chd-title">
          Чаты
        </h2>
        <div className="chd-header-actions">
          <button
            type="button"
            className="chd-new-btn"
            onClick={() => {
              onNewChat()
              onClose()
            }}
          >
            <svg
              viewBox="0 0 24 24"
              width="15"
              height="15"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.4"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 5v14" />
              <path d="M5 12h14" />
            </svg>
            <span>Новый</span>
          </button>

          <button
            type="button"
            className="chd-close-btn frost"
            aria-label="Закрыть список чатов"
            onClick={onClose}
          >
            <svg
              viewBox="0 0 24 24"
              width="17"
              height="17"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M6 6l12 12" />
              <path d="M18 6 6 18" />
            </svg>
          </button>
        </div>
      </header>

      <div className="chd-search-wrap">
        <div className="chd-search-box frost">
          <span className="chd-search-icon" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              width="16"
              height="16"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.8-3.8" />
            </svg>
          </span>
          <input
            type="search"
            className="chd-search-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Поиск по чатам…"
            aria-label="Поиск по чатам"
          />
          {query.length > 0 && (
            <button
              type="button"
              className="chd-search-clear"
              aria-label="Очистить поиск"
              onClick={() => setQuery('')}
            >
              <svg
                viewBox="0 0 24 24"
                width="13"
                height="13"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M7 7l10 10" />
                <path d="M17 7 7 17" />
              </svg>
            </button>
          )}
        </div>
      </div>

      <div className="chd-list" aria-label="Список диалогов">
        {filteredCards.length === 0 ? (
          <div className="chd-empty frost" role="status">
            Ничего не найдено
          </div>
        ) : (
          filteredCards.map((item) => {
            const isActive = item.thread.id === activeThreadId
            return (
              <div
                key={item.thread.id}
                className={`chd-card frost${isActive ? ' chd-card--active' : ''}`}
              >
                <button
                  type="button"
                  className="chd-card-main"
                  aria-current={isActive ? 'true' : undefined}
                  onClick={() => {
                    onSelectChat(item.thread.id)
                    onClose()
                  }}
                >
                  <StatusBadge kind={item.badgeKind} />
                  <span className="chd-card-body">
                    <span className="chd-card-top">
                      <span className="chd-card-title">{item.title}</span>
                      <span className="chd-card-time">{item.thread.updatedAt}</span>
                    </span>
                    <span className="chd-card-subtitle">{item.subtitle}</span>
                  </span>
                </button>
                <button
                  type="button"
                  className="chd-delete-btn"
                  aria-label={`Удалить чат ${item.title}`}
                  title="Удалить чат"
                  onClick={() =>
                    setConfirmState({
                      kind: 'single',
                      threadId: item.thread.id,
                      title: item.title,
                    })
                  }
                >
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
                    <path d="M3 6h18" />
                    <path d="M8 6V4.5A1.5 1.5 0 0 1 9.5 3h5A1.5 1.5 0 0 1 16 4.5V6" />
                    <path d="M6 6l1 13.5A1.5 1.5 0 0 0 8.5 21h7a1.5 1.5 0 0 0 1.5-1.5L18 6" />
                    <path d="M10 11v5" />
                    <path d="M14 11v5" />
                  </svg>
                </button>
              </div>
            )
          })
        )}

        {query.trim().length === 0 &&
          (threads.length > 1 || threads.some((t) => t.messages.length > 0)) && (
            <div className="chd-clear-wrap">
              <button
                type="button"
                className="chd-clear-all-btn frost"
                onClick={() => setConfirmState({ kind: 'all' })}
              >
                <svg
                  viewBox="0 0 24 24"
                  width="15"
                  height="15"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M3 6h18" />
                  <path d="M8 6V4.5A1.5 1.5 0 0 1 9.5 3h5A1.5 1.5 0 0 1 16 4.5V6" />
                  <path d="M6 6l1 13.5A1.5 1.5 0 0 0 8.5 21h7a1.5 1.5 0 0 0 1.5-1.5L18 6" />
                </svg>
                <span>Очистить все</span>
              </button>
            </div>
          )}
      </div>

      <nav className="chd-bottom-nav frost" aria-label="Быстрый переход">
        <span className="chd-client-badge" title={clientShortName} aria-label={clientShortName}>
          {clientInitials}
        </span>
        <div className="chd-nav-pills">
          {QUICK_NAV_ITEMS.map((item) => (
            <button
              key={item.tab}
              type="button"
              className="chd-nav-pill"
              onClick={() => {
                onClose()
                onNavigate(item.tab)
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      </nav>

      {confirmState && (
        <div
          className="chd-confirm-backdrop"
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="chd-confirm-title"
          aria-describedby="chd-confirm-desc"
          onClick={(e) => {
            if (e.target === e.currentTarget) setConfirmState(null)
          }}
        >
          <div className="chd-confirm-card">
            <h3 id="chd-confirm-title" className="chd-confirm-title">
              {confirmState.kind === 'single' ? 'Удалить чат?' : 'Очистить все чаты?'}
            </h3>
            <p id="chd-confirm-desc" className="chd-confirm-text">
              {confirmState.kind === 'single'
                ? 'Отменить нельзя.'
                : 'Все чаты этого клиента будут удалены. Отменить нельзя.'}
            </p>
            <div className="chd-confirm-actions">
              <button
                type="button"
                className="chd-confirm-cancel"
                onClick={() => setConfirmState(null)}
              >
                Отмена
              </button>
              <button
                type="button"
                className="chd-confirm-danger"
                onClick={() => {
                  if (confirmState.kind === 'single') {
                    onDeleteChat(confirmState.threadId)
                  } else {
                    onClearChats()
                  }
                  setConfirmState(null)
                }}
              >
                {confirmState.kind === 'single' ? 'Удалить' : 'Очистить все'}
              </button>
            </div>
          </div>
        </div>
      )}
    </aside>
  )
}
