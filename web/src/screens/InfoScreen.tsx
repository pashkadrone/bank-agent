// Экран «Инфо»: навигация в «Журнал действий агента» (F-07) и «Режим жюри» (F-08).
import { useEffect, useState } from 'react'
import { AuditLogView } from '../components/AuditLogView'
import { JuryModeView } from '../components/JuryModeView'
import './InfoScreen.css'

type InfoSubview = 'menu' | 'audit' | 'jury'

interface StubMenuItem {
  id: string
  icon: string
  title: string
  subtitle: string
}

const STUB_ITEMS: readonly StubMenuItem[] = [
  {
    id: 'about',
    icon: '🏦',
    title: 'О приложении СберБизнес',
    subtitle: 'Демо-контур AI-помощника для ИП',
  },
  {
    id: 'support',
    icon: '🎧',
    title: 'Служба поддержки',
    subtitle: 'Чат и линия поддержки бизнеса',
  },
  {
    id: 'tariffs',
    icon: '📄',
    title: 'Тарифы и документы',
    subtitle: 'Условия обслуживания и комиссии',
  },
]

export function InfoScreen() {
  const [subview, setSubview] = useState<InfoSubview>('menu')
  const [toastVisible, setToastVisible] = useState(false)
  const [toastSeq, setToastSeq] = useState(0)

  useEffect(() => {
    if (toastSeq === 0) return
    const timerId = window.setTimeout(() => {
      setToastVisible(false)
    }, 2200)
    return () => {
      window.clearTimeout(timerId)
    }
  }, [toastSeq])

  function showDemoToast() {
    setToastVisible(true)
    setToastSeq((n) => n + 1)
  }

  if (subview === 'audit') {
    return <AuditLogView onBack={() => setSubview('menu')} />
  }

  if (subview === 'jury') {
    return <JuryModeView onBack={() => setSubview('menu')} />
  }

  return (
    <section className="screen info-screen">
      <div className="screen-header">
        <h1 className="screen-title">Инфо</h1>
      </div>

      <div className="info-section-label">Инструменты контроля и демо</div>
      <div className="info-card-list">
        <button
          type="button"
          className="info-menu-card info-menu-card-featured"
          onClick={() => setSubview('audit')}
        >
          <span className="info-menu-card-body">
            <span className="info-menu-card-title">📋 Журнал действий агента</span>
            <span className="info-menu-card-subtitle">Аудит операций в реальном времени</span>
          </span>
          <span className="info-menu-chevron" aria-hidden="true">
            ›
          </span>
        </button>

        <button
          type="button"
          className="info-menu-card info-menu-card-featured"
          onClick={() => setSubview('jury')}
        >
          <span className="info-menu-card-body">
            <span className="info-menu-card-title">🧪 Режим жюри</span>
            <span className="info-menu-card-subtitle">
              Демо-сбои mock-банка для проверки устойчивости
            </span>
          </span>
          <span className="info-menu-chevron" aria-hidden="true">
            ›
          </span>
        </button>
      </div>

      <div className="info-section-label">Справочная информация</div>
      <div className="info-stub-group">
        {STUB_ITEMS.map((item) => (
          <button
            key={item.id}
            type="button"
            className="info-stub-row"
            onClick={showDemoToast}
          >
            <span className="info-stub-icon" aria-hidden="true">
              {item.icon}
            </span>
            <span className="info-menu-card-body">
              <span className="info-menu-card-title">{item.title}</span>
              <span className="info-menu-card-subtitle">{item.subtitle}</span>
            </span>
            <span className="info-menu-chevron" aria-hidden="true">
              ›
            </span>
          </button>
        ))}
      </div>

      {toastVisible && (
        <div className="info-toast" role="status" aria-live="polite">
          В демо недоступно
        </div>
      )}
    </section>
  )
}
