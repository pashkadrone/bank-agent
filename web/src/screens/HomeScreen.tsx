interface Props {
  onOpenAssistant: () => void
}

export function HomeScreen({ onOpenAssistant }: Props) {
  return (
    <section className="screen">
      <div className="screen-header">
        <h1 className="screen-title">Главная</h1>
        <span className="screen-badge">СберБизнес</span>
      </div>

      <div className="stub-card">
        <h2>Счета и операции</h2>
        <p>Экран «Главная» будет наполнен в задаче F-02: остатки по счетам, выбор клиента и список операций.</p>
      </div>

      <button type="button" className="fab-chat" onClick={onOpenAssistant}>
        <span className="fab-chat-dot" aria-hidden="true">
          💬
        </span>
        <span>AI-помощник</span>
      </button>
    </section>
  )
}
