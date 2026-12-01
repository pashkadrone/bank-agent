// Панель управления демо-сбоями mock-банка для жюри (задача F-08, D-004).
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import '../screens/InfoScreen.css'
import type { BankFault, BankFaultPayload } from '../types'

const BANK_UNAVAILABLE_MESSAGE =
  'Mock-банк недоступен или эндпоинты сбоев (B-07) ещё не включены. Проверьте, запущен ли uv run tasks.py bank.'

interface FaultPreset {
  label: string
  hint: string
  tone: 'danger' | 'warn' | 'info'
  payload: BankFaultPayload
}

const FAULT_PRESETS: readonly FaultPreset[] = [
  {
    label: 'Документы → ошибка 500',
    hint: 'GET /documents · HTTP 500 · 1 раз',
    tone: 'danger',
    payload: {
      path_contains: '/documents',
      method: 'GET',
      status: 500,
      times: 1,
      mode: 'error',
    },
  },
  {
    label: 'Документы → пустой ответ',
    hint: 'GET /documents · HTTP 200 · [] · 1 раз',
    tone: 'warn',
    payload: {
      path_contains: '/documents',
      method: 'GET',
      status: 200,
      times: 1,
      mode: 'empty',
    },
  },
  {
    label: 'Баланс → тайм-аут',
    hint: 'GET /balance · HTTP 504 · 1 раз',
    tone: 'info',
    payload: {
      path_contains: '/balance',
      method: 'GET',
      status: 504,
      times: 1,
      mode: 'timeout',
    },
  },
]

function getFaultModeClass(mode?: string): string {
  if (mode === 'empty') return 'jury-fault-mode jury-fault-mode-empty'
  if (mode === 'timeout') return 'jury-fault-mode jury-fault-mode-timeout'
  return 'jury-fault-mode'
}

export function JuryModeView({ onBack }: { onBack: () => void }) {
  const [faults, setFaults] = useState<BankFault[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)
  const mountedRef = useRef(true)

  const loadFaults = useCallback(async () => {
    try {
      const list = await api.bankFaults()
      if (!mountedRef.current) return
      setFaults(list)
      setUnavailable(false)
    } catch {
      if (!mountedRef.current) return
      setFaults([])
      setUnavailable(true)
    } finally {
      if (mountedRef.current) {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    mountedRef.current = true
    void loadFaults()
    return () => {
      mountedRef.current = false
    }
  }, [loadFaults])

  async function handleAddFault(preset: FaultPreset) {
    if (busy) return
    setBusy(true)
    setFeedback(null)
    let failed = false
    try {
      await api.bankAddFault(preset.payload)
      if (mountedRef.current) {
        setFeedback(`Сбой добавлен: ${preset.label}`)
      }
    } catch {
      failed = true
    }
    await loadFaults()
    if (mountedRef.current) {
      if (failed) {
        setUnavailable(true)
      }
      setBusy(false)
    }
  }

  async function handleReset() {
    if (busy) return
    setBusy(true)
    setFeedback(null)
    let failed = false
    try {
      await api.bankReset()
      if (mountedRef.current) {
        setFeedback('Все сбои и созданные документы сброшены')
      }
    } catch {
      failed = true
    }
    await loadFaults()
    if (mountedRef.current) {
      if (failed) {
        setUnavailable(true)
      }
      setBusy(false)
    }
  }

  return (
    <section className="info-subview jury-view">
      <header className="info-subview-header">
        <button type="button" className="back-btn" onClick={onBack} aria-label="Назад">
          ←
        </button>
        <div className="info-subview-header-text">
          <h1 className="info-subview-title">🧪 Режим жюри</h1>
          <div className="info-subview-subtitle">Управление демо-сбоями mock-банка</div>
        </div>
      </header>

      <div className="info-subview-body">
        {unavailable && (
          <div className="info-banner info-banner-warn" role="status">
            {BANK_UNAVAILABLE_MESSAGE}
          </div>
        )}

        {feedback && !unavailable && (
          <div className="info-banner info-banner-ok" role="status">
            {feedback}
          </div>
        )}

        <div className="jury-card">
          <h2 className="jury-card-title">Сценарии сбоев</h2>
          <div className="jury-actions">
            {FAULT_PRESETS.map((preset) => (
              <button
                key={preset.label}
                type="button"
                className={`jury-action-btn jury-action-${preset.tone}`}
                disabled={busy}
                onClick={() => void handleAddFault(preset)}
              >
                <span className="jury-action-label">{preset.label}</span>
                <span className="jury-action-hint">{preset.hint}</span>
              </button>
            ))}

            <button
              type="button"
              className="jury-reset-btn"
              disabled={busy}
              onClick={() => void handleReset()}
            >
              Сбросить всё
            </button>
          </div>
        </div>

        <div className="jury-card">
          <div className="jury-card-header">
            <h2 className="jury-card-title">Активные сбои ({faults.length})</h2>
            <button
              type="button"
              className="jury-refresh-btn"
              disabled={busy}
              onClick={() => void loadFaults()}
            >
              Обновить
            </button>
          </div>

          {loading ? (
            <div className="jury-faults-empty">Проверка состояния mock-банка…</div>
          ) : faults.length === 0 ? (
            <div className="jury-faults-empty">Активных сбоев нет</div>
          ) : (
            <ul className="jury-faults-list">
              {faults.map((fault, index) => {
                const count = fault.remaining ?? fault.times
                return (
                  <li
                    key={fault.id ?? `${fault.method ?? 'ANY'}-${fault.path_contains ?? ''}-${index}`}
                    className="jury-fault-item"
                  >
                    <div className="jury-fault-top">
                      <span className="jury-fault-route">
                        {fault.method ?? 'ANY'} {fault.path_contains ?? '*'}
                      </span>
                      <span className={getFaultModeClass(fault.mode)}>
                        {fault.mode ?? 'error'}
                      </span>
                    </div>
                    <div className="jury-fault-meta">
                      <span>HTTP {fault.status ?? '—'}</span>
                      {count !== undefined && <span>осталось: {count}</span>}
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </div>
    </section>
  )
}
