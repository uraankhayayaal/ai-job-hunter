---
name: hh-infra
description: "Окружение проекта поиска работы hh.ru: Playwright MCP (headed), Xvfb :99, x11vnc, Remmina, браузерный профиль. Use when: «браузер не работает», «капча», «подключи VNC», «проверь окружение», настройка/диагностика перед циклом проекта /home/ayaal/app/hh."
---

# Инфраструктура: Playwright MCP + VNC (диагностика и восстановление)

Проект: `/home/ayaal/app/hh`. Полное описание — раздел «Инфраструктура» в `README.md`; этот скилл — диагностика и восстановление.

## Архитектура
```
Playwright MCP (headed chromium)
   └─ DISPLAY=:99  (Xvfb, 1920x1080x24)
        └─ x11vnc  (localhost:5901, только 127.0.0.1/[::1])
             └─ Remmina (профиль «Playwright VNC (:99)», VNC 3.8)
```
Цель — headed-браузер на виртуальном дисплее: при капче решить её вручную в окне Remmina.

| Компонент | Детали |
|---|---|
| Xvfb | `:99`, 1920×1080×24, systemd user-юнит `xvfb.service` |
| x11vnc | `localhost:5901`, юнит `x11vnc.service`, пароль `~/.vnc/passwd` (plaintext: `~/.vnc/vnc-password.txt`) |
| Remmina | профиль `~/.local/share/remmina/playwright-vnc.remmina` (`protocol=VNC`, `server=127.0.0.1:5901`); лог `/tmp/remmina_log_file.log` |
| Playwright MCP | `npx -y @playwright/mcp@latest --user-data-dir /home/ayaal/.pw-mcp-profile`, env `DISPLAY=:99` |
| Конфиг opencode | `~/.config/opencode/opencode.jsonc` → `mcp.playwright` (`enabled: true`) |
| Профиль браузера | `/home/ayaal/.pw-mcp-profile` — персистентный, залогинен в hh.ru и Google (аккаунт — в `data/PROFILE.md`) |

## Диагностика (по порядку)
1. **Юниты:** `systemctl --user is-active xvfb.service x11vnc.service` — оба `active`. Не активны → `systemctl --user restart xvfb x11vnc` (x11vnc требует xvfb: `Requires=xvfb.service`).
2. **Конфиг MCP:** в `~/.config/opencode/opencode.jsonc` есть `mcp.playwright` с `--user-data-dir /home/ayaal/.pw-mcp-profile` и `environment.DISPLAY: ":99"`, `enabled: true`. После изменения конфига — перезапуск opencode.
3. **Браузер работает:** открыть через Playwright MCP страницу резюме R1 из `data/PROFILE.md` (`https://hh.ru/resume/{hash}`) — страница резюме, не логин-форма. Логин-форма → залогиниться вручную через окно Remmina (сессия сохранится в профиле).
4. **Капча:** не решать программно — открыть Remmina (двойной клик по профилю «Playwright VNC (:99)», пароль из keyring) и кликнуть «Я не робот» в окне браузера.

## Ловушки
- **`DISPLAY=:99` обязателен** для процесса MCP (в `environment` конфига) — без него headed-браузер не поднимется.
- **Не удалять `/home/ayaal/.pw-mcp-profile`** — там логин-состояние и доверие (статический residential-IP + персистентный профиль + залогиненный аккаунт = сессии без капчи).
- **x11vnc только localhost** — с другой машины нужен SSH-туннель: `ssh -L 5901:127.0.0.1:5901 <host>`.
- **VNC-пароль в plaintext** (`~/.vnc/vnc-password.txt`) — не коммитить, не показывать в логах.
- **Снапшоты** Playwright MCP сохраняются в `.playwright-mcp/` в корне проекта — читать их, а не скриншоты.
- **`rg` недоступен** — искать по файлам `grep -n` / `sed -n`.
- Время — MSK (UTC+3).

## Результат
- Оба юнита `active`, MCP-конфиг корректен, браузер залогинен в hh.ru (проверено по странице резюме).
- При капче — пользователь видит браузер в Remmina и решает её вручную.
