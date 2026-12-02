"""Команды проекта — одинаково работают на Windows и macOS.

Запуск из корня репозитория:  uv run tasks.py <команда> [--real]

  setup       поставить зависимости Python и фронта
  dev         всё сразу: банк :8000 + агент :8001 + интерфейс http://localhost:5173 (Ctrl+C — остановить)
  bank        только mock-банк        (http://localhost:8000/docs)
  agent       только API агента       (http://localhost:8001/docs)
  web         только интерфейс        (http://localhost:5173)
  check       ВСЁ: линтер, тесты, сборка фронта. Пушить только при зелёном!
  check-py    только Python
  check-web   только фронт
  fixtures    пересобрать data/fixtures из data/raw
  types       TypeScript-типы из API агента (агент должен быть запущен)
  llm         скачать локальную модель в Ollama
  whisper     скачать модель распознавания речи (голосовой ввод), один раз
  reset-log   очистить logs/audit.jsonl и logs/llm.jsonl
  demo-check  предполётная проверка демо: прогон S1–S15 по HTTP (сначала запусти dev --real в другом окне)

  --real      с настоящим агентом (LLM), иначе — заглушка FakeAgent. Пример: uv run tasks.py dev --real
  --lan       открыть интерфейс для сети по https (заходить на https://<IP этого компьютера>:5173, предупреждение
              браузера о сертификате — «Дополнительно → Перейти»; https нужен для микрофона)
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
PY = [sys.executable, "-m"]


def npm() -> str:
    exe = shutil.which("npm")
    if exe is None:
        sys.exit("Не найден npm. Установи Node.js 20+ с https://nodejs.org и открой терминал заново.")
    return exe


def run(cmd: list[str], cwd: Path = ROOT) -> None:
    print("→", " ".join(Path(c).name if i == 0 else c for i, c in enumerate(cmd)), flush=True)
    code = subprocess.call(cmd, cwd=cwd)
    if code != 0:
        sys.exit(f"\n✗ Команда завершилась с ошибкой (код {code}). Исправь и запусти снова.")


def uvicorn(app: str, port: int, reload: bool = True) -> list[str]:
    cmd = [*PY, "uvicorn", app, "--port", str(port)]
    if reload:
        cmd += ["--reload", "--reload-dir", "agent", "--reload-dir", "contracts", "--reload-dir", "mock_bank"]
    return cmd


def _stop(*_: object) -> None:
    raise KeyboardInterrupt


LAN = False  # --lan: интерфейс доступен из локальной сети


def lan_ip() -> str:
    """IP этого компьютера в локальной сети (UDP-сокет ничего не отправляет, только выбирает интерфейс)."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "<IP>"


def busy_ports(ports: tuple[int, ...] = (8000, 8001, 5173)) -> list[int]:
    """Порты, на которых уже кто-то слушает (на Windows сироты uvicorn держат порт, и запросы уходят в старый код)."""
    import socket

    busy = []
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                busy.append(port)
    return busy


def start_all() -> None:
    busy = busy_ports()
    if busy:
        ports = ", ".join(map(str, busy))
        print(f"✗ Порты уже заняты: {ports} — похоже, демо уже запущено или остались старые процессы.")
        if os.name == "nt":
            print("  Найти и убить: netstat -ano | findstr :8001, затем taskkill /PID <номер> /F (см. docs/run.md)")
        else:
            print("  Найти и убить: lsof -ti :8000 -ti :8001 -ti :5173 | xargs kill")
        sys.exit(1)
    # Ctrl+C и закрытие окна терминала одинаково останавливают все три процесса.
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    procs = [
        subprocess.Popen(uvicorn("mock_bank.app:app", 8000), cwd=ROOT),
        subprocess.Popen(uvicorn("agent.server:app", 8001), cwd=ROOT),
        subprocess.Popen(
            [npm(), "run", "dev", *(["--", "--host"] if LAN else [])],
            cwd=WEB,
            env={**os.environ, "LAN_HTTPS": "1"} if LAN else None,
        ),
    ]
    print(f"\n✓ Запущено (агент: {os.environ['AGENT']}). Интерфейс: http://localhost:5173   Остановить: Ctrl+C\n")
    if LAN:
        print(f"  По сети: https://{lan_ip()}:5173  (предупреждение о сертификате → «Дополнительно» → «Перейти»)\n")
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
        print("\n✗ Один из процессов упал — смотри сообщения выше.")
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        print("Остановлено.")


def check_py() -> None:
    run([*PY, "ruff", "check", ".", "--fix"])
    run([*PY, "ruff", "format", "."])
    run([*PY, "pytest", "-q"])


def check_web() -> None:
    run([npm(), "run", "lint"], cwd=WEB)
    run([npm(), "run", "build"], cwd=WEB)


def load_env() -> None:
    """Читает .env (KEY=VALUE) — удобнее, чем переменные окружения на Windows. Пример: .env.example."""
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


def main() -> None:
    # Windows-консоль по умолчанию не в UTF-8: русский текст и стрелки ломаются. Чиним для себя и дочерних процессов.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    load_env()
    args = sys.argv[1:]
    real = "--real" in args
    global LAN
    LAN = "--lan" in args
    args = [a for a in args if a not in ("--real", "--lan")]
    os.environ["AGENT"] = "real" if real else os.environ.get("AGENT", "fake")
    cmd = args[0] if args else "help"

    if cmd == "setup":
        run(["uv", "sync"])
        run([npm(), "install"], cwd=WEB)
    elif cmd == "dev":
        start_all()
    elif cmd == "bank":
        run(uvicorn("mock_bank.app:app", 8000))
    elif cmd == "agent":
        run(uvicorn("agent.server:app", 8001))
    elif cmd == "web":
        run([npm(), "run", "dev"], cwd=WEB)
    elif cmd == "check":
        check_py()
        check_web()
        print("\n✓ Всё зелёное — можно коммитить и пушить.")
    elif cmd == "check-py":
        check_py()
    elif cmd == "check-web":
        check_web()
    elif cmd == "fixtures":
        run([sys.executable, "scripts/build_fixtures.py"])
    elif cmd == "types":
        run([npm(), "run", "gen:types"], cwd=WEB)
    elif cmd == "llm":
        run(["ollama", "pull", os.environ.get("LLM_MODEL", "eriktonon/qwen3.8-uncensored")])
    elif cmd == "whisper":
        from agent import speech

        print("Загружаю модель Whisper (при первом запуске скачивается)…", flush=True)
        print(f"✓ Модель Whisper {speech.preload()} готова")
    elif cmd == "demo-check":
        sys.exit(subprocess.call([sys.executable, "scripts/demo_check.py"], cwd=ROOT))
    elif cmd == "reset-log":
        (ROOT / "logs" / "audit.jsonl").unlink(missing_ok=True)
        (ROOT / "logs" / "llm.jsonl").unlink(missing_ok=True)
        print("Журнал очищен.")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
