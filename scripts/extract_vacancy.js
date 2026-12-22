// Извлечение деталей вакансии (hh.ru/vacancy/{id})
//
// Использование: Playwright MCP → на странице вакансии выполнить
//   page.evaluate(<содержимое этого файла>)
// (или вставить в run_code_unsafe). Для батча — scripts/batch_extract.js.
//
// Возвращает: {id, title, salary, loc, cond, remote, req, resp}
//   - salary — самый специфичный элемент с «₽» или «уровень дохода не указано»
//   - loc/cond — текст после заголовков «Где работать» / «Условия»
//   - remote — в «Условиях» есть «удалённо»
//   - req — секция «Требования» (или «Что мы ждём» / «Ожидания»)
//   - resp — секция «Обязанности» (или «Чем предстоит заниматься»)
//
// ВАЖНО: title из h1 ненадёжен (может быть пустым → og:title с суффиксом
// «в Москве, работа в компании X»). Надёжный заголовок — из поиска (merged.json).
() => {
  const id = (location.pathname.match(/vacancy\/(\d+)/) || [])[1] || '';

  // Самый специфичный (короткий) элемент, содержащий зарплату
  let salary = '', best = Infinity;
  for (const e of document.querySelectorAll('div,span,p,h1,h2,h3,strong,b')) {
    const t = (e.textContent || '').trim();
    if (t && t.length < 150 && t.length < best && /₽|уровень дохода не указано/i.test(t)) {
      best = t.length;
      salary = t;
    }
  }

  // Текст, идущий после заголовка с точным текстом (до следующего H1-H6)
  const after = (label) => {
    const h = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,strong'))
      .find((x) => (x.textContent || '').trim() === label);
    if (!h) return '';
    let n = h.nextElementSibling;
    const out = [];
    while (n && !/^H[1-6]$/.test(n.tagName)) {
      out.push((n.textContent || '').trim());
      n = n.nextElementSibling;
    }
    return out.join(' ').replace(/\s+/g, ' ').trim();
  };

  // Текст секции по заголовку («Требования», «Обязанности», ...)
  const section = (label) => {
    const h = Array.from(document.querySelectorAll('strong,h2,h3,h4,h5'))
      .find((x) => (x.textContent || '').trim() === label);
    if (!h) return '';
    let n = h.nextElementSibling;
    const out = [];
    while (n && !/^H[1-6]$/.test(n.tagName)) {
      out.push((n.textContent || '').trim());
      n = n.nextElementSibling;
    }
    return out.join(' ').replace(/\s+/g, ' ').trim();
  };

  const loc = after('Где работать');
  const cond = after('Условия');
  const req = section('Требования') || section('Что мы ждём') || section('Ожидания');
  const resp = section('Обязанности') || section('Чем предстоит заниматься');
  const title = ((document.querySelector('h1') || {}).textContent || '').trim();

  return {
    id,
    title: title.slice(0, 200),
    salary: salary.slice(0, 150),
    loc: loc.slice(0, 150),
    cond: cond.slice(0, 300),
    remote: /удалённо|удаленно/i.test(cond),
    req: req.slice(0, 1500),
    resp: resp.slice(0, 1500),
  };
}
