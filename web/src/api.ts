// Все запросы к API агента и mock-банка (демо-сбои) — только через этот файл.
import type {
  AgentResponse,
  AuditEvent,
  BankFault,
  BankFaultPayload,
  ClientInfo,
  DocumentSummary,
  MorningBriefing,
  TranscriptionResult,
} from './types'

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!r.ok) throw new Error(`Сервер недоступен (HTTP ${r.status}).`)
  return r.json() as Promise<T>
}

async function getJson<T>(path: string): Promise<T> {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`Ошибка запроса (HTTP ${r.status}).`)
  return r.json() as Promise<T>
}

export const api = {
  chat: (session_id: string, client_id: number, message: string) =>
    post<AgentResponse>('/api/chat', { session_id, client_id, message }),
  confirm: (session_id: string, draft_id: string, approved: boolean, otp?: string) =>
    post<AgentResponse>(
      '/api/confirm',
      otp !== undefined ? { session_id, draft_id, approved, otp } : { session_id, draft_id, approved },
    ),
  explain: (session_id: string) => post<AgentResponse>('/api/explain', { session_id }),
  transcribe: async (blob: Blob, filename = 'voice.webm'): Promise<TranscriptionResult> => {
    const form = new FormData()
    form.append('file', blob, filename)
    const r = await fetch('/api/transcribe', { method: 'POST', body: form })
    if (!r.ok) {
      let detail = `Ошибка распознавания (HTTP ${r.status}).`
      try {
        const body = (await r.json()) as { detail?: string }
        if (body.detail) detail = body.detail
      } catch {
        // не JSON — используем общее сообщение
      }
      throw new Error(detail)
    }
    return r.json() as Promise<TranscriptionResult>
  },
  clients: () => getJson<ClientInfo[]>('/api/clients'),
  documents: (clientId: number) => getJson<DocumentSummary[]>(`/api/documents?client_id=${clientId}`),
  briefing: (clientId: number) => getJson<MorningBriefing>(`/api/briefing?client_id=${clientId}`),
  audit: (limit = 200) => getJson<AuditEvent[]>(`/api/audit?limit=${limit}`),
  bankFaults: async (): Promise<BankFault[]> => {
    const data = await getJson<BankFault[] | { faults?: BankFault[] }>('/bank/_admin/faults')
    return Array.isArray(data) ? data : (data.faults ?? [])
  },
  bankAddFault: (payload: BankFaultPayload) => post<unknown>('/bank/_admin/faults', payload),
  bankReset: () => post<unknown>('/bank/_admin/reset', {}),
}
