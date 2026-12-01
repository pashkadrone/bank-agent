// Каркас мобильного приложения «СберБизнес» с AI-помощником (задача F-01).
import { useState } from 'react'
import { PhoneFrame } from './components/PhoneFrame'
import { TabBar, type TabId } from './components/TabBar'
import { AssistantScreen } from './screens/AssistantScreen'
import { CreateScreen } from './screens/CreateScreen'
import { DocumentsScreen } from './screens/DocumentsScreen'
import { HomeScreen } from './screens/HomeScreen'
import { InfoScreen } from './screens/InfoScreen'
import { ProductsScreen } from './screens/ProductsScreen'

type ScreenId = TabId | 'assistant'

export default function App() {
  const [screen, setScreen] = useState<ScreenId>('home')

  function openAssistant() {
    setScreen('assistant')
  }

  function renderScreen() {
    switch (screen) {
      case 'home':
        return <HomeScreen onOpenAssistant={openAssistant} />
      case 'documents':
        return <DocumentsScreen />
      case 'create':
        return <CreateScreen onOpenAssistant={openAssistant} />
      case 'products':
        return <ProductsScreen />
      case 'info':
        return <InfoScreen />
      case 'assistant':
        return <AssistantScreen onBack={() => setScreen('home')} />
    }
  }

  return (
    <PhoneFrame>
      <main className="phone-content">{renderScreen()}</main>
      <TabBar active={screen === 'assistant' ? null : screen} onSelect={setScreen} />
    </PhoneFrame>
  )
}
