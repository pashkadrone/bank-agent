interface Props {
  onOpenAssistant: () => void
}

export function CreateScreen({ onOpenAssistant }: Props) {
  return (
    <section className="screen">
      <div className="screen-header">
        <h1 className="screen-title">Создать</h1>
      </div>

      <div className="stub-card">
        <h2>Новый платёж</h2>
        <p>Создать платёжное поручение можно через встроенного AI-помощника.</p>
        <button type="button" className="btn-primary" onClick={onOpenAssistant}>
          Открыть AI-помощник
        </button>
      </div>
    </section>
  )
}
