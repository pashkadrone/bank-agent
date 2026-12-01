// Все запросы к API агента — только через этот файл.
import type { AgentResponse, ClientInfo, DocumentSummary } from './types'

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!r.ok) throw new Error(`Агент недоступен (HTTP ${r.status}). Запущен ли uv run tasks.py agent?`)
  return r.json() as Promise<T>
}

export const api = {
  chat: (session_id: string, client_id: number, message: string) =>
    post<AgentResponse>('/api/chat', { session_id, client_id, message }),
  confirm: (session_id: string, draft_id: string, approved: boolean) =>
    post<AgentResponse>('/api/confirm', { session_id, draft_id, approved }),
  explain: (session_id: string) => post<AgentResponse>('/api/explain', { session_id }),
  clients: async (): Promise<ClientInfo[]> => (await fetch('/api/clients')).json(),
  documents: async (clientId: number): Promise<DocumentSummary[]> =>
    (await fetch(`/api/documents?client_id=${clientId}`)).json(),
}
