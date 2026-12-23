// Батч-чтение чатов hh.ru (negotiations): открыть каждый чат и извлечь компактный JSON.
//
// Использование: Playwright MCP → run_code_unsafe, code = <содержимое этого файла>
// (заполнить CHATS). Результат вернуть inline (в сниппете нет fs/require).
//
// Ограничения таймингов: MCP-таймаут ~30 с → батчи по ≤5 чатов (страница грузится ~2–3 с).
//
// DOM (проверено 23.12.2026):
//   - URL чата: https://hh.ru/chat/{chat_id}?hhtmFrom=chat
//   - Сообщения: #chatik_messages_content; пузыри [class*="magritte-chat-bubble"]
//     (каждое сообщение дублируется в DOM — обёртка + пузырь; дедупликация по тексту)
//   - Свои сообщения — класс magritte-outgoing
//   - Кнопки quick-reply: [class*="buttons-wrapper"] button
//     (CSS-module hash — селектор .buttons-wrapper НЕ работает)
//   - Поле ввода: textarea[data-qa="text-input"] (React: нативный setter + input/change; отправка — Enter)
//   - Капча: innerText содержит «подтвердите, что вы не робот»
//
// Возвращает: [{id, title, captcha, messages: [{from: 'me'|'them', t, time}], qr: [labels]}]
//   - messages — последние 8 (t ≤200 символов); qr — подписи quick-reply (≤10)
// Стоп-правила: при captcha=true — остановиться, запросить ручное решение (Remmina/VNC);
// закрыть вкладки после операции.
async (page) => {
  const CHATS = [/* например: 5886073088, 5886069443, ... (батчи по ≤5) */];

  const EXTRACT = () => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const T = document.body.innerText || '';
    const captcha = /подтвердите, что вы не робот|капча/i.test(T);
    const title = norm(document.title).slice(0, 120);

    const seen = new Set();
    const msgs = [];
    const box = document.querySelector('#chatik_messages_content');
    const scope = box || document;
    for (const b of scope.querySelectorAll('[class*="magritte-chat-bubble"]')) {
      const from = String(b.className).includes('magritte-outgoing') ? 'me' : 'them';
      const t = norm(b.innerText).slice(0, 200);
      if (!t || seen.has(from + '|' + t)) continue;
      seen.add(from + '|' + t);
      let time = '';
      const wrap = b.closest('[class*="message"]') || b.parentElement;
      if (wrap) {
        const m = norm(wrap.innerText).match(/\b\d{1,2}:\d{2}\b/);
        if (m) time = m[0];
      }
      msgs.push({ from, t, time });
    }
    const qr = [...scope.querySelectorAll('[class*="buttons-wrapper"] button')]
      .map(b => norm(b.textContent)).filter(Boolean).slice(0, 10);
    return { title, captcha, messages: msgs.slice(-8), qr };
  };

  const out = [];
  for (const id of CHATS) {
    try {
      await page.goto('https://hh.ru/chat/' + id + '?hhtmFrom=chat', { waitUntil: 'domcontentloaded', timeout: 20000 });
      try {
        await page.waitForFunction(() => !!document.querySelector('#chatik_messages_content') || /подтвердите, что вы не робот/.test(document.body.innerText || ''), { timeout: 8000 });
      } catch (e) {}
      await page.waitForTimeout(500);
      const r = await page.evaluate(EXTRACT);
      out.push({ id, ...r });
    } catch (e) {
      out.push({ id, error: String(e).slice(0, 120) });
    }
  }
  return out;
}
