# Этап 4: Браузерный пул на пользователя + noVNC

> Статус: готово (остаток закрыт в этапе 9, инкремент 13: повторный логин в ЛК + RAM-алерты) · Оценка: 1–2 нед. · Зависимости: этап 3
> Источник: `product_plan.md`, Фаза 2

## Цель

Мульти-тенантный браузер: изолированные контексты Chromium на пользователя с персистентным состоянием,
«подключение hh.ru» в контексте самого пользователя, капчу пользователь решает сам через noVNC из ЛК.

## Задачи

### 1. Browser Pool service
- [x] Пул из N контейнеров Chromium (или один пул-контейнер с N контекстами) — один пул-контейнер, storage_state на юзера (контексты не переживают CDP-дисконнект)
- [x] Изолированный Playwright context на пользователя (свои cookies/storage) + персистентный `storage_state` на диске
- [x] Неактивные контексты отбрасываются (состояние сохранено), создаются по требованию; ~8–16 активных контекстов на Chromium (`evict_idle`, `max_active`)
- [x] Здоровье пула: метрики (активные контексты, RAM, ошибки) — `health()`/`stats()` (RAM-мониторинг/алерты — этап 9)

### 2. VNC на пользователя + noVNC
- [x] Xvfb + x11vnc на пользователя (номер display из пула) — `SidecarManager` (core/browser/sidecar.py): слоты display/vnc/cdp/ws, идемпотентный start/stop
- [x] noVNC в ЛК: websockify + статика noVNC, VNC-пароль на пользователя — websockify + noVNC в browser-контейнере; `POST /hh/sidecar` → `novnc_url` + `vnc_password` (показ в UI — этап 5)
- [x] Доступ только владельцу (auth), ссылка из ЛК — эндпоинты `/hh/sidecar*` под `get_current_user`; пароль/ссылка возвращаются только владельцу

### 3. Флоу «подключить hh.ru»
- [x] Пользователь логинится в своём контексте (через noVNC или по ссылке из ЛК) — sidecar + `POST /hh/sidecar/sync` (экспорт storage_state из sidecar в пул)
- [x] Проверка сессии (профиль hh.ru), сохранение hash резюме — эвристика `_hh_session` (cookies домена hh.ru) в ответе sync; hash резюме — `POST /hh/connection`
- [x] Повторный логин при истечении сессии (уведомление в ЛК) — закрыто в этапе 9 (инкремент 13): `check_session`/`ReloginRequiredError`, `GET /hh/session`, баннер в ЛК, `notify_relogin`

### 4. CDP-действия в контексте пользователя
- [x] `cdp_actions` (apply, boost, chats) → работа с контекстом пользователя (`HHSource._run_pooled` → `pool.with_context`)
- [x] Капча (exit 2) → job `needs_captcha` → ЛК показывает noVNC → после решения — retry — бэкенд: `CaptchaError` → статус `needs_captcha`, `POST /jobs/{id}/retry`; sidecar с инъекцией state пула (та же сессия); показ noVNC в UI — этап 5
- [x] CDP-действия на источник через JobSource (сначала hh.ru) — `build_source_kwargs` передаёт `pool`/`user_id`

### 5. Тесты
- [x] 2 пользователя параллельно: свои сессии hh.ru (нет перекрёстного утечения cookies) — `test_isolation_two_users`, live-смоук
- [x] Отклик работает в контексте пользователя — `test_hh_pooled_mode_uses_pool`
- [x] Капча: job → needs_captcha → noVNC → retry — `test_runner_captcha`, `test_retry_from_needs_captcha` + `test_sidecar_gateway.py` (инъекция state, sync); live-E2E — ручной смоук

## Критерии приёмки
- [x] 2 пользователя параллельно: свои сессии hh.ru, отклик работает, капча решается из ЛК (капча — tasks 2–3; показ noVNC в UI — этап 5)
- [x] Состояние контекста переживает перезапуск пула (storage_state) — `test_state_survives_pool_restart`
- [x] RAM в пределах бюджета (мониторинг пула) — закрыто в этапе 9 (инкремент 13): блок `memory` в `/monitoring/status` + `maybe_alert_ram` (порог `ALERT_RAM_PERCENT`)

## Риски и заметки
- RAM: пул контекстов, а не браузеров на юзера; мониторинг + алерты (этап 9).
- Истечение сессий: TTL, уведомления.
- ToS: per-user задержки, низкая частота; в SaaS — общий IP (риск, см. `product_plan.md` §4).
