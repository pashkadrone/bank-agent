import type { ClientInfo } from '../types'
import { shortClientName, sumByCurrency } from '../utils/format'

interface Props {
  open: boolean
  clients: ClientInfo[]
  selectedId: number
  onSelect: (clientId: number) => void
  onClose: () => void
}

export function ClientSheet({ open, clients, selectedId, onSelect, onClose }: Props) {
  if (!open) return null

  return (
    <div className="sheet-backdrop" onClick={onClose} role="presentation">
      <div
        className="sheet-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Выбор клиента"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="sheet-handle" aria-hidden="true" />
        <div className="sheet-header">
          <h2 className="sheet-title">Организации и ИП</h2>
          <button type="button" className="sheet-close" onClick={onClose} aria-label="Закрыть">
            ✕
          </button>
        </div>

        <div className="sheet-list">
          {clients.map((client) => {
            const isSelected = client.id === selectedId
            const sums = sumByCurrency(client.accounts)
            const summary =
              sums.length > 0 ? sums.map((s) => `${s.total} ${s.currency}`).join(' · ') : 'Нет активных счетов'

            return (
              <button
                key={client.id}
                type="button"
                className={`client-option${isSelected ? ' selected' : ''}`}
                onClick={() => {
                  onSelect(client.id)
                  onClose()
                }}
              >
                <div className="client-option-main">
                  <div className="client-option-name">{shortClientName(client.name)}</div>
                  <div className="client-option-meta">
                    <span>ID {client.id}</span>
                    <span>·</span>
                    <span>{summary}</span>
                  </div>
                </div>
                {isSelected && (
                  <span className="client-option-check" aria-hidden="true">
                    ✓
                  </span>
                )}
              </button>
            )
          })}
        </div>
      </div>
    </div>
  )
}
