# web/

Владелец: **frontend**. Остальные роли эту папку не меняют — пишут просьбу в свой handoff.
Общие правила: ../AGENTS.md. Задачи: ../docs/tasks/frontend.md

**Что делаем:** веб-макет мобильного приложения «СберБизнес» со встроенным AI-помощником.
Образцы и описание экранов, цвета: `../docs/design/README.md` и `../docs/design/reference/*.jpg` — сверяйся с ними.

Стек: Vite + React 19 + TypeScript. Без лишних библиотек; можно Tailwind, если очень хочется (через `npm install`, запись в handoff).
- Запросы к агенту — только через `src/api.ts`. Типы — `src/types.ts` (зеркало `contracts/agent.py`, не придумывать поля).
- Компоненты — в `src/components/`, один компонент = один файл.
- Проверка: `uv run tasks.py check-web` (eslint + сборка TypeScript) должна быть зелёной.
