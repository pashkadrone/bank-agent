import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { DocumentSummary } from '../types'
import { formatMoney } from '../utils/format'
import './DocumentsScreen.css'

type FilterId = 'all' | 'executed' | 'to_sign' | 'drafts'

interface FilterChip {
  id: FilterId
  label: string
}

const FILTER_CHIPS: readonly FilterChip[] = [
  { id: 'all', label: 'Все' },
  { id: 'executed', label: 'Исполненные' },
  { id: 'to_sign', label: 'На подпись' },
  { id: 'drafts', label: 'Черновики' },
]

type ActionId = 'sign' | 'reject' | 'edit' | 'print' | 'delete'

interface SheetAction {
  id: ActionId
  label: string
  danger?: boolean
}

const SHEET_ACTIONS: readonly SheetAction[] = [
  { id: 'sign', label: 'Подписать' },
  { id: 'reject', label: 'Отклонить' },
  { id: 'edit', label: 'Редактировать' },
  { id: 'print', label: 'Печатная форма' },
  { id: 'delete', label: 'Удалить', danger: true },
]

const TOAST_MESSAGE = 'В демо недоступно — попросите AI-помощника'
const TOAST_DURATION_MS = 3000

function matchesFilter(doc: DocumentSummary, filter: FilterId): boolean {
  switch (filter) {
    case 'all':
      return true
    case 'executed':
      return doc.status_id === 17041
    case 'to_sign':
      return doc.status_id === 17010 || doc.status_id === 17015
    case 'drafts':
      return doc.status_id === 17001
  }
}

function getStatusColor(statusId: number): string {
  switch (statusId) {
    case 17041:
      return 'var(--ok)'
    case 17020:
      return 'var(--info)'
    case 17010:
    case 17015:
      return 'var(--warn)'
    case 17050:
      return 'var(--danger)'
    default:
      return 'var(--text-muted)'
  }
}

function renderActionIcon(id: ActionId) {
  switch (id) {
    case 'sign':
      return (
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 19l7-7 3 3-7 7-3-3z" />
          <path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18l5-5z" />
          <path d="M2 2l7.586 7.586" />
          <circle cx="11" cy="11" r="1.5" />
        </svg>
      )
    case 'reject':
      return (
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="9" />
          <path d="M15 9l-6 6" />
          <path d="M9 9l6 6" />
        </svg>
      )
    case 'edit':
      return (
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 20h9" />
          <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
        </svg>
      )
    case 'print':
      return (
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M6 9V3h12v6" />
          <path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2" />
          <rect x="6" y="14" width="12" height="7" rx="1" />
        </svg>
      )
    case 'delete':
      return (
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 6h18" />
          <path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2" />
          <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
          <path d="M10 11v6" />
          <path d="M14 11v6" />
        </svg>
      )
  }
}

