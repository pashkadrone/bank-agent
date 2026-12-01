// Каркас мобильного приложения «СберБизнес» с AI-помощником (F-01, F-02).
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import { PhoneFrame } from './components/PhoneFrame'
import { TabBar, type TabId } from './components/TabBar'
import { AssistantScreen } from './screens/AssistantScreen'
import { CreateScreen } from './screens/CreateScreen'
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
  }, [])

  const currentClient = useMemo(
    () => clients.find((c) => c.id === clientId) ?? clients[0] ?? null,
    [clients, clientId],
  )

  function openAssistant() {
    setScreen('assistant')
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
            onOpenAssistant={openAssistant}
          />
        )
      case 'documents':
        return <DocumentsScreen />
      case 'create':
        return <CreateScreen onOpenAssistant={openAssistant} />
      case 'products':
        return <ProductsScreen />
      case 'info':
        return <InfoScreen />
      case 'assistant':
        return <AssistantScreen clientId={clientId} onBack={() => setScreen('home')} />
    }
  }

  return (
    <PhoneFrame>
      <main className="phone-content">{renderScreen()}</main>
      <TabBar active={screen === 'assistant' ? null : screen} onSelect={setScreen} />
    </PhoneFrame>
  )
}
