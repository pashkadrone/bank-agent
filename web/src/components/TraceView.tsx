import { useState } from 'react'
import type { Basis, StepKind, TraceStep } from '../types'
import './TraceView.css'

const KIND_ICON: Record<StepKind, string> = {
  api_call: '🌐',
  validation: '✔️',
  calculation: '🧮',
  decision: '💡',
  clarify: '❓',
  confirmation: '✋',
  error: '⚠️',
  intent: '🎯',
}

const BASIS_LABEL: Record<Basis, string> = {
  fact: 'ФАКТ из API',
  assumption: 'ДОПУЩЕНИЕ',
  gap: 'НЕТ ДАННЫХ',
  user: 'СО СЛОВ КЛИЕНТА',
}

function pluralSteps(count: number): string {
  const abs = Math.abs(count)
  const mod100 = abs % 100
  const mod10 = abs % 10
  if (mod100 >= 11 && mod100 <= 14) return 'шагов'
  if (mod10 === 1) return 'шаг'
  if (mod10 >= 2 && mod10 <= 4) return 'шага'
  return 'шагов'
}

export function TraceView({ trace }: { trace: TraceStep[] }) {
  const [open, setOpen] = useState(false)

  if (trace.length === 0) return null

  return (
    <div className={`trace-view${open ? ' trace-view-open' : ''}`}>
      <button
        type="button"
        className="trace-toggle"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
      >
        <span className="trace-toggle-label">
          🔍 Как я это сделал · {trace.length} {pluralSteps(trace.length)}
        </span>
        <span className="trace-toggle-chevron" aria-hidden="true">
          {open ? '▴' : '▾'}
        </span>
      </button>

      {open && (
        <ol className="trace-list">
          {trace.map((step, index) => {
            const hasHttpStatus = step.http_status != null
            const isHttpOk =
              step.http_status != null && step.http_status >= 200 && step.http_status < 300
            const hasData = Boolean(step.data) && Object.keys(step.data).length > 0

            return (
              <li key={`${step.n}-${index}`} className={`trace-step trace-step--${step.basis}`}>
                <div className="trace-step-header">
                  <span className="trace-step-icon" aria-hidden="true">
                    {KIND_ICON[step.kind]}
                  </span>
                  <strong className="trace-step-title">{step.title}</strong>
                </div>

                <div className="trace-step-badges">
                  <span className={`trace-badge trace-basis trace-basis-${step.basis}`}>
                    {BASIS_LABEL[step.basis]}
                  </span>
                  {hasHttpStatus && (
                    <span
                      className={`trace-badge trace-http ${isHttpOk ? 'trace-http-ok' : 'trace-http-err'}`}
                    >
                      HTTP {step.http_status}
                    </span>
                  )}
                </div>

                {step.detail && <div className="trace-step-detail">{step.detail}</div>}

                {step.source && <div className="trace-step-source">{step.source}</div>}

                {hasData && (
                  <details className="trace-data">
                    <summary>Данные (JSON)</summary>
                    <pre>{JSON.stringify(step.data, null, 2)}</pre>
                  </details>
                )}
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}