export function DocumentsScreen({ clientId }: { clientId: number }) {
  const [filter, setFilter] = useState<FilterId>('all')
  const [docs, setDocs] = useState<DocumentSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [selectedDoc, setSelectedDoc] = useState<DocumentSummary | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    setSelectedDoc(null)

    api
      .documents(clientId)
      .then((list) => {
        if (!cancelled) setDocs(list)
      })
      .catch(() => {
        if (!cancelled) {
          setDocs([])
          setError('Не удалось загрузить документы. Проверьте, запущен ли сервер.')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [clientId, reloadKey])

  useEffect(() => {
    if (!selectedDoc) return
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        setSelectedDoc(null)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [selectedDoc])

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current)
      }
    }
  }, [])

  const groupedDocs = useMemo(() => {
    const byDate = new Map<string, DocumentSummary[]>()
    for (const doc of docs) {
      if (!matchesFilter(doc, filter)) continue
      const key = doc.date ?? 'Без даты'
      const bucket = byDate.get(key)
      if (bucket) {
        bucket.push(doc)
      } else {
        byDate.set(key, [doc])
      }
    }
    return Array.from(byDate.entries(), ([date, items]) => ({ date, items }))
  }, [docs, filter])

  function handleActionClick() {
    setSelectedDoc(null)
    setToast(TOAST_MESSAGE)
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current)
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null)
      toastTimerRef.current = null
    }, TOAST_DURATION_MS)
  }

  return (
    <div className="docs-screen">
      <header className="docs-header">
        <div className="docs-topbar">
          <span aria-hidden="true" />
          <h1 className="docs-title">Статусы документов</h1>
          <button
            type="button"
            className={`docs-filter-btn${filter !== 'all' ? ' has-filter' : ''}`}
            onClick={() => setFilter('all')}
            aria-label={filter !== 'all' ? 'Сбросить фильтр' : 'Фильтр документов'}
            title={filter !== 'all' ? 'Сбросить фильтр' : 'Фильтр документов'}
          >
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round">
              <path d="M4 7h16" />
              <path d="M7 12h10" />
              <path d="M10 17h4" />
            </svg>
          </button>
        </div>

        <div className="docs-chips" role="tablist" aria-label="Фильтр статусов документов">
          {FILTER_CHIPS.map((chip) => {
            const isActive = chip.id === filter
            return (
              <button
                key={chip.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                className={`docs-chip${isActive ? ' active' : ''}`}
                onClick={() => setFilter(chip.id)}
              >
                {chip.label}
              </button>
            )
          })}
        </div>
      </header>

      <div className="docs-body">
        {loading ? (
          <div className="docs-state">Загружаем документы…</div>
        ) : error ? (
          <div className="docs-state">
            <div className="docs-state-error">
              <p>{error}</p>
              <button
                type="button"
                className="docs-retry-btn"
                onClick={() => setReloadKey((prev) => prev + 1)}
              >
                Повторить
              </button>
            </div>
          </div>
        ) : groupedDocs.length === 0 ? (
          <div className="docs-state">Документов нет</div>
        ) : (
          groupedDocs.map((group) => (
            <section key={group.date} className="docs-group" aria-label={`Документы за ${group.date}`}>
              <div className="docs-date">{group.date}</div>
              {group.items.map((doc) => (
                <button
                  key={doc.id}
                  type="button"
                  className="docs-card"
                  onClick={() => setSelectedDoc(doc)}
                >
                  <div className="docs-card-top">
                    <span className="docs-status">
                      <span
                        className="docs-status-dot"
                        style={{ backgroundColor: getStatusColor(doc.status_id) }}
                        aria-hidden="true"
                      />
                      <span className="docs-status-text">{doc.status_name}</span>
                    </span>
                    {doc.is_favorite && (
                      <span className="docs-star" aria-label="Избранное" title="Избранное">
                        ★
                      </span>
                    )}
                  </div>

                  <div className="docs-card-amount">
                    {formatMoney(doc.amount)}{' '}
                    <span className="docs-card-currency">{doc.currency}</span>
                  </div>
                  <div className="docs-card-subtitle">Платёж юридическому лицу</div>
                  <div className="docs-card-counterparty">
                    {doc.counterparty ?? 'Получатель не указан'}
                  </div>
                </button>
              ))}
            </section>
          ))
        )}
      </div>

      {selectedDoc !== null && (
        <div
          className="docs-sheet-backdrop"
          onClick={() => setSelectedDoc(null)}
          role="presentation"
        >
          <div
            className="docs-sheet-panel"
            role="dialog"
            aria-modal="true"
            aria-label="Действия"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="docs-sheet-handle" aria-hidden="true" />
            <h2 className="docs-sheet-title">Действия</h2>
            <div className="docs-sheet-list">
              {SHEET_ACTIONS.map((action) => (
                <button
                  key={action.id}
                  type="button"
                  className={`docs-sheet-item${action.danger ? ' danger' : ''}`}
                  onClick={handleActionClick}
                >
                  <span className="docs-sheet-icon" aria-hidden="true">
                    {renderActionIcon(action.id)}
                  </span>
                  <span>{action.label}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {toast !== null && (
        <div className="docs-toast" role="status" aria-live="polite">
          {toast}
        </div>
      )}
    </div>
  )
}
