// Отклик на вакансию hh.ru: открыть вакансию → «Откликнуться» → выбрать резюме →
// заполнить сопроводительное (React-нативный setter) → сабмит → верификация.
//
// Использование: Playwright MCP → run_code_unsafe, code = <содержимое этого файла>
// (заполнить VACANCY_ID, RESUME_TITLE, LETTER). Результат вернуть inline.
//
// ПРЕДВАРИТЕЛЬНО (обязательно, до запуска):
//   python3 scripts/guard_check.py --vacancy-id <id> --company <компания> --json  (exit 1 = блок)
// ПОСЛЕ успешного отклика (ok=true):
//   python3 scripts/record_apply.py --vacancy-id <id> --resume R1|R2 --hypothesis <...> --customization <...> --json
//
// Стоп-правила:
//   - максимум 2 попытки на шаг с модальным окном — не зацикливаться;
//   - captcha=true → немедленная остановка: ручное решение через Remmina (VNC, DISPLAY=:99);
//   - React-поля: нативный setter + input/change (прямой el.value не срабатывает);
//   - закрыть вкладку после операции.
//
// Возвращает: {id, ok, evidence, captcha, submitted, tail, buttons}
//   - ok — подтверждение найдено; evidence — текст подтверждения;
//   - tail — хвост текста страницы (≤400) при ok=false (диагностика: screening-вопросы и т.п.);
//   - buttons — подписи кнопок при ok=false.
// Если после сабмита появились screening-вопросы — они НЕ заполняются скриптом:
// ответить по «Фактам об опыте» в data/PROFILE.md (честно) и зафиксировать в таблицу.
async (page) => {
  const VACANCY_ID = /* например: 140981043 */;
  const RESUME_TITLE = /* например: "Senior AI Engineer (LLM / AI Agents)" (R1) или "Senior Backend разработчик" (R2) */;
  const LETTER = /* сопроводительное письмо (≤1500 символов), кастомизированное под вакансию */;

  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const pageButtons = () => [...document.querySelectorAll('button')]
    .map(b => norm(b.textContent)).filter(Boolean).slice(0, 30);
  const captchaCheck = () => /подтвердите, что вы не робот|капча/i.test(document.body.innerText || '');

  await page.goto('https://hh.ru/vacancy/' + VACANCY_ID, { waitUntil: 'domcontentloaded', timeout: 20000 });
  try {
    await page.waitForFunction(() => /Ключевые навыки|Задайте вопрос работодателю/.test(document.body.innerText || ''), { timeout: 8000 });
  } catch (e) {}
  await page.waitForTimeout(300);

  if (await page.evaluate(captchaCheck)) return { id: VACANCY_ID, captcha: true };

  // 1. Кнопка «Откликнуться»
  const clicked = await page.evaluate(() => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const b = [...document.querySelectorAll('button')].find(x => /откликнуться/i.test(norm(x.textContent)));
    if (b) { b.click(); return true; }
    return false;
  });
  if (!clicked) {
    return { id: VACANCY_ID, ok: false, error: 'no apply button', buttons: await page.evaluate(pageButtons) };
  }

  // 2. Ждём модалку: выбор резюме + поле письма
  await page.waitForTimeout(1500);
  const state = await page.evaluate((RESUME_TITLE) => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const T = document.body.innerText || '';
    const captcha = /подтвердите, что вы не робот|капча/i.test(T);
    let resumeSelected = false;
    // Вариант А: label/input (radio/checkbox) с текстом названия резюме
    for (const l of document.querySelectorAll('label')) {
      if (norm(l.textContent).includes(RESUME_TITLE)) {
        const inp = l.querySelector('input') || (l.htmlFor ? document.getElementById(l.htmlFor) : null);
        if (inp) { if (!inp.checked) inp.click(); resumeSelected = inp.checked; }
        else resumeSelected = true;
        break;
      }
    }
    // Вариант Б: кастомные role=radio/checkbox или кнопки с названием резюме
    if (!resumeSelected) {
      const cands = [...document.querySelectorAll('[role="radio"], [role="checkbox"], button, [class*="resume"]')]
        .filter(el => norm(el.textContent).includes(RESUME_TITLE));
      if (cands.length) { cands[cands.length - 1].click(); resumeSelected = true; }
    }
    const tas = [...document.querySelectorAll('textarea')].filter(t => t.offsetParent !== null);
    return {
      captcha,
      resumeSelected,
      hasTextarea: tas.length > 0,
      buttons: [...document.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30),
      modalText: norm(T).slice(-400)
    };
  }, RESUME_TITLE);

  if (state.captcha) return { id: VACANCY_ID, captcha: true };
  if (!state.hasTextarea) {
    return { id: VACANCY_ID, ok: false, error: 'no letter field', resumeSelected: state.resumeSelected, buttons: state.buttons, tail: state.modalText };
  }

  // 3. Письмо (React: нативный setter + события)
  await page.evaluate((v) => {
    const tas = [...document.querySelectorAll('textarea')].filter(t => t.offsetParent !== null);
    const ta = tas[tas.length - 1];
    if (!ta) return;
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set.call(ta, v);
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.dispatchEvent(new Event('change', { bubbles: true }));
  }, LETTER);
  await page.waitForTimeout(500);

  // 4. Сабмит: кнопка «Откликнуться»/«Отправить» (последняя в DOM — внутри модалки)
  const submitted = await page.evaluate(() => {
    const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
    const btns = [...document.querySelectorAll('button')].filter(b => b.offsetParent !== null && !b.disabled);
    const b = btns.reverse().find(x => /откликнуться|отправить/i.test(norm(x.textContent)));
    if (b) { b.click(); return norm(b.textContent); }
    return '';
  });
  if (!submitted) {
    return { id: VACANCY_ID, ok: false, error: 'no submit button', buttons: await page.evaluate(pageButtons) };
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
  return { id: VACANCY_ID, ok: !!r.evidence, evidence: r.evidence, submitted, tail: r.evidence ? '' : r.tail, buttons: r.evidence ? [] : r.buttons };
}
