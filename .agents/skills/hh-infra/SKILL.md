---
name: hh-infra
description: "Окружение проекта поиска работы hh.ru: браузер CDP :9222 (hh-browser.service), Playwright MCP (--cdp-endpoint), Xvfb :99, x11vnc, Remmina, браузерный профиль. Use when: «браузер не работает», «капча», «подключи VNC», «проверь окружение», настройка/диагностика перед циклом проекта /home/ayaal/app/hh."
---

# Инфраструктура: CDP-браузер + VNC (диагностика и восстановление)

Проект: `/home/ayaal/app/hh`. Полное описание — раздел «Инфраструктура» в `AGENTS.md`; этот скилл — диагностика и восстановление.

## Архитектура
```
Chromium (systemd user-юнит hh-browser.service)
   ├─ CDP :9222 (--remote-debugging-port, DISPLAY=:99, профиль ~/.pw-mcp-profile)
   ├─ Playwright MCP (opencode) — --cdp-endpoint http://localhost:9222
   └─ Python-скрипты (scripts/cdp_actions.py) — connect_over_cdp("http://localhost:9222")
Xvfb (:99, 1920x1080x24)
   └─ x11vnc (localhost:5901, только 127.0.0.1/[::1])
        └─ Remmina (профиль «Playwright VNC (:99)», VNC 3.8)
```
Цель — единый персистентный браузер с CDP: MCP и Python-скрипты подключаются к одному и тому же экземпляру; при капче — решить вручную в окне Remmina.

| Компонент | Детали |
|---|---|
| Xvfb | `:99`, 1920×1080×24, systemd user-юнит `xvfb.service` |
| hh-browser | Chromium с CDP `:9222`, юнит `hh-browser.service` (`--user-data-dir /home/ayaal/.pw-mcp-profile`, `DISPLAY=:99`, `Restart=on-failure`) |
| x11vnc | `localhost:5901`, юнит `x11vnc.service`, пароль `~/.vnc/passwd` (plaintext: `~/.vnc/vnc-password.txt`) |
| Remmina | профиль `~/.local/share/remmina/playwright-vnc.remmina` (`protocol=VNC`, `server=127.0.0.1:5901`); лог `/tmp/remmina_log_file.log` |
| Playwright MCP | конфиг opencode `~/.config/opencode/opencode.jsonc` → `mcp.playwright` args `--cdp-endpoint http://localhost:9222` (подключается к существующему браузеру, не запускает свой) |
| Профиль браузера | `/home/ayaal/.pw-mcp-profile` — персистентный, залогинен в hh.ru и Google (аккаунт — в `data/PROFILE.md`) |

## Диагностика (по порядку)
1. **Юниты:** `systemctl --user is-active xvfb.service hh-browser.service x11vnc.service` — все `active`. Не активны → `systemctl --user restart xvfb hh-browser x11vnc` (x11vnc требует xvfb: `Requires=xvfb.service`).
2. **CDP:** `python3 scripts/cdp_actions.py status` — exit 0 = браузер работает. Не работает → `systemctl --user restart hh-browser`.
3. **Конфиг MCP:** в `~/.config/opencode/opencode.jsonc` есть `mcp.playwright` с `--cdp-endpoint http://localhost:9222`, `enabled: true`. После изменения конфига — перезапуск opencode.
4. **Браузер работает:** открыть через Playwright MCP страницу резюме R1 из `data/PROFILE.md` (`https://hh.ru/resume/{hash}`) — страница резюме, не логин-форма. Логин-форма → залогиниться вручную через окно Remmina (сессия сохранится в профиле).
5. **Капча:** не решать программно — открыть Remmina (двойной клик по профилю «Playwright VNC (:99)», пароль из keyring) и кликнуть «Я не робот» в окне браузера.

## Ловушки
- **`DISPLAY=:99` обязателен** для браузера (в `Environment` юнита `hh-browser.service`) — без него headed-браузер не поднимется.
- **Chromium sandbox:** Ubuntu 24.04+/AppArmor блокирует unprivileged user namespaces (ошибка «No usable sandbox!») — в юните `hh-browser.service` стоит `--no-sandbox` (выделенный автоматизационный браузер).
- **Один профиль на всё окружение:** не запускать второй Chromium на `~/.pw-mcp-profile` (lock-конфликт) — MCP и скрипты подключаются к запущенному экземпляру через CDP.
- **Не удалять `/home/ayaal/.pw-mcp-profile`** — там логин-состояние и доверие (статический residential-IP + персистентный профиль + залогиненный аккаунт = сессии без капчи).
- **x11vnc только localhost** — с другой машины нужен SSH-туннель: `ssh -L 5901:127.0.0.1:5901 <host>`.
- **VNC-пароль в plaintext** (`~/.vnc/vnc-password.txt`) — не коммитить, не показывать в логах.
- **Снапшоты** Playwright MCP сохраняются в `.playwright-mcp/` в корне проекта — читать их, а не скриншоты.
- **`rg` недоступен** — искать по файлам `grep -n` / `sed -n`.
- Время — MSK (UTC+3).

## Результат
- Все три юнита `active`, CDP работает (`cdp_actions.py status` exit 0), MCP-конфиг корректен, браузер залогинен в hh.ru (проверено по странице резюме).
- При капче — пользователь видит браузер в Remmina и решает её вручную.
