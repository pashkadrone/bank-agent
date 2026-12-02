// Типы ответа агента. Зеркало contracts/agent.py и contracts/audit.py (владелец — lead).
// Когда агент запущен, можно сгенерировать точные типы: `uv run tasks.py types` → src/api-types.ts.
// НЕ менять поля руками — если чего-то не хватает, просить lead через handoff.

export type StepKind =
  | 'intent' | 'clarify' | 'api_call' | 'validation' | 'calculation' | 'decision' | 'confirmation' | 'error'
export type Basis = 'fact' | 'assumption' | 'gap' | 'user'
export type ResponseKind = 'answer' | 'clarification' | 'confirmation_required' | 'otp_required' | 'error'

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

export interface OtpChallenge {
  draft_id: string
  phone_masked: string
  expires_in: number
  attempts_left: number
  demo_code: string | null
}

export interface AgentResponse {
  kind: ResponseKind
  text: string
  trace: TraceStep[]
  draft: PaymentDraft | null
  otp?: OtpChallenge | null
  suggestions: string[]
  request_id: string | null
}

export interface TranscriptionResult {
  text: string
  duration_s: number
  model: string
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

export interface MorningBriefing {
  today: string // ДД.ММ.ГГГГ
  incoming_count: number
  incoming_total: string
  scheduled_count: number
  scheduled_total: string
  verdict: 'enough' | 'not_enough' | 'unknown' | string
  projected_end_balance: string | null
  currency: string
}

export type AuditEventType =
  | 'user_message'
  | 'intent'
  | 'api_call'
  | 'api_error'
  | 'validation_failed'
  | 'draft_created'
  | 'confirmation_requested'
  | 'confirmation_granted'
  | 'confirmation_denied'
  | 'confirmation_expired'
  | 'otp_sent'
  | 'otp_failed'
  | 'payment_signed'
  | 'payment_blocked'
  | 'forecast'
  | 'fault_injected'
  | 'voice_transcribed'

export interface AuditEvent {
  ts: string
  event: AuditEventType
  actor: string
  session_id?: string | null
  request_id?: string | null
  client_id?: number | null
  document_id?: number | null
  http_method?: string | null
  path?: string | null
  http_status?: number | null
  duration_ms?: number | null
  amount?: string | null
  details?: Record<string, unknown>
}

export type FaultMode = 'error' | 'empty' | 'timeout'

export interface BankFaultPayload {
  path_contains: string
  method: string
  status: number
  times: number
  mode: FaultMode
}

export interface BankFault {
  id?: string
  path_contains?: string
  method?: string
  status?: number
  times?: number
  remaining?: number
  mode?: FaultMode | string
}
