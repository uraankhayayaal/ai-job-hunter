# Habr Career (career.habr.com)

Разведка источника для адаптера `JobSource` (этап 2, задача 5). Дата разведки: 2026-12-24.

## Обзор

- Доска вакансий на отдельном сабдомене `career.habr.com`; `habr.com/ru/companies/{slug}/vacancies/` редиректит туда.
- Пул: **~978 активных вакансий** (меньше, чем у hh.ru), ~842 509 резюме, в среднем ~27 откликов на вакансию.
- Зарплата: часть вакансий — «Зарплата не указана» + рыночный диапазон («Похожие специалисты получают X – Y ₽»); часть — явный диапазон («от 180 000 ₽», «от 4500 до 6000 $»).

## Доступ (API/HTML)

### Публичного API для job-seeker НЕТ

- `https://career.habr.com/info/api` — только **employer/CRM** side. Требует OAuth2 + регистрацию приложения (`https://career.habr.com/profile/applications`). Base URL: `https://career.habr.com/api`.
- OAuth-эндпоинты: `/integrations/oauth/authorize`, `/integrations/oauth/token`. Пример: `/api/v1/integrations/vacancies?access_token=...`.
- Все методы API — employer-side: get user/company/vacancies, create/update/publish/hide/delete vacancy, get applications, reveal candidate contacts, salary stats, company reviews, справочники skills/cities/specializations.
- **Для job-seeker (search/apply через API) публичного API нет** — только HTML-скрейпинг.

### HTML (скрейпинг)

Варианты поиска:

1. Агрегированный: `career.habr.com/vacancies?type=all` (редирект с `/vacancies`); поиск по строке, панель «Фильтры», сортировка.
2. По навыку: `career.habr.com/vacancies/skills/{slug}` (напр. `golang`).
3. По профессии: `career.habr.com/vacancies/{profession}` (напр. `java_developer`, `programmist_python`, `devops`).
4. По компании: `career.habr.com/companies/{slug}/vacancies` (редирект с `habr.com/ru/companies/{slug}/vacancies/`).

Страница агрегированного поиска:

- Заголовок «Работа и вакансии», кнопка «Подписаться на вакансии», кнопка «Фильтры», строка «Поиск».
- Сортировка (combobox): «По соответствию» / «По дате размещения» / «По убыванию зарплаты» / «По возрастанию зарплаты».
- «Найдено 978 вакансий».
- Карточка вакансии: название (ссылка `/vacancies/{id}`), дата, логотип + название компании (ссылка `/companies/{slug}`) + рейтинг, зарплата, уровень (Senior/Middle/Lead), «Можно удалённо», локация, теги навыков (ссылки `/vacancies/skills/{slug}` или `/vacancies/{profession}`), кнопка «Откликнуться» (→ `/users/auth/tmid`, логин), кнопка «Добавить в избранное».

Страница деталей: `career.habr.com/vacancies/{id}` (пример: `1000161457` — Go/LLM, Яндекс):

- Название, дата, зарплата («Зарплата не указана» + «Похожие специалисты получают X – Y ₽» либо явный диапазон), теги требований (специальность, уровень, навыки), условия/локация, инфо о компании, полное HTML-описание, процесс собеседования, похожие вакансии.

## Флоу отклика

Гостевой отклик **без регистрации**, со страницы деталей:

- Кнопка «Откликнуться» → форма `#guest-response`.
- Загрузка PDF-резюме (≤ 10 МБ).
- Контактные данные: телефон **или** username (минимум одно).
- **Google reCAPTCHA Enterprise** (iframe `google.com/recaptcha/api2/anchor`, «I'm not a robot»).
- Принятие ToS: `/info/legal/agreement`.
- Кнопка «Откликнуться без регистрации».

Замечание: кнопка «Откликнуться» на странице **поиска** ведёт на `/users/auth/tmid` (логин через TMID SSO); гостевая форма доступна только на странице **деталей**.

## Антибот

- **Google reCAPTCHA Enterprise** на форме отклика.
- На странице замечено: «This site is exceeding reCAPTCHA Enterprise free quota».

## ToS

- `/info/legal/agreement` — пользовательское соглашение.
- `/info/legal/tos` — условия использования.

## Риски

- `apply` сложный: browser + загрузка PDF + контакты + Google reCAPTCHA Enterprise.
- `sync_statuses`: нет публичного способа для job-seeker (нужен логин + HTML-скрейпинг личного кабинета).
- Небольшой пул (~978).
- Часть вакансий — «Зарплата не указана» (только рыночный диапазон).
- Только HTML-скрейпинг (нет API) — хрупко к изменениям разметки.

## Оценка трудозатрат адаптера (JobSource ABC)

| Возможность | Оценка | Комментарий |
|---|---|---|
| `search` | **средний** | HTML-скрейпинг `/vacancies` (фильтры по навыку/профессии/компании); нет API; нужна пагинация |
| `fetch_details` | **средний** | HTML-скрейпинг `/vacancies/{id}`; парсинг описания, требований, зарплаты |
| `apply` | **сложный** | гостевая форма: PDF + контакты + Google reCAPTCHA Enterprise; нужна браузерная автоматизация + решение reCAPTCHA |
| `sync_statuses` | **hard/unknown** | нет публичного API для job-seeker; логин + HTML-скрейпинг |
| `boost` / `chats` / `resume` | **не поддерживается** | аналогов нет |
