// Компактная карточка статуса черновика платежа в чате (задача F-04).
import type { PaymentDraft } from '../types'
import { formatMoney } from '../utils/format'
import type { DraftDecision } from './DraftSheet'
import './DraftSheet.css'

interface Props {
  draft: PaymentDraft
  decision?: DraftDecision
  isActivePending?: boolean
  disabled?: boolean
  onOpen?: () => void
  onRecreate?: () => void
}

function getStatusMeta(
  decision?: DraftDecision,
  isActivePending = false,
): { label: string; className: string } {
  if (decision === 'approved') {
    return {
      label: 'Отправлено',
      className: 'draft-status-pill draft-status-pill--approved',
    }
  }
  if (decision === 'cancelled') {
    return {
      label: 'Отменено',
      className: 'draft-status-pill draft-status-pill--cancelled',
    }
  }
  if (isActivePending) {
    return {
      label: 'Ожидает подтверждения',
      className: 'draft-status-pill draft-status-pill--pending',
    }
  }
  return {
    label: 'Не подтверждён',
    className: 'draft-status-pill draft-status-pill--unconfirmed',
  }
}

export function DraftCard({
  draft,
  decision,
  isActivePending = false,
  disabled = false,
  onOpen,
  onRecreate,
}: Props) {
  const status = getStatusMeta(decision, isActivePending)
  const interactive = isActivePending && Boolean(onOpen)
  const canRecreate = !isActivePending && decision !== 'approved' && Boolean(onRecreate)

  const content = (
    <>
      <div className="draft-card-top">
        <div className="draft-card-amount">
          {formatMoney(draft.amount)}{' '}
          <span className="draft-card-currency">{draft.currency}</span>
        </div>
        <span className={status.className}>{status.label}</span>
      </div>
      <div className="draft-card-recipient">{draft.recipient_name}</div>
      {draft.purpose && <div className="draft-card-purpose">{draft.purpose}</div>}
      {interactive && (
        <div className="draft-card-cta">
          <span>Проверить реквизиты и подписать</span>
          <span className="draft-card-cta-arrow" aria-hidden="true">
            ›
          </span>
        </div>
      )}
      {canRecreate && (
        <button
          type="button"
          className="draft-card-recreate"
          disabled={disabled}
          onClick={onRecreate}
        >
          <span>Подготовить черновик заново (с SMS-подтверждением)</span>
          <span className="draft-card-cta-arrow" aria-hidden="true">
            ›
          </span>
        </button>
      )}
    </>
  )

  if (interactive) {
    return (
      <button
        type="button"
        className="draft-card draft-card--interactive"
        disabled={disabled}
        onClick={onOpen}
      >
        {content}
      </button>
    )
  }

  return <div className="draft-card">{content}</div>
}
