// Компактная карточка статуса черновика платежа в чате (задача F-04).
import type { PaymentDraft } from '../types'
import { formatMoney } from '../utils/format'
import type { DraftDecision } from './DraftSheet'
import './DraftSheet.css'

interface Props {
  draft: PaymentDraft
  decision?: DraftDecision
}

function getStatusMeta(decision?: DraftDecision): { label: string; className: string } {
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
  return {
    label: 'Ожидает подтверждения',
    className: 'draft-status-pill draft-status-pill--pending',
  }
}

export function DraftCard({ draft, decision }: Props) {
  const status = getStatusMeta(decision)

  return (
    <div className="draft-card">
      <div className="draft-card-top">
        <div className="draft-card-amount">
          {formatMoney(draft.amount)}{' '}
          <span className="draft-card-currency">{draft.currency}</span>
        </div>
        <span className={status.className}>{status.label}</span>
      </div>
      <div className="draft-card-recipient">{draft.recipient_name}</div>
      {draft.purpose && <div className="draft-card-purpose">{draft.purpose}</div>}
    </div>
  )
}
