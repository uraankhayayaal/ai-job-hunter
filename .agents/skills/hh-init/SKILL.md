---
name: hh-init
description: "Инициализация проекта поиска работы hh.ru: создание персональных файлов из шаблонов (data/PROFILE.md, data/*.csv, data/*.md), заполнение данных, проверка окружения. Use when: «инициализируй проект», «подготовь проект», «запусти приложение впервые», «скопировал/склонировал проект», первый запуск проекта /home/ayaal/app/hh."
---

# Инициализация проекта (первый запуск)

Проект: `/home/ayaal/app/hh`. Рабочие файлы (docs, scripts, skills, `config.json`, шаблоны `*.example.*`) — в репозитории; персональные данные (`data/PROFILE.md`, `data/*.csv`, `data/*.md`) — в `.gitignore` и создаются из шаблонов.

## Когда
Первый запуск после clone/checkout или когда отсутствуют персональные файлы. Не для запуска цикла — цикл запускается по `docs/process.md`.

## Алгоритм
1. **Проверить наличие персональных файлов:** `data/PROFILE.md`, `data/vacancies.csv`, `data/applications.csv`, `data/vacancies_research.csv`, `data/cycles.md`, `data/resumes.md`, `data/golden_vacancies.json`, `data/state.json`.
2. **Создать отсутствующие из шаблонов** (существующие НЕ перезаписывать — там данные):
   - `cp data/PROFILE.example.md data/PROFILE.md`
   - `cp data/vacancies.example.csv data/vacancies.csv`
   - `cp data/applications.example.csv data/applications.csv`
   - `cp data/vacancies_research.example.csv data/vacancies_research.csv`
    - `cp data/cycles.example.md data/cycles.md`
    - `cp data/resumes.example.md data/resumes.md`
    - `cp data/golden_vacancies.example.json data/golden_vacancies.json` (эталонные вакансии для `score_resume.py`)
    - `cp data/state.example.json data/state.json` (реестр обработанных вакансий для инкрементального обхода)
3. **Заполнить `data/PROFILE.md`** (спросить пользователя):
   - текущая ситуация (работодатель, позиция, зарплата, стек);
   - цели и вилка;
   - «Исключённые компании» (таблица: компания, employer ID, причина) — текущий работодатель обязателен;
   - «Резюме (hh.ru)»: хэши R1/R2 (из URL `https://hh.ru/resume/{hash}`), названия, желаемый доход, анонимность;
   - «Факты об опыте» (источник ответов на screening-вопросы).
4. **Заполнить `data/resumes.md`:** базовая линия по каждому резюме (URL, доход, заполненность, видимость, последнее поднятие, показы/просмотры/приглашения, подходящие вакансии) + профиль (статус поиска).
5. **Проверить окружение** (скилл `hh-infra`): юниты Xvfb/x11vnc active, MCP-конфиг, браузер залогинен в hh.ru.
6. **Проверить `config.json`** (цели, кулдауны, окна) — при необходимости подправить под пользователя.
7. **Сгенерировать первичную статистику:** `python3 scripts/stats.py` → `data/stats.md`.
8. **Сообщить пользователю:** что создано/заполнено, состояние окружения; готов к запуску цикла (`docs/process.md`).

## Ловушки
- **Не перезаписывать существующие персональные файлы** — только создавать отсутствующие (проверить наличие до `cp`).
- **Персональные данные не попадают в git:** `data/PROFILE.md`, `data/*.csv`, `data/*.md`, `data/stats.md`, `data/hh-resumes-report.md`, `data/resume-audit.md` — в `.gitignore`. Если проект — git-репозиторий: перед коммитом проверить `git status` — персональных файлов в списке быть не должно.
- **Хэши/названия/доход резюме** — только в `data/PROFILE.md` (секция «Резюме»); в docs/skills дублировать не надо — они ссылаются на профиль.
- **Шаблоны `*.example.*` — часть репозитория:** не заполнять реальными данными, не коммитить изменения в них с персональными данными.
- **Git:** если репозитория ещё нет — спросить у пользователя, нужно ли `git init` (самостоятельно не инициализировать).

## Результат
- Все персональные файлы существуют и заполнены: `data/PROFILE.md`, `data/*.csv`, `data/*.md`.
- Окружение OK (по `hh-infra`), `data/stats.md` сгенерирован.
- Готов к запуску цикла: `docs/process.md`.
