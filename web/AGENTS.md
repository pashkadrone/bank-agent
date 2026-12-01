# web/

Владелец: **frontend**. Остальные роли эту папку не меняют — пишут просьбу в свой handoff.
Общие правила: ../AGENTS.md. Задачи: ../docs/tasks/frontend.md

Стек: Vite + React 19 + TypeScript. Без лишних библиотек; можно Tailwind, если очень хочется (через `npm install`, запись в handoff).
- Запросы к агенту — только через `src/api.ts`. Типы — `src/types.ts` (зеркало `contracts/agent.py`, не придумывать поля).
- Компоненты — в `src/components/`, один компонент = один файл.
- Проверка: `make check-web` (eslint + сборка TypeScript) должна быть зелёной.
