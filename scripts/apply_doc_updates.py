#!/usr/bin/env python3
"""Обновление документации под docker-инфраструктуру браузерного стека.

Заменяет описания systemd-юнитов (xvfb/hh-browser/x11vnc) на docker-compose
контейнер hh-browser в:
  - AGENTS.md (раздел «Инфраструктура» + строка «Юниты» в «Ключевых путях»)
  - .agents/skills/hh-infra/SKILL.md (полная перезапись)
  - docs/process.md, .agents/skills/hh-apply/SKILL.md,
    .agents/skills/hh-vacancy-search/SKILL.md, .opencode/agents/hh-scraper.md
  (одноразовые точечные замены)

Использование:
  python3 apply_doc_updates.py --dry-run   # показать diff, ничего не менять
  python3 apply_doc_updates.py             # применить (бэкап в .scratch/docker/backup/)
"""
import difflib
import os
import shutil
import sys
import time

ROOT = "/home/ayaal/app/hh"
BACKUP_DIR = os.path.join(ROOT, ".scratch", "docker", "backup")

NEW_INFRA_SECTION = """## Инфраструктура
Браузерный стек (сервер без десктопа) — docker-compose, контейнер `hh-browser` (образ `hh-playwright-browser:local`, база `mcr.microsoft.com/playwright:v1.64.1-noble`):
- `entrypoint.sh` (PID 1): Xvfb `:99` (1920×1080×24, wait-loop `xdpyinfo`) → x11vnc `:5901` (localhost, пароль `~/.vnc/passwd`) → Chromium с CDP `:9222` (`--user-data-dir /home/pwuser/pw-profile` = bind `~/.pw-mcp-profile`, `DISPLAY=:99`, `--no-sandbox`)
- `network_mode: host` — CDP на `127.0.0.1:9222` хоста (Chrome 136+ биндит DevTools только на loopback, `--remote-debugging-address` игнорируется), VNC на `127.0.0.1:5901`
- `user: "1000:1000"` — профиль `~/.pw-mcp-profile` принадлежит uid 1000 (pwuser в образе = uid 1001 → EACCES)
- Playwright MCP (`.opencode/opencode.jsonc`) — `--cdp-endpoint http://localhost:9222`: подключается к тому же браузеру, не запускает свой
- Python-скрипты (`scripts/cdp_actions.py`) — `playwright.sync_api.connect_over_cdp("http://localhost:9222")`

| Компонент | Назначение | Проверка |
|---|---|---|
| `hh-browser` (контейнер) | Xvfb :99 + x11vnc :5901 + Chromium CDP :9222 | `python3 scripts/cdp_actions.py status` (exit 0 = работает); `docker compose ps` (healthy) |

Запуск (после перезагрузки/впервые): `cd /home/ayaal/app/hh && docker compose up -d` (автозапуск: `restart: unless-stopped`). Логи: `docker logs hh-browser`. Перезапуск: `docker compose restart` (смена конфига — `up -d --force-recreate`).
Капча (exit 2) → решить вручную через VNC (Remmina), затем повторить команду.
Один профиль браузера на всё окружение: не запускать второй Chromium на `~/.pw-mcp-profile` (lock-конфликт).
Старые systemd-юниты (`~/.config/systemd/user/{xvfb,x11vnc,hh-browser}.service`) — disabled + masked; откат: `docker compose down && systemctl --user unmask xvfb x11vnc hh-browser && systemctl --user enable --now xvfb x11vnc hh-browser`.

Sandbox: Ubuntu 24.04+/AppArmor блокирует unprivileged user namespaces (ошибка «No usable sandbox!») — в `entrypoint.sh` стоит `--no-sandbox` (выделенный автоматизационный браузер в контейнере).
"""

NEW_KEYPATHS_LINE = "- Docker: `Dockerfile`, `docker-compose.yml`, `entrypoint.sh` (корень проекта); история миграции: `.scratch/docker/MIGRATION.md`"

