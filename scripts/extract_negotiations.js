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
//     видны верхние ~10 чатов; скрипт сам прокручивает скроллер от scrollTop=0
//     до конца и дедуплицирует по chat_id.
//   - В бейджах статуса встречается U+00A0 (nbsp, «Не просмотрен») — нормализуется.
//   - DOM (редизайн 24.12): карточка фидов — div[data-qa="negotiations-item"] внутри li;
//     поля — [data-qa="negotiations-item-vacancy|company|date"], статус —
//     [data-qa^="negotiations-tag"] (текст с причиной, напр. «Отказ: не подошли»);
//     ID вакансии — только из опциональной referral-ссылки a[href*="/vacancy/"]
//     (у части карточек ссылки нет — id остаётся пустым, строку НЕ пропускать).
//
// Возвращает: {url, page, total, tabs, count, pages, items, chats}
//   - page — текущая страница (aria-current в nav-кнопках)
//   - total — счётчик вкладки «Все»
//   - tabs — {имя: счётчик} (Все, Приглашение, Собеседование, Ожидание, Отказ, Удалённые, Архив)
//   - items — карточки фидов текущей страницы: {id, title, company, status, date}
//     status ∈ Не просмотрен / Просмотрен / Приглашение / Собеседование / Отказ / Выход на работу
//   - chats — чаты виджета (если открыт): {chat_id, title, company, time, last_message}
async () => {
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

  // Фид откликов: первый ul/ol, чьи li содержат div[data-qa="negotiations-item"]
  // (дискриминатор от виджета «Вам подойдут эти вакансии»)
  const items = [];
  for (const list of document.querySelectorAll('ul, ol')) {
    const lis = [...list.querySelectorAll(':scope > li')];
    if (!lis.some(li => li.querySelector(':scope > [data-qa="negotiations-item"]'))) continue;
    for (const li of lis) {
      const card = li.querySelector(':scope > [data-qa="negotiations-item"]');
      if (!card) continue;
      const va = card.querySelector('a[href*="/vacancy/"]');
      const id = va ? ((va.href.match(/vacancy\/(\d+)/) || [])[1] || '') : '';
      const tagEl = card.querySelector('[data-qa^="negotiations-tag"]');
      const tagText = norm(tagEl ? tagEl.textContent : '');
      let status = '';
      for (const s of STATUSES) if (tagText.startsWith(s)) { status = s; break; }
      items.push({
        id,
        title: norm((card.querySelector('[data-qa="negotiations-item-vacancy"]') || {}).textContent),
        company: norm((card.querySelector('[data-qa="negotiations-item-company"]') || {}).textContent),
        status,
        date: norm((card.querySelector('[data-qa="negotiations-item-date"]') || {}).textContent)
      });
    }
    break; // первый подходящий список — фид
  }

  // Чаты виджета chatik (если открыт): виртуализированный список —
  // прокрутка от scrollTop=0 до конца, дедуп по chat_id
  const chats = [];
  const seen = new Set();
  const scroller = document.querySelector('div[class*="magritte-scroll-container"][class*="chats"]');
  if (scroller) {
    scroller.scrollTop = 0;
    await new Promise(r => setTimeout(r, 300));
    for (let i = 0; i < 50; i++) {
      for (const a of scroller.querySelectorAll('a[data-qa^="chatik-open-chat-"]')) {
        const m = (a.getAttribute('data-qa') || '').match(/chatik-open-chat-(\d+)/);
        if (!m || seen.has(m[1])) continue;
        seen.add(m[1]);
        const cell = a.closest('[class*="chat-cell"]') || a;
        const q = sel => norm((cell.querySelector('[data-qa="' + sel + '"]') || {}).textContent);
        chats.push({
          chat_id: m[1],
          title: q('chat-cell-title'),
          company: q('chat-cell-subtitle'),
          time: q('chat-cell-creation-time'),
          last_message: q('chat-cell-last-message').slice(0, 200)
        });
      }
      if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 5) break;
      scroller.scrollTop += scroller.clientHeight;
      await new Promise(r => setTimeout(r, 250));
    }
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
