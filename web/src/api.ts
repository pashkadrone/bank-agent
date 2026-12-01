// Все запросы к API агента и mock-банка (демо-сбои) — только через этот файл.
import type {
  AgentResponse,
  AuditEvent,
  BankFault,
  BankFaultPayload,
  ClientInfo,
  DocumentSummary,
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
  confirm: (session_id: string, draft_id: string, approved: boolean) =>
    post<AgentResponse>('/api/confirm', { session_id, draft_id, approved }),
  explain: (session_id: string) => post<AgentResponse>('/api/explain', { session_id }),
  clients: () => getJson<ClientInfo[]>('/api/clients'),
  documents: (clientId: number) => getJson<DocumentSummary[]>(`/api/documents?client_id=${clientId}`),
  audit: (limit = 200) => getJson<AuditEvent[]>(`/api/audit?limit=${limit}`),
  bankFaults: async (): Promise<BankFault[]> => {
    const data = await getJson<BankFault[] | { faults?: BankFault[] }>('/bank/_admin/faults')
    return Array.isArray(data) ? data : (data.faults ?? [])
  },
  bankAddFault: (payload: BankFaultPayload) => post<unknown>('/bank/_admin/faults', payload),
  bankReset: () => post<unknown>('/bank/_admin/reset', {}),
}
