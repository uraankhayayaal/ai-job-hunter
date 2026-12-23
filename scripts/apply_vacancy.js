// Отклик на вакансию hh.ru: открыть вакансию → «Откликнуться» → выбрать резюме →
// заполнить сопроводительное (React-нативный setter) → сабмит → верификация.
//
// Использование: Playwright MCP → run_code_unsafe, code = <содержимое этого файла>
// (заполнить VACANCY_ID, RESUME_TITLE, LETTER). Результат вернуть inline.
//
// ПРЕДВАРИТЕЛЬНО (обязательно, до запуска):
//   python3 scripts/guard_check.py --vacancy-id <id> --company <компания> --json  (exit 1 = блок)
//   (дублируется плагином .opencode/plugins/hh-guardrails.ts на run_code_unsafe:
//    ID вакансии извлекается из кода, guard_check.py выполняется автоматически)
// ПОСЛЕ успешного отклика (ok=true):
//   python3 scripts/record_apply.py --vacancy-id <id> --resume R1|R2 --hypothesis <...> --customization <...> --json
//
// Стоп-правила:
//   - максимум 2 попытки на шаг с модальным окном — не зацикливаться;
//   - captcha=true → немедленная остановка: ручное решение через Remmina (VNC, DISPLAY=:99);
//   - RESUME_TITLE задан, но не найден в модалке → СТОП (ok=false, error='resume not matched'),
//     НЕ отправлять с дефолтным резюме hh.ru;
//   - React-поля: нативный setter + input/change (прямой el.value не срабатывает);
//   - закрыть вкладку после операции.
//
// Возвращает: {id, ok, evidence, captcha, submitted, submitScope, tail, buttons, availableResumes, modalFound}
//   - ok — подтверждение найдено; evidence — текст подтверждения;
//   - tail — хвост текста страницы (≤400) при ok=false (диагностика: screening-вопросы и т.п.);
//   - buttons — подписи кнопок при ok=false;
//   - availableResumes — названия резюме в модалке (диагностика при resume not matched).
// Если после сабмита появились screening-вопросы — они НЕ заполняются скриптом:
// ответить по «Фактам об опыте» в data/PROFILE.md (честно) и зафиксировать в таблицу.
async (page) => {
  const VACANCY_ID = /* например: 140981043 */;
  const RESUME_TITLE = /* например: "Senior AI Engineer (LLM / AI Agents)" (R1) или "Senior Backend разработчик" (R2) */;
  const LETTER = /* сопроводительное письмо (≤1500 символов), кастомизированное под вакансию */;

  // ВАЖНО: каждая функция для page.evaluate самодостаточна — Playwright
  // сериализует её исходник, замыкания на внешние переменные теряются.
  const getButtons = () => page.evaluate(() => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    return [...document.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30);
  });

  await page.goto('https://hh.ru/vacancy/' + VACANCY_ID, { waitUntil: 'domcontentloaded', timeout: 20000 });
  try {
    await page.waitForFunction(() => /Ключевые навыки|Задайте вопрос работодателю/.test(document.body.innerText || ''), { timeout: 8000 });
  } catch (e) {}
  await page.waitForTimeout(300);

  if (await page.evaluate(() => /подтвердите, что вы не робот|капча/i.test(document.body.innerText || ''))) {
    return { id: VACANCY_ID, captcha: true };
  }

  // 1. Кнопка «Откликнуться» (страница, до модалки)
  const clicked = await page.evaluate(() => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const b = [...document.querySelectorAll('button')].find(x => vis(x) && /откликнуться/i.test(norm(x.textContent)));
    if (b) { b.click(); return true; }
    return false;
  });
  if (!clicked) {
    return { id: VACANCY_ID, ok: false, error: 'no apply button', buttons: await getButtons() };
  }

  // 2. Ждём модалку: выбор резюме + поле письма
  await page.waitForTimeout(1500);
  const state = await page.evaluate((RESUME_TITLE) => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const T = document.body.innerText || '';
    const captcha = /подтвердите, что вы не робот|капча/i.test(T);
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };

    // Контейнер(ы) модального окна (портал может смонтироваться выше футера в DOM)
    const modalSet = new Set();
    document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]').forEach(e => modalSet.add(e));
    document.querySelectorAll('div, section').forEach(e => {
      const c = typeof e.className === 'string' ? e.className : '';
      if (/modal|dialog|popup/i.test(c)) modalSet.add(e);
    });
    const modals = [...modalSet].filter(vis);
    const modal = modals[modals.length - 1] || null;
    const scope = modal || document;

    // Выбор резюме: без учёта регистра и лишних пробелов (norm + toLowerCase)
    const wanted = norm(RESUME_TITLE).toLowerCase();
    let resumeSelected = false;
    if (!wanted) resumeSelected = true; // явный выбор не требуется: дефолт hh.ru
    else {
      const cands = [...scope.querySelectorAll('label, [role="radio"], [role="checkbox"], button, [class*="resume"]')]
        .filter(el => vis(el) && norm(el.textContent).toLowerCase().includes(wanted));
      if (cands.length) {
        const el = cands[cands.length - 1]; // внутренняя (последняя в DOM-порядке)
        const inp = el.querySelector('input') || (el.htmlFor ? document.getElementById(el.htmlFor) : null);
        if (inp) { if (!inp.checked) inp.click(); resumeSelected = inp.checked; }
        else { el.click(); resumeSelected = true; }
      }
    }
    const availableResumes = [...scope.querySelectorAll('label, [role="radio"], [role="checkbox"]')]
      .map(el => norm(el.textContent).slice(0, 80)).filter(Boolean).slice(0, 10);

    const tas = [...scope.querySelectorAll('textarea')].filter(vis);
    return {
      captcha,
      resumeSelected,
      hasTextarea: tas.length > 0,
      modalFound: !!modal,
      availableResumes,
      buttons: [...scope.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30),
      modalText: norm(T).slice(-400)
    };
  }, RESUME_TITLE);

  if (state.captcha) return { id: VACANCY_ID, captcha: true };
  // Безопасность: запрошенное резюме не найдено — СТОП, не отправлять с дефолтным
  if (RESUME_TITLE && !state.resumeSelected) {
    return { id: VACANCY_ID, ok: false, error: 'resume not matched', availableResumes: state.availableResumes, modalFound: state.modalFound, buttons: state.buttons, tail: state.modalText };
  }
  if (!state.hasTextarea) {
    return { id: VACANCY_ID, ok: false, error: 'no letter field', resumeSelected: state.resumeSelected, buttons: state.buttons, tail: state.modalText };
  }

  // 3. Письмо (React: нативный setter + события), в пределах модалки
  await page.evaluate((v) => {
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const modalSet = new Set();
    document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]').forEach(e => modalSet.add(e));
    document.querySelectorAll('div, section').forEach(e => {
      const c = typeof e.className === 'string' ? e.className : '';
      if (/modal|dialog|popup/i.test(c)) modalSet.add(e);
    });
    const modals = [...modalSet].filter(vis);
    const modal = modals[modals.length - 1] || null;
    const scope = modal || document;
    const tas = [...scope.querySelectorAll('textarea')].filter(vis);
    const ta = tas[tas.length - 1];
    if (!ta) return;
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set.call(ta, v);
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.dispatchEvent(new Event('change', { bubbles: true }));
  }, LETTER);
  await page.waitForTimeout(500);

  // 4. Сабмит: кнопка «Откликнуться»/«Отправить» — сначала внутри модалки
  //    (внутренняя → внешняя); если модалка не найдена — весь document.
  //    Если модалка найдена, но кнопки в ней нет — НЕ кликать document.
  const sub = await page.evaluate(() => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const isBtn = b => vis(b) && !b.disabled;
    const matches = x => /откликнуться|отправить/i.test(norm(x.textContent));
    const modalSet = new Set();
    document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]').forEach(e => modalSet.add(e));
    document.querySelectorAll('div, section').forEach(e => {
      const c = typeof e.className === 'string' ? e.className : '';
      if (/modal|dialog|popup/i.test(c)) modalSet.add(e);
    });
    const modals = [...modalSet].filter(vis).reverse(); // внутренняя первая
    for (const m of modals) {
      const btns = [...m.querySelectorAll('button')].filter(isBtn);
      const b = btns.reverse().find(matches);
      if (b) { b.click(); return { label: norm(b.textContent), scope: 'modal' }; }
    }
    if (modals.length) return { label: '', scope: 'modal' }; // модалка есть, кнопки нет
    const btns = [...document.querySelectorAll('button')].filter(isBtn);
    const b = btns.reverse().find(matches);
    if (b) { b.click(); return { label: norm(b.textContent), scope: 'document' }; }
    return { label: '', scope: 'none' };
  });
  if (!sub.label) {
    return { id: VACANCY_ID, ok: false, error: 'no submit button', submitScope: sub.scope, buttons: await getButtons() };
  }

  // 5. Верификация: текст подтверждения
  await page.waitForTimeout(2000);
  const r = await page.evaluate(() => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const T = document.body.innerText || '';
    let evidence = '';
    for (const s of ['Резюме доставлено', 'Вы откликнулись', 'Мы передали ваше резюме', 'Отклик отправлен', 'Ваше резюме передано']) {
      if (T.includes(s)) { evidence = s; break; }
    }
    return { evidence, tail: norm(T).slice(-400), buttons: [...document.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30) };
  });
  return { id: VACANCY_ID, ok: !!r.evidence, evidence: r.evidence, submitted: sub.label, submitScope: sub.scope, tail: r.evidence ? '' : r.tail, buttons: r.evidence ? [] : r.buttons };
}