NEW_SKILL_INFRA = """---
name: hh-infra
description: "Окружение проекта поиска работы hh.ru: браузер CDP :9222 (docker-контейнер hh-browser), Playwright MCP (--cdp-endpoint), Xvfb :99, x11vnc, Remmina, браузерный профиль. Use when: «браузер не работает», «капча», «подключи VNC», «проверь окружение», настройка/диагностика перед циклом проекта /home/ayaal/app/hh."
---

# Инфраструктура: CDP-браузер + VNC (диагностика и восстановление)

Проект: `/home/ayaal/app/hh`. Полное описание — раздел «Инфраструктура» в `AGENTS.md`; этот скилл — диагностика и восстановление.

## Архитектура
```
Контейнер hh-browser (docker compose, network_mode: host, user 1000:1000)
└─ PID 1: Chromium (entrypoint.sh)
   ├─ CDP :9222 (--remote-debugging-port, DISPLAY=:99, профиль /home/pwuser/pw-profile = ~/.pw-mcp-profile)
   ├─ Playwright MCP (opencode) — --cdp-endpoint http://localhost:9222
   └─ Python-скрипты (scripts/cdp_actions.py) — connect_over_cdp("http://localhost:9222")
   ├─ Xvfb (:99, 1920x1080x24, поднят entrypoint.sh, wait-loop xdpyinfo)
   └─ x11vnc (localhost:5901, только 127.0.0.1/[::1], поднят entrypoint.sh)
        └─ Remmina (профиль «Playwright VNC (:99)», VNC 3.8)
```
Цель — единый персистентный браузер с CDP: MCP и Python-скрипты подключаются к одному и тому же экземпляру; при капче — решить вручную в окне Remmina.

| Компонент | Детали |
|---|---|
| Контейнер | `hh-browser`, образ `hh-playwright-browser:local` (база `mcr.microsoft.com/playwright:v1.64.1-noble`); файлы: `Dockerfile`, `docker-compose.yml`, `entrypoint.sh` (корень проекта) |
| Xvfb | `:99`, 1920×1080×24, поднят `entrypoint.sh` (готовность — wait-loop `xdpyinfo`) |
| Chromium | CDP `:9222`, `--user-data-dir /home/pwuser/pw-profile` (bind `~/.pw-mcp-profile`), `DISPLAY=:99`, `--no-sandbox`, `--disable-dev-shm-usage` |
| x11vnc | `localhost:5901`, пароль `~/.vnc/passwd` (plaintext: `~/.vnc/vnc-password.txt`), ro-mount в контейнер |
| Remmina | профиль `~/.local/share/remmina/playwright-vnc.remmina` (`protocol=VNC`, `server=127.0.0.1:5901`); лог `/tmp/remmina_log_file.log` |
| Playwright MCP | конфиг opencode `~/.config/opencode/opencode.jsonc` → `mcp.playwright` args `--cdp-endpoint http://localhost:9222` (подключается к существующему браузеру, не запускает свой) |
| Профиль браузера | `/home/ayaal/.pw-mcp-profile` — персистентный, залогинен в hh.ru и Google (аккаунт — в `data/PROFILE.md`), владелец uid 1000 |

## Диагностика (по порядку)
1. **Контейнер:** `cd /home/ayaal/app/hh && docker compose ps` — `hh-browser` в статусе `Up (healthy)`. Не поднят/не healthy → `docker logs hh-browser | tail -n 50` («Chromium cannot read and write to its data directory» = uid mismatch; «chromium binary not found» = сломан образ).
2. **Перезапуск:** `docker compose restart`. Смена `docker-compose.yml` → `docker compose up -d --force-recreate`; смена `Dockerfile`/`entrypoint.sh` → сначала `docker compose build`.
3. **CDP:** `python3 scripts/cdp_actions.py status` — exit 0 = браузер работает.
4. **Конфиг MCP:** в `~/.config/opencode/opencode.jsonc` есть `mcp.playwright` с `--cdp-endpoint http://localhost:9222`, `enabled: true`. После изменения конфига — перезапуск opencode.
5. **Браузер работает:** открыть через Playwright MCP страницу резюме R1 из `data/PROFILE.md` (`https://hh.ru/resume/{hash}`) — страница резюме, не логин-форма. Логин-форма → залогиниться вручную через окно Remmina (сессия сохранится в профиле).
6. **Капча:** не решать программно — открыть Remmina (двойной клик по профилю «Playwright VNC (:99)», пароль из keyring) и кликнуть «Я не робот» в окне браузера.

## Ловушки
- **`user: "1000:1000"` обязателен** в `docker-compose.yml` — профиль `~/.pw-mcp-profile` принадлежит uid 1000; pwuser в образе playwright = uid 1001 → EACCES («Chromium cannot read and write to its data directory»).
- **`network_mode: host` обязателен** — Chrome 136+ биндит DevTools только на loopback и игнорирует `--remote-debugging-address`; при host-сети CDP попадает на `127.0.0.1:9222` хоста (VNC — на `127.0.0.1:5901`). Не возвращаться к `ports:` — CDP станет недоступен с хоста.
- **Chromium sandbox:** AppArmor блокирует unprivileged user namespaces (ошибка «No usable sandbox!») — `--no-sandbox` в `entrypoint.sh` (выделенный автоматизационный браузер в контейнере).
- **Один профиль на всё окружение:** не запускать второй Chromium на `~/.pw-mcp-profile` (lock-конфликт) — MCP и скрипты подключаются к запущенному экземпляру через CDP. Старые systemd-юниты disabled + masked (защита от случайного запуска).
- **Не удалять `/home/ayaal/.pw-mcp-profile`** — там логин-состояние и доверие (статический residential-IP + персистентный профиль + залогиненный аккаунт = сессии без капчи).
- **x11vnc только localhost** — с другой машины нужен SSH-туннель: `ssh -L 5901:127.0.0.1:5901 <host>`.
- **VNC-пароль в plaintext** (`~/.vnc/vnc-password.txt`) — не коммитить, не показывать в логах.
- **Снапшоты** Playwright MCP сохраняются в `.playwright-mcp/` в корне проекта — читать их, а не скриншоты.
- **`rg` недоступен** — искать по файлам `grep -n` / `sed -n`.
- Время — MSK (UTC+3).

## Результат
- Контейнер `Up (healthy)`, CDP работает (`cdp_actions.py status` exit 0), MCP-конфиг корректен, браузер залогинен в hh.ru (проверено по странице резюме).
- При капче — пользователь видит браузер в Remmina и решает её вручную.
"""

