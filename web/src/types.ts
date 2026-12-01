// Типы ответа агента. Зеркало contracts/agent.py (владелец — lead).
// Когда агент запущен, можно сгенерировать точные типы: `uv run tasks.py types` → src/api-types.ts.
// НЕ менять поля руками — если чего-то не хватает, просить lead через handoff.

export type StepKind =
  | 'intent' | 'clarify' | 'api_call' | 'validation' | 'calculation' | 'decision' | 'confirmation' | 'error'
export type Basis = 'fact' | 'assumption' | 'gap' | 'user'
export type ResponseKind = 'answer' | 'clarification' | 'confirmation_required' | 'error'

export interface TraceStep {
  n: number
  kind: StepKind
  title: string
  detail: string
  basis: Basis
  source: string | null
  http_status: number | null
  data: Record<string, unknown>
}

export interface PaymentDraft {
  draft_id: string
  client_id: number
  payer_account: string
  amount: string
  currency: string
  recipient_name: string
  recipient_unp: string
  recipient_account: string
  recipient_bank: string | null
  purpose: string
  based_on_document_id: number | null
  warnings: string[]
}

export interface AgentResponse {
  kind: ResponseKind
  text: string
  trace: TraceStep[]
  draft: PaymentDraft | null
  suggestions: string[]
  request_id: string | null
}

export interface ClientInfo {
  id: number
  name: string
  accounts: { accountNumber: string; balance: string; currency: string }[]
}

export interface DocumentSummary {
  id: number
  date: string | null // ДД.ММ.ГГГГ
  amount: string | null
  currency: string
  counterparty: string | null
  purpose: string | null
  payer_account: string | null
  status_id: number
  status_name: string
  is_favorite: boolean
}
