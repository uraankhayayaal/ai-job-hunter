// Извлечение результатов поиска «вакансии по резюме» (hh.ru/search/vacancy?resume=...&page=N)
//
// Использование: Playwright MCP → на странице поиска выполнить
//   page.evaluate(<содержимое этого файла>)
// (или вставить в run_code_unsafe). Результат сохранить в .scratch/vac/{resume}_p{page}.json.
//
// Возвращает: {page, resume, total, count, items:[{id,title,company,exp,remote,viewers}]}
//   - total — «Найдено N подходящих вакансий» (h1 страницы)
//   - exp — строка «Опыт ...» из карточки (например, «Опыт более 6 лет»)
//   - remote — есть ли в карточке «Можно удалённо»
//   - viewers — «Сейчас смотрят N человек»
() => {
  const q = new URLSearchParams(location.search);
  const resume = q.get('resume') || '';
  const page = q.get('page') || '1';
  const h1 = document.querySelector('h1');
  const m = h1 ? h1.textContent.match(/(\d[\d\s]*)\s*подходящ/) : null;
  const total = m ? m[1].replace(/\s/g, '') : '';

  const items = [];
  for (const art of document.querySelectorAll('article')) {
    const va = art.querySelector('a[href*="/vacancy/"]');
    if (!va) continue;
    const id = (va.href.match(/vacancy\/(\d+)/) || [])[1] || '';
    if (!id) continue;
    const title = (va.textContent || '').trim();
    const ea = art.querySelector('a[href*="/employer/"]');
    const company = ea ? (ea.textContent || '').trim() : '';
    const txt = art.innerText || '';
    const exp = (txt.match(/Опыт[^\n]*/) || [''])[0];
    const remote = /Можно удалённо/.test(txt);
    const viewers = (txt.match(/Сейчас смотрят[^\n]*/) || [''])[0];
    items.push({ id, title, company, exp, remote, viewers });
  }
  return { page, resume, total, count: items.length, items };
}
