// Батч-обход вакансий: открыть каждую и извлечь детали.
//
// Использование: Playwright MCP → run_code_unsafe, code = <содержимое этого файла>
// (заполнить IDS). Результат вернуть inline (в сниппете нет fs/require).
//
// Ограничения run_code_unsafe (ESM VM):
//   - require('fs') → ReferenceError: require is not defined
//   - await import('node:fs') → ERR_VM_DYNAMIC_IMPORT_CALLBACK_MISSING
//   → файлы из сниппета писать нельзя, данные возвращаются inline
//   - параметр filename у run_code_unsafe — загрузка кода, НЕ сохранение результата
//
// Ограничения таймингов (проверено 22.12.2026):
//   - MCP-таймаут ~30 с → батчи по ≤5 ID (страница грузится ~2–3 с)
//   - таймаут НЕ останавливает код: «осиротевший» цикл продолжает навигировать
//     страницу в фоне → перед следующим вызовом подождать ~90 с
//
// Извлечение — ТЕКСТОВОЕ (document.body.innerText по строкам), НЕ по элементам:
//   на текущем SPA hh.ru h1 пустой, заголовки секций не strong/h2–h5,
//   элементные селекторы (старая версия этого скрипта) возвращают пусто.
//
// Заголовки секций варьируются от вакансии к вакансии — список ниже неполный,
// при пустых req/resp проверить страницу вручную (пример: «Задачи»/«Нам важно»).
//
// company: строка после первого «Откликнуться»; если там «Связаться»/пусто —
// поле вернётся '' (брать компанию из данных поиска, merged.json/страницы поиска).
//
// Извлекатель дублирует scripts/extract_vacancy.js (держать в синхроне).
async (page) => {
  const IDS = [/* например: 140981043, 140977446, ... (батчи по ≤5) */];

  const EXTRACT = () => {
    const id = (location.pathname.match(/vacancy\/(\d+)/) || [])[1] || '';
    const T = (document.body.innerText || '').replace(/[\u200b-\u200d\ufeff]/g, '');
    const lines = T.split('\n').map(s => s.trim());
    const findLine = (label, from = 0) => {
      for (let i = from; i < lines.length; i++) {
        if (lines[i].replace(/:$/, '') === label) return i;
      }
      return -1;
    };
    const slice = (a, b) => lines.slice(a, (b !== undefined && b < a) ? undefined : b).join('\n').replace(/\n{2,}/g, '\n').trim();

    // Заголовок и зарплата: строка после «Сейчас смотрят N человек»,
    // зарплата — следующая строка («уровень дохода не указан» — муж. род!)
    let title = '', salary = '';
    for (let i = 0; i < lines.length; i++) {
      if (/Сейчас смотрят \d+ человек/.test(lines[i])) {
        title = lines[i + 1] || '';
        const sal = lines[i + 2] || '';
        if (/₽|уровень дохода не указан/i.test(sal)) salary = sal;
        break;
      }
    }

    const locI = findLine('Где работать');
    const grafI = findLine('График', locI + 1);
    const loc = locI >= 0 ? slice(locI + 1, grafI).slice(0, 150) : '';

    const condI = findLine('Условия');
    const otI = findLine('Откликнуться');
    const cond = condI >= 0 && otI > condI ? slice(condI + 1, otI).slice(0, 250) : '';
    let company = otI >= 0 ? (lines[otI + 1] || '').slice(0, 80) : '';
    if (!company || company === 'Связаться') company = '';

    // Секции ищем после строки компании; каждая режется до ближайшего
    // известного заголовка (иначе «Условия:» с бенефитами попадёт в req)
    const fromCo = Math.max(otI, 0);
    const REQ_LABELS = ['Наши пожелания к кандидатам', 'Наши пожелания к кандидату', 'Требования', 'Что мы ждём', 'Что ждём от вас', 'Ожидания', 'Наши требования', 'Мы рассчитываем, что ты', 'Нам важно', 'Что мы ожидаем'];
    const RESP_LABELS = ['Чем предстоит заниматься', 'Обязанности', 'Задачи'];
    const OFFER_LABELS = ['Что мы предлагаем', 'Что предлагаем'];
    const HEAD_LABELS = [...REQ_LABELS, ...RESP_LABELS, ...OFFER_LABELS, 'Ключевые навыки', 'Условия', 'Где работать', 'График', 'Откликнуться', 'Задайте вопрос работодателю', 'О компании и проекте', 'Основная задача', 'Как организована команда', 'Что считаем результатом работы', 'Как откликнуться'];
    const headPos = HEAD_LABELS.map(l => findLine(l, fromCo)).filter(i => i > 0).sort((a, b) => a - b);
    const nextHead = (i) => headPos.find(x => x > i);

    const reqI = REQ_LABELS.map(l => findLine(l, fromCo)).filter(i => i > 0).sort((a, b) => a - b)[0] ?? -1;
    const respI = RESP_LABELS.map(l => findLine(l, fromCo)).filter(i => i > 0).sort((a, b) => a - b)[0] ?? -1;
    const offerI = OFFER_LABELS.map(l => findLine(l, fromCo)).filter(i => i > 0).sort((a, b) => a - b)[0] ?? -1;
    const skillsI = findLine('Ключевые навыки', fromCo);

    const req = reqI > 0 ? slice(reqI + 1, nextHead(reqI)).slice(0, 1200) : '';
    const resp = respI > 0 ? slice(respI + 1, nextHead(respI)).slice(0, 600) : '';
    const offer = offerI > 0 ? slice(offerI + 1, nextHead(offerI)).slice(0, 400) : '';
    const skills = skillsI > 0 ? slice(skillsI + 1, nextHead(skillsI)).slice(0, 300) : '';

    const remote = /удалённо|удаленно/i.test(cond + ' ' + offer);
    const captcha = /подтвердите, что вы не робот/i.test(T);
    return { id, title: title.slice(0, 150), salary: salary.slice(0, 120), company, loc, cond, remote, req, resp, offer, skills, captcha };
  };

  const out = [];
  for (const id of IDS) {
    try {
      await page.goto('https://hh.ru/vacancy/' + id, { waitUntil: 'domcontentloaded', timeout: 20000 });
      // ждём рендер SPA: сигнал — секция навыков или блок вопросов работодателю
      try {
        await page.waitForFunction(() => /Ключевые навыки|Задайте вопрос работодателю/.test(document.body.innerText || ''), { timeout: 8000 });
      } catch (e) {}
      await page.waitForTimeout(300);
      out.push(await page.evaluate(EXTRACT));
    } catch (e) {
      out.push({ id, error: String(e).slice(0, 120) });
    }
  }
  return out;
}
