// Экран «Продукты и сервисы» (задача F-07, по образцу docs/design/reference/slide-07.jpg).
import { useEffect, useRef, useState } from 'react'
import './ProductsScreen.css'

interface FinanceTile {
  id: string
  title: string
  emoji: string
  tone: 'deposits' | 'credits' | 'cards' | 'application'
}

interface BusinessService {
  id: string
  title: string
  subtitle: string
  emoji: string
  badge: string
  badgeVariant: 'dark' | 'light'
  tone: 'counterparty' | 'payroll'
}

const FINANCE_TILES: readonly FinanceTile[] = [
  { id: 'deposits', title: 'Депозиты', emoji: '🐷', tone: 'deposits' },
  { id: 'credits', title: 'Кредиты', emoji: '💰', tone: 'credits' },
  { id: 'cards', title: 'Карты', emoji: '💳', tone: 'cards' },
  { id: 'application', title: 'Заявка на продукт', emoji: '✈️', tone: 'application' },
]

const BUSINESS_SERVICES: readonly BusinessService[] = [
  {
    id: 'counterparty',
    title: 'Проверка контрагента',
    subtitle: 'Проверяйте, а не рискуйте',
    emoji: '🔍',
    badge: 'Хит',
    badgeVariant: 'dark',
    tone: 'counterparty',
  },
  {
    id: 'payroll',
    title: 'Зарплатный проект',
    subtitle: 'Зачисляйте зарплату на выгодных условиях',
    emoji: '💼',
    badge: 'Подключено',
    badgeVariant: 'light',
    tone: 'payroll',
  },
]

const TOAST_DURATION_MS = 2500

export function ProductsScreen() {
  const [toastCount, setToastCount] = useState(0)
  const [toastVisible, setToastVisible] = useState(false)
  const timerRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current)
      }
    }
  }, [])

  function showDemoToast() {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
    }
    setToastCount((prev) => prev + 1)
    setToastVisible(true)
    timerRef.current = window.setTimeout(() => {
      setToastVisible(false)
      timerRef.current = null
    }, TOAST_DURATION_MS)
  }

  return (
    <section className="products-screen" aria-label="Продукты и сервисы">
      <header className="products-header">
        <h1 className="products-title">Продукты и сервисы</h1>
      </header>

      <div className="products-body">
        <div className="products-section-card">
          <div className="products-section-heading">
            <span className="products-section-dot" aria-hidden="true" />
            <h2 className="products-section-title">ФИНАНСЫ</h2>
          </div>

          <div className="finance-grid">
            {FINANCE_TILES.map((tile) => (
              <button
                key={tile.id}
                type="button"
                className={`finance-tile finance-tile--${tile.tone}`}
                onClick={showDemoToast}
              >
                <span className="finance-tile-title">{tile.title}</span>
                <span className="finance-tile-visual" aria-hidden="true">
                  <span className="finance-tile-emoji">{tile.emoji}</span>
                </span>
              </button>
            ))}
          </div>
        </div>

        <div className="products-services-block">
          <div className="products-section-heading products-section-heading--loose">
            <span className="products-section-dot" aria-hidden="true" />
            <h2 className="products-section-title">СЕРВИСЫ ДЛЯ БИЗНЕСА</h2>
          </div>

          <div className="services-list">
            {BUSINESS_SERVICES.map((service) => (
              <button
                key={service.id}
                type="button"
                className="service-card"
                onClick={showDemoToast}
              >
                <span
                  className={`service-icon service-icon--${service.tone}`}
                  aria-hidden="true"
                >
                  {service.emoji}
                </span>

                <span className="service-content">
                  <span className="service-top-row">
                    <span className="service-title">{service.title}</span>
                    <span className={`service-badge service-badge--${service.badgeVariant}`}>
                      {service.badge}
                    </span>
                  </span>
                  <span className="service-subtitle">{service.subtitle}</span>
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>

      {toastVisible && (
        <div
          key={toastCount}
          className="products-toast"
          role="status"
          aria-live="polite"
        >
          В демо недоступно
        </div>
      )}
    </section>
  )
}
