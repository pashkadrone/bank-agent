// Журнал действий агента с автообновлением и фильтром по типу события (задача F-07).
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import '../screens/InfoScreen.css'
import type { AuditEvent, AuditEventType } from '../types'

const AUDIT_EVENT_TYPES: readonly AuditEventType[] = [
  'user_message',
  'intent',
  'api_call',
  'api_error',
  'validation_failed',
  'draft_created',
  'confirmation_requested',
  'confirmation_granted',
  'confirmation_denied',
  'confirmation_expired',
  'otp_sent',
  'otp_failed',
  'payment_signed',
  'payment_blocked',
  'forecast',
  'fault_injected',
  'voice_transcribed',
]

const REFRESH_INTERVAL_MS = 3000

function formatTime(ts: string): string {
  if (!ts) return '—'
  const parsed = new Date(ts)
  if (!Number.isNaN(parsed.getTime())) {
    const hh = String(parsed.getHours()).padStart(2, '0')
    const mm = String(parsed.getMinutes()).padStart(2, '0')
    const ss = String(parsed.getSeconds()).padStart(2, '0')
    return `${hh}:${mm}:${ss}`
  }
  const match = /\d{2}:\d{2}:\d{2}/.exec(ts)
  return match ? match[0] : ts
}

function getRowClassName(event: AuditEventType): string {
  if (event === 'confirmation_granted' || event === 'payment_signed') {
    return 'audit-row-ok'
  }
  if (event === 'confirmation_denied' || event === 'confirmation_expired') {
    return 'audit-row-muted'
  }
  if (event === 'api_error' || event === 'payment_blocked') {
    return 'audit-row-danger'
  }
  return ''
}

export function AuditLogView({ onBack }: { onBack: () => void }) {
  const [events, setEvents] = useState<AuditEvent[]>([])
  const [filter, setFilter] = useState<'all' | AuditEventType>('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const list = await api.audit(200)
        if (cancelled) return
        setEvents([...list].reverse())
        setError(null)
      } catch {
        if (cancelled) return
        setError('Не удалось загрузить журнал аудита')
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void load()
    const timerId = window.setInterval(() => {
      void load()
    }, REFRESH_INTERVAL_MS)

    return () => {
      cancelled = true
      window.clearInterval(timerId)
    }
  }, [])

  const visibleEvents = useMemo(() => {
    if (filter === 'all') return events
    return events.filter((ev) => ev.event === filter)
  }, [events, filter])

  return (
    <section className="info-subview audit-view">
      <header className="info-subview-header">
        <button type="button" className="back-btn" onClick={onBack} aria-label="Назад">
          ←
        </button>
        <div className="info-subview-header-text">
          <h1 className="info-subview-title">Журнал действий агента</h1>
          <div className="audit-live-badge">
            <span className="audit-live-dot" aria-hidden="true" />
            <span>Автообновление 3 с</span>
          </div>
        </div>
      </header>

      <div className="info-subview-body">
        <div className="audit-toolbar">
          <select
            className="audit-filter-select"
            aria-label="Фильтр по событию"
            value={filter}
            onChange={(e) => setFilter(e.target.value as 'all' | AuditEventType)}
          >
            <option value="all">Все события</option>
            {AUDIT_EVENT_TYPES.map((eventType) => (
              <option key={eventType} value={eventType}>
                {eventType}
              </option>
            ))}
          </select>
          <span className="audit-count-pill">{visibleEvents.length}</span>
        </div>

        {error && (
          <div className="info-banner info-banner-danger" role="alert">
            {error}
          </div>
        )}

        {loading && events.length === 0 && !error ? (
          <div className="info-empty-card">Загрузка журнала…</div>
        ) : visibleEvents.length === 0 && !error ? (
          <div className="info-empty-card">Событий пока нет</div>
        ) : visibleEvents.length > 0 ? (
          <div className="audit-table-wrap">
            <table className="audit-table">
              <thead>
                <tr>
                  <th>Время</th>
                  <th>Событие</th>
                  <th>Кто</th>
                  <th>request_id</th>
                  <th>Путь</th>
                  <th>Код</th>
                  <th>Сумма</th>
                </tr>
              </thead>
              <tbody>
                {visibleEvents.map((ev, index) => (
                  <tr
                    key={`${ev.ts}-${ev.event}-${ev.request_id ?? 'none'}-${index}`}
                    className={getRowClassName(ev.event)}
                  >
                    <td className="audit-mono">{formatTime(ev.ts)}</td>
                    <td>
                      <span className="audit-event-tag">{ev.event}</span>
                    </td>
                    <td>{ev.actor}</td>
                    <td className="audit-mono">{ev.request_id ?? '—'}</td>
                    <td className="audit-mono">{ev.path ?? '—'}</td>
                    <td className="audit-mono">{ev.http_status ?? '—'}</td>
                    <td className="audit-mono">{ev.amount ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>
    </section>
  )
}
