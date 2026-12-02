// Нижняя шторка подтверждения черновика платежа (задача F-04).
import { useEffect, useRef } from 'react'
import type { PaymentDraft } from '../types'
import { formatMoney } from '../utils/format'
import './DraftSheet.css'

export type DraftDecision = 'approved' | 'cancelled'

interface Props {
  draft: PaymentDraft | null
  draftKey: string | null
  busy: boolean
  onDecision: (approved: boolean) => void
  onClose?: () => void
}

export function DraftSheet({ draft, draftKey, busy, onDecision, onClose }: Props) {
  const lockedKeyRef = useRef<string | null>(null)

  useEffect(() => {
    if (!draft || !draftKey || !onClose) return
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape' && !busy) {
        onClose?.()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [draft, draftKey, busy, onClose])

  if (!draft || !draftKey) {
    lockedKeyRef.current = null
    return null
  }

  const activeDraft = draft
  const activeKey = draftKey

  function handleClick(approved: boolean) {
    if (busy) return
    if (lockedKeyRef.current === activeKey) return
    lockedKeyRef.current = activeKey
    onDecision(approved)
  }

  const fields: { label: string; value: string; mono?: boolean }[] = [
    { label: 'Получатель', value: activeDraft.recipient_name },
    { label: 'УНП получателя', value: activeDraft.recipient_unp, mono: true },
    { label: 'Счёт получателя', value: activeDraft.recipient_account, mono: true },
    { label: 'Банк получателя', value: activeDraft.recipient_bank ?? 'Не указан' },
    { label: 'Назначение', value: activeDraft.purpose },
    { label: 'Счёт списания', value: activeDraft.payer_account, mono: true },
    {
      label: 'На основе платежа №',
      value:
        activeDraft.based_on_document_id != null
          ? String(activeDraft.based_on_document_id)
          : 'Новый платёж',
      mono: activeDraft.based_on_document_id != null,
    },
  ]

  return (
    <div
      className="draft-sheet-backdrop"
      onClick={(e) => {
        if (!busy && e.target === e.currentTarget) {
          onClose?.()
        }
      }}
    >
      <div
        className="draft-sheet-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="draft-sheet-title"
      >
        <div className="draft-sheet-header">
          <div className="draft-sheet-handle" aria-hidden="true" />
          <div className="draft-sheet-header-row">
            <h2 id="draft-sheet-title" className="draft-sheet-title">
              Проверьте платёж
            </h2>
            {onClose && (
              <button
                type="button"
                className="draft-sheet-close"
                disabled={busy}
                onClick={onClose}
                aria-label="Свернуть окно проверки"
              >
                ✕
              </button>
            )}
          </div>
        </div>

        <div className="draft-sheet-body">
          <div className="draft-sheet-hero">
            <span className="draft-sheet-amount-label">Сумма платежа</span>
            <div className="draft-sheet-amount">
              {formatMoney(activeDraft.amount)}{' '}
              <span className="draft-sheet-currency">{activeDraft.currency}</span>
            </div>
          </div>

          {activeDraft.warnings.length > 0 && (
            <div className="draft-warnings" role="region" aria-label="Предупреждения">
              {activeDraft.warnings.map((warning, idx) => (
                <div key={`${idx}-${warning}`} className="draft-warning" role="alert">
                  <span className="draft-warning-icon" aria-hidden="true">
                    ⚠️
                  </span>
                  <span className="draft-warning-text">{warning}</span>
                </div>
              ))}
            </div>
          )}

          <dl className="draft-sheet-fields">
            {fields.map((field) => (
              <div key={field.label} className="draft-field-row">
                <dt className="draft-field-label">{field.label}</dt>
                <dd
                  className={`draft-field-value${field.mono ? ' draft-field-value--mono' : ''}`}
                >
                  {field.value}
                </dd>
              </div>
            ))}
          </dl>
        </div>

        <div className="draft-sheet-footer">
          <button
            type="button"
            className="draft-btn-approve"
            disabled={busy}
            onClick={() => handleClick(true)}
          >
            Подписать и отправить
          </button>
          <button
            type="button"
            className="draft-btn-cancel"
            disabled={busy}
            onClick={() => handleClick(false)}
          >
            Отмена
          </button>
        </div>
      </div>
    </div>
  )
}
