// Каркас мобильного приложения «СберБизнес» с чатом «Помощник» (F-01 — F-15).
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import { PhoneFrame } from './components/PhoneFrame'
import { TabBar, type TabId } from './components/TabBar'
import { useAssistantChat } from './hooks/useAssistantChat'
import { AssistantScreen } from './screens/AssistantScreen'
import { DocumentsScreen } from './screens/DocumentsScreen'
import { HomeScreen } from './screens/HomeScreen'
import { InfoScreen } from './screens/InfoScreen'
import { ProductsScreen } from './screens/ProductsScreen'
import type { ClientInfo } from './types'

type ScreenId = TabId | 'assistant'

const DEFAULT_CLIENT_ID = 2000000020

export default function App() {
  const [screen, setScreen] = useState<ScreenId>('home')
  const [clients, setClients] = useState<ClientInfo[]>([])
  const [clientId, setClientId] = useState<number>(DEFAULT_CLIENT_ID)
  const chat = useAssistantChat(clientId)

  const approvedCount = useMemo(
    () =>
      chat.threads.reduce(
        (sum, thread) =>
          sum +
          Object.values(thread.decisions).filter((decision) => decision === 'approved').length,
        0,
      ),
    [chat.threads],
  )

  useEffect(() => {
    let cancelled = false
    api
      .clients()
      .then((list) => {
        if (cancelled) return
        setClients(list)
        if (list.length > 0 && !list.some((c) => c.id === DEFAULT_CLIENT_ID)) {
          setClientId(list[0].id)
        }
      })
      .catch(() => {
        // Если агент временно недоступен — не падаем, оставляем пустой список
      })
    return () => {
      cancelled = true
    }
  }, [approvedCount])

  const currentClient = useMemo(
    () => clients.find((c) => c.id === clientId) ?? clients[0] ?? null,
    [clients, clientId],
  )

  function openAssistant() {
    setScreen('assistant')
  }

  function handleSelectTab(tab: TabId) {
    if (tab === 'create') {
      setScreen('assistant')
      chat.send('Хочу создать платёж')
      return
    }
    setScreen(tab)
  }

  function renderScreen() {
    switch (screen) {
      case 'home':
        return (
          <HomeScreen
            client={currentClient}
            clients={clients}
            clientId={clientId}
            onSelectClient={setClientId}
          />
        )
      case 'documents':
        return <DocumentsScreen clientId={clientId} />
      case 'products':
        return <ProductsScreen />
      case 'info':
        return <InfoScreen />
      case 'create':
      case 'assistant':
        return (
          <AssistantScreen
            chat={chat}
            client={currentClient}
            onBack={() => setScreen('home')}
            onNavigate={(tab) => setScreen(tab)}
          />
        )
    }
  }

  return (
    <PhoneFrame>
      <main className="phone-content">{renderScreen()}</main>
      {screen === 'home' && (
        <button
          type="button"
          className="fab-assistant"
          onClick={openAssistant}
          aria-label="Открыть Помощник"
        >
          <span className="fab-assistant-pill">Помощник</span>
          <span className="fab-assistant-circle" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              width="22"
              height="22"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z" />
            </svg>
          </span>
        </button>
      )}
      <TabBar active={screen === 'assistant' ? null : screen} onSelect={handleSelectTab} />
    </PhoneFrame>
  )
}