# (относительный путь, тип операции, параметры)
TASKS = [
    ("AGENTS.md", "section", {"header": "## Инфраструктура", "new": NEW_INFRA_SECTION}),
    ("AGENTS.md", "line", {"marker": "Юниты: `~/.config/systemd/user", "new": NEW_KEYPATHS_LINE}),
    (".agents/skills/hh-infra/SKILL.md", "full", {"new": NEW_SKILL_INFRA}),
    ("docs/process.md", "sub", {
        "old": "Браузер: Chromium с CDP `:9222` (systemd user-юнит `hh-browser.service`, профиль `/home/ayaal/.pw-mcp-profile`, `DISPLAY=:99`)",
        "new": "Браузер: Chromium с CDP `:9222` (docker-контейнер `hh-browser`, профиль `~/.pw-mcp-profile`, `DISPLAY=:99`)",
    }),
    (".agents/skills/hh-apply/SKILL.md", "sub", {
        "old": "(юнит `hh-browser.service`, профиль `~/.pw-mcp-profile`)",
        "new": "(docker-контейнер `hh-browser`, профиль `~/.pw-mcp-profile`)",
    }),
    (".agents/skills/hh-vacancy-search/SKILL.md", "sub", {
        "old": "(юнит `hh-browser.service`, профиль `~/.pw-mcp-profile`, `DISPLAY=:99`)",
        "new": "(docker-контейнер `hh-browser`, профиль `~/.pw-mcp-profile`, `DISPLAY=:99`)",
    }),
    (".opencode/agents/hh-scraper.md", "sub", {
        "old": "браузер один (юнит `hh-browser.service`, CDP :9222)",
        "new": "браузер один (docker-контейнер `hh-browser`, CDP :9222)",
    }),
]


def apply_op(text, op, params):
    """Возвращает (новый_текст, статус)."""
    if op == "full":
        return params["new"], "ok"
    if op == "section":
        lines = text.splitlines(keepends=True)
        start = None
        for i, l in enumerate(lines):
            if l.strip() == params["header"]:
                start = i
                break
        if start is None:
            if params["new"].splitlines()[0] in text:
                return text, "already"
            return text, "missing-header"
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if lines[j].startswith("## "):
                end = j
                break
        return "".join(lines[:start]) + params["new"] + "".join(lines[end:]), "ok"
    if op == "line":
        lines = text.splitlines(keepends=True)
        for i, l in enumerate(lines):
            if params["marker"] in l:
                lines[i] = params["new"] + "\n"
                return "".join(lines), "ok"
        if params["new"] in text:
            return text, "already"
        return text, "missing-line"
    if op == "sub":
        if params["old"] in text:
            return text.replace(params["old"], params["new"], 1), "ok"
        if params["new"] in text:
            return text, "already"
        return text, "missing-sub"
    return text, "unknown-op"


def main():
    dry_run = "--dry-run" in sys.argv
    results = []
    file_cache = {}
    file_new = {}

    for rel, op, params in TASKS:
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            results.append((rel, "file-not-found", ""))
            continue
        if rel not in file_cache:
            with open(path, encoding="utf-8") as f:
                file_cache[rel] = f.read()
        base = file_new.get(rel, file_cache[rel])
        new_text, status = apply_op(base, op, params)
        file_new[rel] = new_text
        label = {
            "ok": "изменено",
            "already": "уже применено",
            "missing-header": "ОШИБКА: заголовок не найден",
            "missing-line": "ОШИБКА: строка не найдена",
            "missing-sub": "ОШИБКА: подстрока не найдена",
            "file-not-found": "ОШИБКА: файл не найден",
        }[status]
        results.append((rel, label, ""))
        if dry_run and status == "ok":
            diff = difflib.unified_diff(
                file_cache[rel].splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{rel}", tofile=f"b/{rel}",
            )
            print("".join(diff))

    print("\n=== Итог ===")
    errors = 0
    for rel, label, _ in results:
        print(f"  {rel}: {label}")
        if label.startswith("ОШИБКА"):
            errors += 1

    if dry_run:
        print("\n--dry-run: файлы НЕ изменены.")
        sys.exit(1 if errors else 0)

    if errors:
        print("\nЕсть ошибки — ничего не записано. Проверьте текст файлов.")
        sys.exit(1)

    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    written = set()
    for rel, new_text in file_new.items():
        if rel in written or new_text == file_cache.get(rel):
            continue
        written.add(rel)
        src = os.path.join(ROOT, rel)
        bak = os.path.join(BACKUP_DIR, f"{stamp}_{'_'.join(rel.split('/'))}")
        shutil.copy2(src, bak)
        with open(src, "w", encoding="utf-8") as f:
            f.write(new_text)
        print(f"  записано: {rel} (бэкап: {os.path.relpath(bak, ROOT)})")
    print("Готово.")


if __name__ == "__main__":
    main()
