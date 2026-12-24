---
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
