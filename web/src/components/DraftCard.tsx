// Карточка черновика платежа. КАРКАС — развивается в задаче F-02 (docs/tasks/frontend.md).
import type { PaymentDraft } from '../types'

interface Props {
  draft: PaymentDraft
  disabled: boolean
  onDecision: (approved: boolean) => void
}

export function DraftCard({ draft, disabled, onDecision }: Props) {
  return (
    <div className="draft">
      <div className="draft-amount">
        {draft.amount} {draft.currency}
      </div>
      <div>
        → {draft.recipient_name} (УНП {draft.recipient_unp})
      </div>
      <div className="muted">{draft.purpose}</div>
      {!disabled && (
        <div className="row">
          <button onClick={() => onDecision(true)}>✅ Подтвердить отправку</button>
          <button onClick={() => onDecision(false)}>❌ Отмена</button>
        </div>
      )}
    </div>
  )
}
