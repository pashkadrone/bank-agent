import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { ClientSheet } from '../components/ClientSheet'
import type { ClientInfo, DocumentSummary } from '../types'
import { formatMoney, last4, shortClientName, sumByCurrency } from '../utils/format'

type OpsTab = 'all' | 'in' | 'out'

// В «Операциях по счетам» показываем только подписанные/проведённые платежи (17020 Принят банком, 17041 Исполнен).
const ACCOUNT_OPERATION_STATUSES = new Set([17020, 17041])

interface Props {
  client: ClientInfo | null
  clients: ClientInfo[]
  clientId: number
  onSelectClient: (clientId: number) => void
  onOpenAssistant: () => void
}

const PROMO_CARDS = [
  { id: 'channel', title: 'Канал для бизнеса', emoji: '✈️', theme: 'promo-teal' },
  { id: 'ref', title: 'Реферальная программа', emoji: '⭐', theme: 'promo-slate' },
  { id: 'dms', title: 'ДМС для бизнеса', emoji: '🛡️', theme: 'promo-green' },
  { id: 'card', title: 'Бизнес-карта', emoji: '💳', theme: 'promo-ocean' },
]

export function HomeScreen({ client, clients, clientId, onSelectClient, onOpenAssistant }: Props) {
  const [sheetOpen, setSheetOpen] = useState(false)
  const [opsTab, setOpsTab] = useState<OpsTab>('all')
  const [docs, setDocs] = useState<DocumentSummary[]>([])
  const [loadingDocs, setLoadingDocs] = useState(true)
  const [docsError, setDocsError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoadingDocs(true)
    setDocsError(null)
    api
      .documents(clientId)
      .then((list) => {
        if (!cancelled) setDocs(list)
      })
      .catch(() => {
        if (!cancelled) {
          setDocs([])
          setDocsError('Не удалось загрузить операции. Проверьте, запущен ли агент.')
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingDocs(false)
      })
    return () => {
      cancelled = true
    }
  }, [clientId])

  const totals = useMemo(() => sumByCurrency(client?.accounts ?? []), [client])

  const groupedDocs = useMemo(() => {
    if (opsTab === 'in') return []
    const groups: { date: string; items: DocumentSummary[] }[] = []
    for (const doc of docs) {
      if (!ACCOUNT_OPERATION_STATUSES.has(doc.status_id)) continue
      const dateKey = doc.date ?? 'Без даты'
      const last = groups[groups.length - 1]
      if (last && last.date === dateKey) {
        last.items.push(doc)
      } else {
        groups.push({ date: dateKey, items: [doc] })
      }
    }
    return groups
  }, [docs, opsTab])

  const displayName = client ? shortClientName(client.name) : 'Загрузка…'

  return (
    <div className="home-screen">
      {/* Серая волнистая шапка со счетами (как на slide-05 правый телефон) */}
      <section className="home-hero">
        <div className="home-topbar">
          <button
            type="button"
            className="client-trigger"
            onClick={() => setSheetOpen(true)}
            aria-label="Сменить организацию"
          >
            <span className="client-avatar" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="22" height="22" fill="none">
                <circle cx="9.5" cy="10" r="1.4" fill="#6b7278" />
                <circle cx="14.5" cy="10" r="1.4" fill="#6b7278" />
                <path d="M9 14.5c1 .9 2.2 1.3 3.5 1.2 1.2-.1 2.1-.6 2.7-1.4" stroke="#6b7278" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
            </span>
            <span className="client-name">{displayName}</span>
            <span className="client-chevron" aria-hidden="true">
              ▾
            </span>
          </button>

          <div className="home-topbar-actions">
            <button type="button" className="icon-circle-btn" aria-label="Настройки" title="Настройки">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
              </svg>
            </button>
            <button type="button" className="icon-circle-btn" aria-label="Уведомления" title="Уведомления">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
                <path d="M13.73 21a2 2 0 0 1-3.46 0" />
              </svg>
            </button>
          </div>
        </div>

        {/* Блок «Всего доступно на счетах» + список счетов */}
        <div className="balance-block">
          <div className="balance-caption">Всего доступно на счетах:</div>
          {totals.length > 0 ? (
            <div className="balance-totals">
              {totals.map((item) => (
                <div key={item.currency} className="balance-total-row">
                  <span className="balance-total-amount">{item.total}</span>{' '}
                  <span className="balance-total-currency">{item.currency}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="balance-total-row">
              <span className="balance-total-amount">0,00</span>{' '}
              <span className="balance-total-currency">BYN</span>
            </div>
          )}

          {client && client.accounts.length > 0 ? (
            <div className="accounts-list">
              {client.accounts.map((acc) => (
                <div key={acc.accountNumber} className="account-chip">
                  <span className="account-last4">•• {last4(acc.accountNumber)}</span>
                  <span className="account-amount">
                    {formatMoney(acc.balance)} {acc.currency}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="accounts-empty">Счетов пока нет</div>
          )}
        </div>

        <div className="hero-dots" aria-hidden="true">
          <span className="hero-dot active" />
          <span className="hero-dot" />
          <span className="hero-dot" />
        </div>
      </section>

      <div className="home-body">
        {/* Плитки «На подпись» и «Переписка» */}
        <div className="quick-tiles">
          <div className="quick-tile">
            <span className="quick-tile-icon" aria-hidden="true">
              ✍️
            </span>
            <div>
              <div className="quick-tile-title">На подпись</div>
              <div className="quick-tile-sub">Новых: 2</div>
            </div>
          </div>
          <div className="quick-tile">
            <span className="quick-tile-icon" aria-hidden="true">
              ✉️
            </span>
            <div>
              <div className="quick-tile-title">Переписка</div>
              <div className="quick-tile-sub">Новых: 3</div>
            </div>
          </div>
        </div>

        {/* Горизонтальная лента промо-карточек (градиенты + эмодзи, без картинок) */}
        <div className="promo-strip" aria-label="Предложения для бизнеса">
          {PROMO_CARDS.map((card) => (
            <div key={card.id} className={`promo-card ${card.theme}`}>
              <div className="promo-card-title">{card.title}</div>
              <div className="promo-card-emoji" aria-hidden="true">
                {card.emoji}
              </div>
            </div>
          ))}
        </div>

        {/* Белая карточка «ОПЕРАЦИИ ПО СЧЕТАМ» */}
        <section className="ops-card">
          <div className="ops-header">
            <div className="ops-header-left">
              <span className="ops-icon" aria-hidden="true">
                ⇄
              </span>
              <div>
                <h2 className="ops-title">ОПЕРАЦИИ ПО СЧЕТАМ</h2>
                <div className="ops-subtitle">За все время</div>
              </div>
            </div>
            <span className="ops-filter-icon" aria-hidden="true">
              ☰
            </span>
          </div>

          <div className="ops-tabs" role="tablist" aria-label="Фильтр операций">
            <button
              type="button"
              role="tab"
              aria-selected={opsTab === 'all'}
              className={`ops-tab${opsTab === 'all' ? ' active' : ''}`}
              onClick={() => setOpsTab('all')}
            >
              Все
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={opsTab === 'in'}
              className={`ops-tab${opsTab === 'in' ? ' active' : ''}`}
              onClick={() => setOpsTab('in')}
            >
              Поступления
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={opsTab === 'out'}
              className={`ops-tab${opsTab === 'out' ? ' active' : ''}`}
              onClick={() => setOpsTab('out')}
            >
              Списания
            </button>
          </div>

          {loadingDocs ? (
            <div className="ops-empty">Загружаем операции…</div>
          ) : docsError ? (
            <div className="ops-empty">{docsError}</div>
          ) : opsTab === 'in' ? (
            <div className="ops-empty">Поступлений нет</div>
          ) : groupedDocs.length === 0 ? (
            <div className="ops-empty">Операций пока нет</div>
          ) : (
            <div className="ops-list">
              {groupedDocs.map((group) => (
                <div key={group.date} className="ops-group">
                  <div className="ops-date">{group.date}</div>
                  {group.items.map((doc) => (
                    <div key={doc.id} className="ops-row">
                      <div className="ops-amount">
                        − {formatMoney(doc.amount)} <span className="ops-currency">{doc.currency}</span>
                      </div>
                      <div className="ops-counterparty">{doc.counterparty ?? 'Получатель не указан'}</div>
                      {doc.purpose && <div className="ops-purpose">{doc.purpose}</div>}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Плавающая круглая кнопка чата с подписью-подсказкой «AI-помощник» */}
      <button type="button" className="fab-assistant" onClick={onOpenAssistant} aria-label="Открыть AI-помощник">
        <span className="fab-assistant-pill">AI-помощник</span>
        <span className="fab-assistant-circle" aria-hidden="true">
          💬
        </span>
      </button>

      <ClientSheet
        open={sheetOpen}
        clients={clients}
        selectedId={clientId}
        onSelect={onSelectClient}
        onClose={() => setSheetOpen(false)}
      />
    </div>
  )
}
