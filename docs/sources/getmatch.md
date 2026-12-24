# GetMatch (getmatch.ru)

Разведка источника для адаптера `JobSource` (этап 2, задача 5). Дата разведки: 2026-12-24.

## Обзор

- IT-специализированная доска вакансий. Юрлицо: ООО «Джи бот» (ИНН 7726466595).
- Пул: **~631 активных вакансий** (меньше, чем у hh.ru).
- Часть вакансий импортирована с hh.ru (`source: "hh_import"`); остальные — `manual` / `backoffice`.
- Аналитика: Yandex Metrika (counter 64867504). Есть Telegram-бот (t.me/g_jobbot) и мобильное приложение.

## Доступ (API/HTML)

### Публичный API (без auth, без антибота)

`GET /api/offers` → 200. Работает через обычный HTTP (webfetch/curl), без cookies и CAPTCHA.

Параметры запроса:

| Параметр | Назначение | Пример |
|---|---|---|
| `sa` | фильтр по зарплате | `any`, число |
| `p` | номер страницы | `1` |
| `offset` | смещение | `0` |
| `limit` | размер страницы | `20` |
| `pa` | регион/формат | `all` |
| `sp` | специализация (slug) | `golang`, `python`, `dev_ops` |
| `pl` | платформа | `java_scala`, `js_frontend`, `python`, `c_sharp`, `golang`, `ios`, `android`, `c_cpp`, `js_backend` |
| `l` | локация | — |

Структура ответа:

```json
{
  "meta": {"total": 631, "offset": 0, "limit": 20},
  "offers": [ ... ],
  "filters": {"sp": [{"value": "golang", "name": "Golang"}, ...]},
  "current_filters": null,
  "profile_filters": null
}
```

- `filters.sp` в теле ответа — **самодостаточный список доступных значений фильтра `sp`** (адаптер может читать его из ответа, а не хардкодить).
- Ключевые поля offer:
  - `id` (int), `position`, `url` (`/vacancies/{id}-{slug}`), `offer_description` (HTML), `description_html`
  - `skills_objects`: `[{name, slug, is_custom}]`
  - Зарплата: `salary_description`, `salary_display_from/to`, `salary_currency`, `salary_taxes` (`gross`/`net`), `salary_hidden`, `salary_is_total`, `salary_by_our_version`
  - `incognito_publication` (bool) — `true` = компания скрыта (`company.name = "Компания скрыта"`); адаптер обязан это обрабатывать
  - `english_level`: `{name, vacancy_description}` или `null`
  - Локация: `location_requirements` (`[{location_id, format, exclude, ancestors, metros, city, country}]`), `location_items` (`[{label, format, exclude}]`)
  - `company`: `{id, name, logotype, url}`
  - `published_at`, `is_active`, `source` (`manual`/`backoffice`/`hh_import`), `cover_letter_required`, `viewed`

Дополнительные публичные эндпоинты:

- `GET /api/offers/{id}/similar` → 200 (похожие вакансии)
- `GET /api/specializations/specializations_categories/` → 200 (категории для wizard)

Приватный API: `GET /api/vacancies` → 401 (нужен auth token) — только для авторизованных пользователей.

### HTML

- Список: `/vacancies` — SPA (Next.js RSC с параметром `_rsc`), рендерится на клиенте; прямой скрейпинг сложен — **предпочитать API**.
- Детали: `/vacancies/{id}-{slug}` — Next.js SSR (HTML): breadcrumbs (Все вакансии → Golang → Remote → Middle), h1 (position), ссылка на компанию (`/companies/{id}-{slug}`), h3 (зарплата), локация (📍 город, формат), формат работы, специализация, уровень, опыт, skills/tech stack, полное HTML-описание, инфо о компании, похожие вакансии, кнопка «Откликнуться».

## Флоу отклика

5-step wizard (state — client-side, Next.js RSC; фактическая submission — на шаге 5):

1. **«Выберите интересующие вас форматы работы»**: Москва (гибрид или офис) / Санкт-Петербург (гибрид или офис) / Другие города (гибрид или офис) / Другие страны (релокейт) / Полная удалёнка.
2. **«Выберите ваши специальности»**: multi-select, группы (Backend, Frontend, Mobile, QA, Product/Project/Architecture, Design & UX, Analytics, Infrastructure & DevOps, InfoSec, Support, Data & ML, HR, Top Management, 1C, Sales, Marketing, Technical Engineering, UX & Tech Writers).
3. **«Выберите желаемую зарплату»**: radio (любая / от 150 000 / от 200 000 / от 250 000 / от 350 000).
4. **«Введите почту для getmatch. Если аккаунта ещё нет, мы его создадим.»** — email input + принятие ToS + privacy policy.
5. **«Проверьте почту и введите код из письма:»** — email verification code; resend cooldown ~54 сек.

## Антибот

- Публичный API (search/details) — **без антибота** (webfetch работает).
- На отправке email (шаг 4) — **Yandex CAPTCHA** (iframe `captcha-api.yandex.ru`) + кнопка «Отправляем код…».
- Email OTP (шаг 5) — требует доступа к почте кандидата.

## ToS

- `/docs/terms-of-service/`: §2.1 — публичный просмотр без регистрации; **§3.2 — запрет копирования/коммерческого использования без разрешения** (IP rights).
- Privacy: `/docs/privacy-policy/`.

## Риски

- **IP rights (§3.2)**: скрейпинг/коммерческое использование данных вакансий может требовать разрешения.
- `apply` сложный: browser + email OTP + Yandex CAPTCHA + 5-step wizard.
- `sync_statuses`: нет публичного способа для job-seeker (нужен authenticated API).
- `incognito_publication` — часть вакансий скрывает название компании.
- Небольшой пул (~631).

## Оценка трудозатрат адаптера (JobSource ABC)

| Возможность | Оценка | Комментарий |
|---|---|---|
| `search` | **лёгкий** | публичный HTTP API `/api/offers`, самодостаточные фильтры |
| `fetch_details` | **лёгкий** | публичный API / HTML-страница деталей |
| `apply` | **сложный** | browser + email OTP + Yandex CAPTCHA + 5-step wizard |
| `sync_statuses` | **unknown/hard** | нужен authenticated API |
| `boost` / `chats` / `resume` | **не поддерживается** | аналогов нет |
