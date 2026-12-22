// Извлечение деталей вакансии (hh.ru/vacancy/{id})
//
// Использование: Playwright MCP → на странице вакансии выполнить
//   page.evaluate(<содержимое этого файла>)
// (или вставить в run_code_unsafe). Для батча — scripts/batch_extract.js.
//
// Извлечение — ТЕКСТОВОЕ (document.body.innerText по строкам), НЕ по элементам:
//   на текущем SPA hh.ru h1 пустой, заголовки секций не strong/h2–h5,
//   элементные селекторы (старая версия) возвращают пусто.
//
// Возвращает: {id, title, salary, company, loc, cond, remote, req, resp, offer, skills, captcha}
//   - title/salary — строки после «Сейчас смотрят N человек»
//     (зарплата: «уровень дохода не указан» — муж. род, не «не указано»!)
//   - company — строка после первого «Откликнуться»; если там «Связаться»/пусто
//     → поле '' (брать компанию из данных поиска)
//   - loc/cond — текст после «Где работать» / «Условия»
//   - remote — в «Условиях» или «Что мы предлагаем» есть «удалённо»
//   - req/resp/offer/skills — секции по заголовкам; заголовки варьируются
//     (список неполный: встречались «Задачи», «Нам важно», «Мы рассчитываем, что ты»,
//     «Наши пожелания к кандидату» — ед. ч., «Что мы ожидаем», «Что предлагаем»)
//     → при пустых req/resp проверить страницу вручную
//   - captcha — есть ли текст капчи «подтвердите, что вы не робот»
() => {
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
}
