// Извлечение страницы «Отклики и приглашения» (hh.ru/applicant/negotiations)
//
// Использование: Playwright MCP → на странице negotiations выполнить
//   page.evaluate(<содержимое этого файла>)
// (или вставить в run_code_unsafe). Результат сохранить в .scratch/vac/negotiations_p{page}.json.
//
// ВАЖНО:
//   - ?page=N в URL НЕ синхронизирован с контентом (останется ?page=1 даже на 2-й странице).
//     Текущая страница определяется по кнопке пагинации с aria-current="true".
//     Для следующей страницы оркестратор кликает кнопку пагинации и повторяет evaluate.
//   - Чтобы получить список чатов (chats), сначала открыть кнопку «Чаты» в шапке
//     (виджет chatik рендерит список после открытия). Список виртуализирован —
//     видны верхние ~11 чатов; при необходимости прокрутить.
//   - В бейджах статуса встречается U+00A0 (nbsp, «Не просмотрен») — нормализуется.
//
// Возвращает: {url, page, total, tabs, count, pages, items, chats}
//   - page — текущая страница (aria-current в nav-кнопках)
//   - total — счётчик вкладки «Все»
//   - tabs — {имя: счётчик} (Все, Приглашение, Собеседование, Ожидание, Отказ, Удалённые, Архив)
//   - items — карточки фидов текущей страницы: {id, title, company, status, date}
//     status ∈ Не просмотрен / Просмотрен / Приглашение / Собеседование / Отказ / Выход на работу
//   - chats — чаты виджета (если открыт): {chat_id, title, company, time, last_message}
() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const STATUSES = ['Не просмотрен', 'Просмотрен', 'Приглашение', 'Собеседование', 'Отказ', 'Выход на работу'];

  // Вкладки со счётчиками (название и цифра — соседние элементы, могут склеиваться)
  const tabs = {};
  for (const t of document.querySelectorAll('[role="tab"]')) {
    const txt = norm(t.textContent);
    if (!txt) continue;
    const m = txt.match(/^(.*?)(\d+)$/);
    if (m) tabs[m[1].trim()] = m[2];
    else tabs[txt] = '';
  }

  // Текущая страница — по aria-current (URL ненадёжен)
  let page = '';
  const navBtns = [...document.querySelectorAll('nav button')];
  for (const b of navBtns) {
    const t = norm(b.textContent);
    if (/^\d+$/.test(t) && b.getAttribute('aria-current') === 'true') page = t;
  }
  const pages = navBtns.map(b => norm(b.textContent)).filter(t => /^\d+$/.test(t));

  // Фид откликов: первый ul/ol со ссылками negotiation_list
  // (дискриминатор от виджета «Вам подойдут эти вакансии»)
  const lists = [...document.querySelectorAll('ul, ol')];
  const feed = lists.find(l => l.querySelector('a[href*="/vacancy/"][href*="negotiation_list"]'));
  const items = [];
  if (feed) {
    for (const li of feed.querySelectorAll(':scope > li')) {
      const va = li.querySelector('a[href*="/vacancy/"]');
      const id = va ? (va.href.match(/vacancy\/(\d+)/) || [])[1] : '';
      if (!id) continue;
      const title = norm(va.textContent);
      const ea = li.querySelector('a[href*="/employer/"]');
      const company = ea ? norm(ea.textContent) : '';
      const tm = li.querySelector('time');
      const date = tm ? norm(tm.textContent) : '';
      const btn = li.querySelector(':scope > button');
      const head = norm(btn ? btn.textContent : li.textContent);
      let status = '';
      for (const s of STATUSES) if (head.startsWith(s)) { status = s; break; }
      items.push({ id, title, company, status, date });
    }
  }

  // Чаты виджета chatik (если открыт)
  const chats = [];
  for (const a of document.querySelectorAll('a[data-qa^="chatik-open-chat-"]')) {
    const q = sel => { const el = a.querySelector('[data-qa="' + sel + '"]'); return el ? norm(el.textContent) : ''; };
    chats.push({
      chat_id: (a.getAttribute('data-qa').match(/chatik-open-chat-(\d+)/) || [])[1] || '',
      title: q('chat-cell-title'),
      company: q('chat-cell-subtitle'),
      time: q('chat-cell-creation-time'),
      last_message: q('chat-cell-last-message').slice(0, 200)
    });
  }

  return {
    url: location.href,
    page,
    total: tabs['Все'] || '',
    tabs,
    count: items.length,
    pages,
    items,
    chats
  };
}
