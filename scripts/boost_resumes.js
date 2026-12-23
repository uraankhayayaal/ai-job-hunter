// Ручное поднятие резюме hh.ru (R1/R2): открыть страницу резюме → найти кнопку
// «Поднять» → клик → подтвердить диалог (если не платный) → верификация.
//
// Использование: Playwright MCP → run_code_unsafe, code = <содержимое этого файла>
// (заполнить HASHES). Результат вернуть inline.
//
// Кулдаун: 7 ч от последней правки/поднятия (config.json: resume.manual_boost_cooldown_hours).
// Скрипт НЕ обходит кулдаун: если кнопка отсутствует/заблокирована — вернуть диагностику
// (подписи кнопок + текст про следующее поднятие), НЕ кликать.
//
// БЕЗОПАСНОСТЬ: платные диалоги продвижения (текст с ₽/заказать/купить/оплат/тариф)
// НЕ подтверждаются — вернуть {paid_dialog: true} и сообщить пользователю.
//
// Возвращает: [{hash, ok, evidence, confirmed, paid_dialog, cooldown, buttons, error}]
//   - evidence — текст подтверждения после клика;
//   - cooldown — строка про последнее/следующее поднятие (если найдена);
//   - buttons — подписи кнопок (диагностика при ok=false).
// Стоп-правила: captcha → остановка + Remmina; закрыть вкладки после операции.
async (page) => {
  const HASHES = [/* например: '862b379cff112731e60039ed1f6448414f3474' (R1), '97f043c5ff0df6cb0a0039ed1f37467a694e70' (R2) */];

  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();

  const out = [];
  for (const hash of HASHES) {
    try {
      await page.goto('https://hh.ru/resume/' + hash, { waitUntil: 'domcontentloaded', timeout: 20000 });
      await page.waitForTimeout(1000);
      const r = await page.evaluate(() => {
        const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
        const T = document.body.innerText || '';
        const captcha = /подтвердите, что вы не робот|капча/i.test(T);
        const cdLine = (T.split('\n').find(l => /поднят|продвижен/i.test(l)) || '').slice(0, 160);
        const btns = [...document.querySelectorAll('button')]
          .map(b => ({ t: norm(b.textContent), d: b.disabled, v: b.offsetParent !== null }))
          .filter(b => b.t).slice(0, 30);
        return { captcha, cooldown: cdLine, btns };
      });
      if (r.captcha) { out.push({ hash, captcha: true }); continue; }

      const target = r.btns.find(b => /поднять|продвинуть/i.test(b.t) && !b.d && b.v);
      if (!target) {
        out.push({ hash, ok: false, reason: 'no boost button', cooldown: r.cooldown, buttons: r.btns.map(b => b.t) });
        continue;
      }
      const clicked = await page.evaluate((txt) => {
        const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
        const b = [...document.querySelectorAll('button')].find(x => norm(x.textContent) === txt && !x.disabled);
        if (b) { b.click(); return true; }
        return false;
      }, target.t);
      if (!clicked) { out.push({ hash, ok: false, reason: 'click failed' }); continue; }
      await page.waitForTimeout(1500);

      // Подтверждение диалога — только если это НЕ платное продвижение
      const conf = await page.evaluate(() => {
        const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
        const T = document.body.innerText || '';
        const modal = T.slice(-800);
        if (/₽|заказать|купить|оплат|тариф/i.test(modal)) return { paid: true, text: norm(modal).slice(0, 300) };
        const btns = [...document.querySelectorAll('button')].filter(b => b.offsetParent !== null && !b.disabled);
        const b = btns.reverse().find(x => /поднять|подтвердить/i.test(norm(x.textContent)));
        if (b) { b.click(); return { clicked: norm(b.textContent) }; }
        return {};
      });
      if (conf.paid) { out.push({ hash, ok: false, paid_dialog: true, paid_text: conf.text }); continue; }
      await page.waitForTimeout(1500);

      const ev = await page.evaluate(() => {
        const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
        const T = document.body.innerText || '';
        for (const s of ['Резюме поднято', 'поднято в поиске', 'Резюме будет поднято', 'Продвижение запущено']) {
          if (T.includes(s)) return s;
        }
        const l = T.split('\n').find(l => /следующее поднятие|следующее ручное/i.test(l));
        return l ? norm(l).slice(0, 160) : '';
      });
      out.push({ hash, ok: !!ev, evidence: ev, confirmed: conf.clicked || '' });
    } catch (e) {
      out.push({ hash, error: String(e).slice(0, 120) });
    }
  }
  return out;
}
