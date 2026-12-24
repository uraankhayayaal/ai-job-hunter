#!/usr/bin/env python3
"""Мутации hh.ru через CDP (порт 9222): apply / boost / chats / status.

Браузер — общий сервис: chromium с --remote-debugging-port=9222
(systemd user unit hh-browser.service; профиль ~/.pw-mcp-profile, DISPLAY=:99).
Playwright MCP подключается к тому же браузеру (--cdp-endpoint http://localhost:9222)
— не запускать свой браузер и НЕ закрывать общий (закрываются только свои вкладки).

Запуск:
  python3 scripts/cdp_actions.py status
  python3 scripts/cdp_actions.py ensure
  python3 scripts/cdp_actions.py apply --id 123 --resume R1 [--letter TEXT]
      [--hypothesis H] [--customization C]
  python3 scripts/cdp_actions.py apply-batch --batch spec.json [--concurrency 3]
  python3 scripts/cdp_actions.py boost [--resumes R1,R2]
  python3 scripts/cdp_actions.py chats --ids 111,222
Коды выхода: 0 = ок; 1 = ошибка/блок; 2 = капча.

Безопасность:
  - apply: guard_check.py ДО (exit 1 = блок), record_apply.py ПОСЛЕ ok=true;
  - boost: платные диалоги (₽/заказать/купить/оплат/тариф) НЕ подтверждаются;
  - captcha -> немедленный стоп (exit 2), ручное решение через Remmina (VNC :99);
  - apply: event-based waits (wait_for_function/wait_for_url) + короткие буферы;
    boost/chats: паузы 3-7 c между страницами (анти-бот);
  - screening-вопросы: заполняются только income-типа (доход/зарплата),
    остальные — репортируются (ручной ввод).
"""
import argparse
import asyncio
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CDP_URL = os.environ.get("HH_CDP_URL", "http://localhost:9222")
RESUME_TITLES = {
    "R1": "Senior AI Engineer (LLM / AI Agents)",
    "R2": "Senior Backend разработчик",
}
RESUME_HASHES = {
    "R1": "862b379cff112731e60039ed1f6448414f3474",
    "R2": "97f043c5ff0df6cb0a0039ed1f37467a694e70",
}
DELAY_RANGE = (3.0, 7.0)
INCOME_ANSWER = "550 000 ₽+"
# Предпочтительные ответы в post-submit диалогах (формат работы / локация).
POSTSUBMIT_PREFERRED = ["Удалённо", "Удаленно", "Гибрид", "Москва"]

# ---------------------------------------------------------------------------
# JS-сниппеты (самодостаточные функции; сериализуются Playwright как есть)
# ---------------------------------------------------------------------------

JS_GET_BUTTONS = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  return [...document.querySelectorAll('button, a[role="button"], [role="button"]')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30);
}"""

JS_CLICK_APPLY = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const b = [...document.querySelectorAll('button, a[role="button"], [role="button"]')]
    .find(x => vis(x) && !x.disabled && /откликнуться/i.test(norm(x.textContent)));
  if (b) { b.click(); return true; }
  return false;
}"""

JS_MODAL_STATE = r"""(RESUME_TITLE) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const T = document.body.innerText || '';
  const captcha = /подтвердите, что вы не робот|капча/i.test(T);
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
  const wanted = norm(RESUME_TITLE).toLowerCase();
  let resumeSelected = false;
  if (!wanted) resumeSelected = true;
  else {
    const cands = [...scope.querySelectorAll('label, [role="radio"], [role="checkbox"], button, [class*="resume"]')]
      .filter(el => vis(el) && norm(el.textContent).toLowerCase().includes(wanted));
    if (cands.length) {
      const el = cands[cands.length - 1];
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
}"""

JS_APPLY_DIALOG_STATE = r"""(TITLE) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const T = document.body.innerText || '';
  const captcha = /подтвердите, что вы не робот|капча/i.test(T);
  const wanted = norm(TITLE).toLowerCase();
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  const dlg = dialogs.length ? dialogs[dialogs.length - 1] : null;
  const scope = dlg || document;
  const btns = [...scope.querySelectorAll('button, a[role="button"], [role="button"]')].filter(vis);
  const resumeBtn = btns.find(b => /₽/.test(norm(b.textContent)));
  const resumeText = resumeBtn ? norm(resumeBtn.textContent).slice(0, 100) : '';
  const resumeMatches = wanted ? resumeText.toLowerCase().includes(wanted) : true;
  const tas = [...scope.querySelectorAll('textarea')].filter(vis);
  const addLetter = btns.find(b => !b.disabled && /сопроводительное/i.test(norm(b.textContent)));
  const submit = [...btns].reverse().find(b => /откликнуться/i.test(norm(b.textContent)));
  return {
    captcha,
    dialogFound: !!dlg,
    resumeText,
    resumeMatches,
    hasTextarea: tas.length > 0,
    addLetter: addLetter ? norm(addLetter.textContent) : '',
    submitDisabled: submit ? submit.disabled : true,
    buttons: btns.map(b => norm(b.textContent)).filter(Boolean).slice(0, 30),
    tail: norm(T).slice(-400)
  };
}"""

JS_CLICK_RESUME_CARD = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  const scope = dialogs.length ? dialogs[dialogs.length - 1] : document;
  const b = [...scope.querySelectorAll('button, a[role="button"], [role="button"]')]
    .find(x => vis(x) && !x.disabled && /₽/.test(norm(x.textContent)));
  if (b) { b.click(); return true; }
  return false;
}"""

JS_CLICK_ADD_LETTER = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  const scope = dialogs.length ? dialogs[dialogs.length - 1] : document;
  const b = [...scope.querySelectorAll('button, a[role="button"], [role="button"]')]
    .find(x => vis(x) && !x.disabled && /сопроводительное/i.test(norm(x.textContent)));
  if (b) { b.click(); return true; }
  return false;
}"""

JS_SUBMIT_ENABLED = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  const scope = dialogs.length ? dialogs[dialogs.length - 1] : document;
  const btns = [...scope.querySelectorAll('button, a[role="button"], [role="button"]')]
    .filter(b => vis(b) && /откликнуться/i.test(norm(b.textContent)));
  return btns.some(b => !b.disabled);
}"""

JS_FILL_LETTER = r"""(v) => {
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
  if (!ta) return false;
  Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set.call(ta, v);
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  ta.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
}"""

JS_SUBMIT = r"""() => {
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
  const modals = [...modalSet].filter(vis).reverse();
  for (const m of modals) {
    const btns = [...m.querySelectorAll('button')].filter(isBtn);
    const b = btns.reverse().find(matches);
    if (b) { b.click(); return { label: norm(b.textContent), scope: 'modal' }; }
  }
  if (modals.length) return { label: '', scope: 'modal' };
  const btns = [...document.querySelectorAll('button')].filter(isBtn);
  const b = btns.reverse().find(matches);
  if (b) { b.click(); return { label: norm(b.textContent), scope: 'document' }; }
  return { label: '', scope: 'none' };
}"""

JS_VERIFY = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const T = document.body.innerText || '';
  let evidence = '';
  for (const s of ['Резюме доставлено', 'Вы откликнулись', 'Мы передали ваше резюме', 'Отклик отправлен', 'Ваше резюме передано']) {
    if (T.includes(s)) { evidence = s; break; }
  }
  return { evidence, tail: norm(T).slice(-400), buttons: [...document.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30) };
}"""

JS_WAIT_APPLY_BTN = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  return [...document.querySelectorAll('button, a[role="button"], [role="button"]')]
    .some(b => vis(b) && !b.disabled && /откликнуться/i.test(norm(b.textContent)));
}"""

JS_RESPONSE_STATE = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const T = document.body.innerText || '';
  const captcha = /подтвердите, что вы не робот|капча/i.test(T);
  const fields = [];
  document.querySelectorAll('textarea, input[type="text"]').filter(vis).forEach(el => {
    let ctx = '';
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      const t = norm(p.innerText || '');
      if (t.length > 20) { ctx = t.slice(0, 300); break; }
    }
    fields.push({ tag: el.tagName, ph: el.placeholder || '', val: el.value || '', ctx });
  });
  const btns = [...document.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30);
  return { captcha, url: location.href, fields, btns, tail: norm(T).slice(-400) };
}"""

JS_FILL_INCOME = r"""(VAL) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const setVal = el => {
    const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, VAL);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const filled = [];
  document.querySelectorAll('textarea, input[type="text"]').filter(vis).forEach(el => {
    let ctx = '';
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      const t = norm(p.innerText || '');
      if (t.length > 20) { ctx = t.slice(0, 300); break; }
    }
    if (/доход|зарплат/i.test(ctx) && !el.value) { setVal(el); filled.push(ctx.slice(0, 120)); }
  });
  return filled;
}"""

JS_PAGE_RESUME_TEXT = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const btns = [...document.querySelectorAll('button, a[role="button"], [role="button"]')].filter(vis);
  const card = btns.find(b => /₽/.test(norm(b.textContent)));
  return card ? norm(card.textContent).slice(0, 120) : '';
}"""

JS_PICK_RESUME_OPTION = r"""(TITLE) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const wanted = norm(TITLE).toLowerCase();
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  const dlg = dialogs[dialogs.length - 1];
  if (!dlg) return { ok: false, reason: 'no dialog', options: [] };
  const opts = [...dlg.querySelectorAll('[role="option"], label, li')].filter(vis);
  const texts = opts.map(o => norm(o.textContent).slice(0, 100));
  if (!wanted) {
    if (opts.length) { opts[opts.length - 1].click(); return { ok: true, picked: texts[texts.length - 1] }; }
    return { ok: false, reason: 'no options', options: texts };
  }
  const o = opts.find(x => norm(x.textContent).toLowerCase().includes(wanted));
  if (o) { o.click(); return { ok: true, picked: norm(o.textContent).slice(0, 100) }; }
  return { ok: false, reason: 'not found', options: texts };
}"""

JS_OPEN_LETTER = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const btns = [...document.querySelectorAll('button, a[role="button"], [role="button"]')].filter(b => vis(b) && !b.disabled);
  const b = btns.find(x => /сопроводительное письмо/i.test(norm(x.textContent)));
  if (b) { b.click(); return true; }
  return false;
}"""

JS_FILL_LETTER_FIELD = r"""(v) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  let ta = null;
  const blocks = [...document.querySelectorAll('section, div')].filter(e => vis(e) && /сопроводительное письмо/i.test(norm(e.innerText || '')));
  for (const blk of blocks) {
    const t = [...blk.querySelectorAll('textarea')].filter(vis);
    if (t.length) ta = t[t.length - 1];
  }
  if (!ta) {
    const tas = [...document.querySelectorAll('textarea')].filter(vis);
    ta = tas[tas.length - 1] || null;
  }
  if (!ta) return false;
  Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set.call(ta, v);
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  ta.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
}"""

JS_SUBMIT_RESPONSE = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const btns = [...document.querySelectorAll('button')].filter(b => vis(b) && !b.disabled);
  const b = btns.reverse().find(x => /откликнуться/i.test(norm(x.textContent)));
  if (b) { b.click(); return { label: norm(b.textContent) }; }
  return { label: '' };
}"""

JS_POSTSUBMIT_DIALOG = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  if (!dialogs.length) return { dialogFound: false };
  const d = dialogs[dialogs.length - 1];
  const opts = [...d.querySelectorAll('[role="option"], label, li, button')]
    .filter(o => vis(o) && norm(o.textContent))
    .map(o => norm(o.textContent).slice(0, 80)).slice(0, 12);
  return { dialogFound: true, title: norm(d.innerText || '').slice(0, 120), options: opts };
}"""

JS_PICK_POSTSUBMIT_OPTION = r"""(prefs) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')].filter(vis);
  if (!dialogs.length) return { ok: false, reason: 'no dialog' };
  const d = dialogs[dialogs.length - 1];
  const opts = [...d.querySelectorAll('[role="option"], label, li, button')].filter(o => vis(o) && !o.disabled);
  for (const p of prefs) {
    const o = opts.find(x => norm(x.textContent).includes(p));
    if (o) { o.click(); return { ok: true, picked: norm(o.textContent).slice(0, 80) }; }
  }
  return { ok: false, reason: 'no preferred option',
           options: opts.map(o => norm(o.textContent).slice(0, 80)).slice(0, 12) };
}"""

JS_BOOST_SCAN = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const T = document.body.innerText || '';
  const captcha = /подтвердите, что вы не робот|капча/i.test(T);
  const cdLine = (T.split('\n').find(l => /поднят|продвижен/i.test(l)) || '').slice(0, 160);
  const vis = e => { const rc = e.getBoundingClientRect(); return rc.width > 0 && rc.height > 0; };
  const btns = [...document.querySelectorAll('button')]
    .map(b => ({ t: norm(b.textContent), d: b.disabled, v: vis(b) }))
    .filter(b => b.t).slice(0, 30);
  return { captcha, cooldown: cdLine, btns };
}"""

JS_BOOST_CLICK = r"""(txt) => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const b = [...document.querySelectorAll('button')].find(x => norm(x.textContent) === txt && !x.disabled);
  if (b) { b.click(); return true; }
  return false;
}"""

JS_BOOST_CONFIRM = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const T = document.body.innerText || '';
  const vis = e => { const rc = e.getBoundingClientRect(); return rc.width > 0 && rc.height > 0; };
  const modalSet = new Set();
  document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]').forEach(e => modalSet.add(e));
  document.querySelectorAll('div, section').forEach(e => {
    const c = typeof e.className === 'string' ? e.className : '';
    if (/modal|dialog|popup/i.test(c)) modalSet.add(e);
  });
  const modals = [...modalSet].filter(vis).reverse();
  const modalText = modals.length ? norm(modals[0].innerText || '').slice(-800) : '';
  const tail = norm(T).slice(-800);
  const checkText = modalText ? modalText + ' ' + tail : tail;
  if (/₽|заказать|купить|оплат|тариф/i.test(checkText)) {
    return { paid: true, text: norm(checkText).slice(0, 300) };
  }
  const isBtn = b => vis(b) && !b.disabled;
  const matches = x => /поднять|подтвердить/i.test(norm(x.textContent));
  for (const m of modals) {
    const btns = [...m.querySelectorAll('button')].filter(isBtn);
    const b = btns.reverse().find(matches);
    if (b) { b.click(); return { clicked: norm(b.textContent), scope: 'modal' }; }
  }
  if (modals.length) return { clicked: '', scope: 'modal' };
  const btns = [...document.querySelectorAll('button')].filter(isBtn);
  const b = btns.reverse().find(matches);
  if (b) { b.click(); return { clicked: norm(b.textContent), scope: 'document' }; }
  return { clicked: '', scope: 'none' };
}"""

JS_BOOST_EVIDENCE = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const T = document.body.innerText || '';
  for (const s of ['Резюме поднято', 'поднято в поиске', 'Резюме будет поднято', 'Продвижение запущено']) {
    if (T.includes(s)) return s;
  }
  const l = T.split('\n').find(l => /следующее поднятие|следующее ручное/i.test(l));
  return l ? norm(l).slice(0, 160) : '';
}"""

JS_CHAT_EXTRACT = r"""() => {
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
}"""

WAIT_VACANCY_READY = r"() => /Ключевые навыки|Задайте вопрос работодателю/.test(document.body.innerText || '')"
WAIT_CHAT_READY = r"() => !!document.querySelector('#chatik_messages_content') || /подтвердите, что вы не робот/.test(document.body.innerText || '')"
JS_CAPTCHA = r"() => /подтвердите, что вы не робот|капча/i.test(document.body.innerText || '')"


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def cdp_status():
    """Статус CDP-браузера (GET /json/version) или None."""
    try:
        with urllib.request.urlopen(CDP_URL + "/json/version", timeout=5) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def poll_cdp(timeout=8.0, interval=0.5):
    """Ожидание CDP-порта до timeout. Возвращает статус или None."""
    deadline = time.monotonic() + timeout
    while True:
        st = cdp_status()
        if st:
            return st
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval)


def ensure_browser():
    """Гарантирует запуск CDP-браузера. Возвращает (result, code)."""
    st = cdp_status()
    if st:
        return {"status": "ok", "restarted": False, "cdp": CDP_URL,
                "browser": st}, 0
    # Попытка 1: systemd user-юниты (старая схема)
    try:
        subprocess.run(["systemctl", "--user", "restart",
                        "xvfb", "hh-browser", "x11vnc"],
                       check=False, capture_output=True, timeout=30)
    except Exception:
        pass
    st = poll_cdp(8.0)
    if st:
        return {"status": "ok", "restarted": True, "method": "systemctl",
                "cdp": CDP_URL, "browser": st}, 0
    # Попытка 2: docker compose (текущая схема)
    try:
        subprocess.run(["docker", "compose", "restart", "hh-browser"],
                       check=False, capture_output=True, timeout=60, cwd=ROOT)
    except Exception:
        pass
    st = poll_cdp(8.0)
    if st:
        return {"status": "ok", "restarted": True, "method": "docker",
                "cdp": CDP_URL, "browser": st}, 0
    return {"status": "error", "restarted": False, "cdp": CDP_URL,
            "error": "CDP-порт не появился после systemctl и docker compose restart"}, 1


def run_script(script, *extra):
    """Запуск python3 scripts/<script> ... -> (exit_code, parsed_stdout)."""
    cmd = [sys.executable, os.path.join(ROOT, "scripts", script)] + list(extra)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except Exception as e:
        return 1, {"error": "%s: %s" % (type(e).__name__, e)}
    try:
        return p.returncode, json.loads(p.stdout)
    except Exception:
        return p.returncode, (p.stdout or p.stderr)[:300]


async def connect():
    """Подключение к общему CDP-браузеру. Возвращает (pw, browser, context).
    Если вкладок нет — открывает «якорную» about:blank: Chromium завершается
    при закрытии последней вкладки, якорь не даёт скриптам убить браузер."""
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    browser = await pw.chromium.connect_over_cdp(CDP_URL, timeout=10000)
    if not browser.contexts:
        await pw.stop()
        raise RuntimeError("нет контекстов в CDP-браузере (%s)" % CDP_URL)
    ctx = browser.contexts[0]
    if not ctx.pages:
        keeper = await ctx.new_page()
        await keeper.goto("about:blank")
    return pw, browser, ctx


def delay_ms():
    return int(random.uniform(*DELAY_RANGE) * 1000)


# ---------------------------------------------------------------------------
# Действия
# ---------------------------------------------------------------------------

async def _apply_on_page(page, vid, resume, letter):
    """Отклик на одной странице (без guard/record). Возвращает (result, code)."""
    title = RESUME_TITLES[resume]
    result = {"id": vid, "resume": resume}
    await page.goto("https://hh.ru/vacancy/%s" % vid,
                    wait_until="domcontentloaded", timeout=20000)
    try:
        await page.wait_for_function(WAIT_VACANCY_READY, timeout=8000)
    except Exception:
        pass
    await page.wait_for_timeout(300)
    if await page.evaluate(JS_CAPTCHA):
        result.update(captcha=True, ok=False)
        return result, 2

    try:
        await page.wait_for_function(JS_WAIT_APPLY_BTN, timeout=10000)
    except Exception:
        pass
    clicked = await page.evaluate(JS_CLICK_APPLY)
    if not clicked:
        result.update(ok=False, error="no apply button",
                      buttons=await page.evaluate(JS_GET_BUTTONS))
        return result, 1

    # Новый flow hh.ru: клик «Откликнуться» либо ведёт на страницу
    # /applicant/vacancy_response (вакансии со screening-вопросами),
    # либо открывает диалог «Отклик на вакансию» на странице вакансии.
    try:
        await page.wait_for_function(
            "() => { const v = e => { const r = e.getBoundingClientRect();"
            " return r.width > 0 && r.height > 0; };"
            " const dlg = [...document.querySelectorAll"
            "('[role=\"dialog\"],[role=\"alertdialog\"],[aria-modal=\"true\"]')].some(v);"
            " return dlg || /\\/applicant\\/vacancy_response/.test(location.href); }",
            timeout=10000)
    except Exception:
        pass
    await page.wait_for_timeout(400)
    flow = "page" if "/applicant/vacancy_response" in page.url else "modal"

    if flow == "page":
        await page.wait_for_timeout(400)
        st = await page.evaluate(JS_RESPONSE_STATE)
        if st.get("captcha"):
            result.update(captcha=True, ok=False)
            return result, 2
        filled_q = await page.evaluate(JS_FILL_INCOME, INCOME_ANSWER)
        other_q = [f for f in st.get("fields", [])
                   if not re.search(r"доход|зарплат", f.get("ctx") or "", re.I)
                   and not re.search(r"сопроводительное", f.get("ctx") or "", re.I)]
        if other_q:
            result.update(ok=False, error="screening questions need manual answer",
                          questions=[(f.get("ctx") or "")[:120] for f in other_q],
                          incomeFilled=filled_q)
            return result, 1
        cur_resume = await page.evaluate(JS_PAGE_RESUME_TEXT)
        need_pick = (not cur_resume) or (title and title.lower() not in cur_resume.lower())
        if need_pick:
            if not await page.evaluate(JS_CLICK_RESUME_CARD):
                result.update(ok=False, error="no resume card",
                              buttons=st.get("btns"))
                return result, 1
            await page.wait_for_timeout(600)
            pick = await page.evaluate(JS_PICK_RESUME_OPTION, title)
            if not pick.get("ok"):
                result.update(ok=False, error="resume not matched",
                              reason=pick.get("reason"),
                              availableResumes=pick.get("options"))
                return result, 1
            result["resumePicked"] = pick.get("picked")
            await page.wait_for_timeout(400)
        else:
            result["resumePicked"] = cur_resume
        if letter:
            if await page.evaluate(JS_OPEN_LETTER):
                await page.wait_for_timeout(400)
                if not await page.evaluate(JS_FILL_LETTER_FIELD, letter):
                    result.update(ok=False, error="no letter field")
                    return result, 1
        sub = await page.evaluate(JS_SUBMIT_RESPONSE)
        if not sub.get("label"):
            result.update(ok=False, error="no submit button",
                          buttons=await page.evaluate(JS_GET_BUTTONS))
            return result, 1
        # Post-submit dialogs (format / location) — best-effort.
        post_dialogs = []
        for _ in range(10):
            if "/applicant/vacancy_response" not in page.url:
                break  # redirect done
            dlg = await page.evaluate(JS_POSTSUBMIT_DIALOG)
            if dlg.get("dialogFound"):
                post_dialogs.append(dlg.get("title", ""))
                picked = await page.evaluate(JS_PICK_POSTSUBMIT_OPTION, POSTSUBMIT_PREFERRED)
                if not picked.get("ok"):
                    break  # unhandled dialog
                await page.wait_for_timeout(500)
            else:
                await page.wait_for_timeout(400)  # wait for dialog to appear
        try:
            await page.wait_for_url("**/vacancy/%s*" % vid, timeout=15000)
        except Exception:
            pass
        await page.wait_for_timeout(800)
        r = await page.evaluate(JS_VERIFY)
        ok = bool(r.get("evidence"))
        result.update(ok=ok, evidence=r.get("evidence", ""),
                      submitted=sub.get("label"), submitScope="page",
                      incomeFilled=filled_q, postDialogs=post_dialogs,
                      tail="" if ok else r.get("tail", ""),
                      buttons=[] if ok else r.get("buttons", []))
        if not ok:
            return result, 1
    else:
        # Dialog-flow: диалог «Отклик на вакансию» на странице вакансии
        # (карточка-кнопка резюме + сопроводительное письмо + «Откликнуться»).
        try:
            await page.wait_for_function(
                "() => { const v = e => { const r = e.getBoundingClientRect();"
                " return r.width > 0 && r.height > 0; };"
                " return [...document.querySelectorAll"
                "('[role=\"dialog\"],[role=\"alertdialog\"],[aria-modal=\"true\"]')].some(v); }",
                timeout=6000)
        except Exception:
            pass
        await page.wait_for_timeout(400)
        st = await page.evaluate(JS_APPLY_DIALOG_STATE, title)
        if st.get("captcha"):
            result.update(captcha=True, ok=False)
            return result, 2
        if not st.get("dialogFound"):
            # Fallback: старый modal (radio-кнопки + textarea).
            state = await page.evaluate(JS_MODAL_STATE, title)
            if state.get("captcha"):
                result.update(captcha=True, ok=False)
                return result, 2
            if title and not state.get("resumeSelected"):
                result.update(ok=False, error="resume not matched",
                              availableResumes=state.get("availableResumes"),
                              modalFound=state.get("modalFound"),
                              buttons=state.get("buttons"),
                              tail=state.get("modalText"))
                return result, 1
            if not state.get("hasTextarea"):
                result.update(ok=False, error="no letter field",
                              resumeSelected=state.get("resumeSelected"),
                              buttons=state.get("buttons"),
                              tail=state.get("modalText"))
                return result, 1
            if letter:
                await page.evaluate(JS_FILL_LETTER, letter)
                await page.wait_for_timeout(300)
            sub = await page.evaluate(JS_SUBMIT)
            if not sub.get("label"):
                result.update(ok=False, error="no submit button",
                              submitScope=sub.get("scope"),
                              buttons=await page.evaluate(JS_GET_BUTTONS))
                return result, 1
            await page.wait_for_timeout(1000)
            r = await page.evaluate(JS_VERIFY)
            ok = bool(r.get("evidence"))
            result.update(ok=ok, evidence=r.get("evidence", ""),
                          submitted=sub.get("label"), submitScope=sub.get("scope"),
                          tail="" if ok else r.get("tail", ""),
                          buttons=[] if ok else r.get("buttons", []))
            if not ok:
                return result, 1
            return result, 0
        # Резюме: в диалоге карточка-кнопка (название + зарплата). Если не та —
        # открыть выбор и подобрать нужное.
        if title and not st.get("resumeMatches"):
            if not await page.evaluate(JS_CLICK_RESUME_CARD):
                result.update(ok=False, error="resume not matched",
                              resumeText=st.get("resumeText"),
                              buttons=st.get("buttons"), tail=st.get("tail"))
                return result, 1
            await page.wait_for_timeout(600)
            pick = await page.evaluate(JS_PICK_RESUME_OPTION, title)
            if not pick.get("ok"):
                result.update(ok=False, error="resume not matched",
                              reason=pick.get("reason"),
                              availableResumes=pick.get("options"))
                return result, 1
            result["resumePicked"] = pick.get("picked")
            await page.wait_for_timeout(400)
        # Сопроводительное: поле может быть скрыто за «Добавить сопроводительное».
        if st.get("hasTextarea"):
            if letter:
                if not await page.evaluate(JS_FILL_LETTER, letter):
                    result.update(ok=False, error="no letter field",
                                  buttons=await page.evaluate(JS_GET_BUTTONS))
                    return result, 1
                await page.wait_for_timeout(300)
        elif letter:
            if await page.evaluate(JS_CLICK_ADD_LETTER):
                await page.wait_for_timeout(400)
                if not await page.evaluate(JS_FILL_LETTER, letter):
                    result.update(ok=False, error="no letter field",
                                  buttons=await page.evaluate(JS_GET_BUTTONS))
                    return result, 1
                await page.wait_for_timeout(300)
        # Submit: ждём, пока «Откликнуться» станет enabled (обязательное письмо).
        try:
            await page.wait_for_function(JS_SUBMIT_ENABLED, timeout=8000)
        except Exception:
            result.update(ok=False, error="submit not enabled",
                          buttons=await page.evaluate(JS_GET_BUTTONS))
            return result, 1
        sub = await page.evaluate(JS_SUBMIT)
        if not sub.get("label"):
            result.update(ok=False, error="no submit button",
                          submitScope=sub.get("scope"),
                          buttons=await page.evaluate(JS_GET_BUTTONS))
            return result, 1
        await page.wait_for_timeout(1000)
        r = await page.evaluate(JS_VERIFY)
        ok = bool(r.get("evidence"))
        result.update(ok=ok, evidence=r.get("evidence", ""),
                      submitted=sub.get("label"), submitScope=sub.get("scope"),
                      tail="" if ok else r.get("tail", ""),
                      buttons=[] if ok else r.get("buttons", []))
        if not ok:
            return result, 1
    return result, 0


def _record_apply(vid, resume, hypothesis, customization):
    """Запись отклика в CSV (record_apply.py). Возвращает (rc, record)."""
    rec_cmd = ["record_apply.py", "--vacancy-id", vid,
               "--resume", resume, "--json"]
    if hypothesis:
        rec_cmd += ["--hypothesis", hypothesis]
    if customization:
        rec_cmd += ["--customization", customization]
    return run_script(*rec_cmd)


async def do_apply(args):
    vid = args.id
    resume = args.resume
    result = {"id": vid, "resume": resume}

    rc, guard = run_script("guard_check.py", "--vacancy-id", vid, "--json")
    result["guard"] = guard
    if rc != 0 or (isinstance(guard, dict) and guard.get("status") != "ok"):
        result.update(ok=False, error="guard blocked")
        return result, 1

    pw, browser, ctx = await connect()
    page = await ctx.new_page()
    try:
        res, code = await _apply_on_page(page, vid, resume, args.letter)
        if res.get("ok"):
            rrc, rec = _record_apply(vid, resume, args.hypothesis, args.customization)
            res["record"] = rec
            if rrc != 0:
                res["record_error"] = True
        return res, code
    finally:
        await page.close()
        await pw.stop()


async def do_apply_batch(args):
    """Параллельные отклики: несколько вкладок, один процесс, запись в CSV по очереди.
    spec: JSON-массив {id, resume, letter, hypothesis, customization}."""
    with open(args.batch, encoding="utf-8") as f:
        spec = json.load(f)
    if not isinstance(spec, list) or not spec:
        return {"status": "error", "errors": ["пустой или неверный batch"]}, 1

    items, out = [], []
    for it in spec:
        rc, guard = run_script("guard_check.py", "--vacancy-id", it["id"], "--json")
        if rc == 0 and isinstance(guard, dict) and guard.get("status") == "ok":
            items.append(it)
        else:
            out.append({"id": it["id"], "resume": it.get("resume"),
                        "ok": False, "error": "guard blocked", "guard": guard})

    pw, browser, ctx = await connect()
    sem = asyncio.Semaphore(max(1, args.concurrency))

    async def worker(it):
        async with sem:
            page = await ctx.new_page()
            try:
                res, _code = await _apply_on_page(page, it["id"], it["resume"],
                                                  it.get("letter", ""))
                return it, res
            except Exception as e:
                return it, {"id": it["id"], "resume": it.get("resume"),
                            "ok": False,
                            "error": "%s: %s" % (type(e).__name__, e)[:120]}
            finally:
                await page.close()

    pairs = await asyncio.gather(*[worker(it) for it in items])

    results = list(out)
    for it, res in pairs:
        if res.get("ok"):
            rrc, rec = _record_apply(it["id"], it["resume"],
                                     it.get("hypothesis", ""),
                                     it.get("customization", ""))
            res["record"] = rec
            if rrc != 0:
                res["record_error"] = True
        results.append(res)

    await pw.stop()
    ok_count = sum(1 for r in results if r.get("ok"))
    return {"status": "ok", "ok": ok_count, "total": len(results),
            "results": results}, 0


async def do_boost(args):
    hashes = []
    if args.resumes:
        for r in args.resumes.split(","):
            r = r.strip().upper()
            if r in RESUME_HASHES:
                hashes.append(RESUME_HASHES[r])
    else:
        hashes = [RESUME_HASHES["R1"], RESUME_HASHES["R2"]]
    if not hashes:
        return {"status": "error", "errors": ["неизвестные резюме в --resumes"]}, 1

    pw, browser, ctx = await connect()
    page = await ctx.new_page()
    out = []
    try:
        for i, h in enumerate(hashes):
            if i > 0:
                await page.wait_for_timeout(delay_ms())
            try:
                await page.goto("https://hh.ru/resume/%s" % h,
                                wait_until="domcontentloaded", timeout=20000)
                await page.wait_for_timeout(1000)
                r = await page.evaluate(JS_BOOST_SCAN)
                if r.get("captcha"):
                    out.append({"hash": h, "captcha": True})
                    break
                target = next((b for b in r.get("btns", [])
                               if re.search(r"поднять|продвинуть", b.get("t", ""), re.I)
                               and not b.get("d") and b.get("v")), None)
                if not target:
                    out.append({"hash": h, "ok": False, "reason": "no boost button",
                                "cooldown": r.get("cooldown"),
                                "buttons": [b.get("t") for b in r.get("btns", [])]})
                    continue
                clicked = await page.evaluate(JS_BOOST_CLICK, target["t"])
                if not clicked:
                    out.append({"hash": h, "ok": False, "reason": "click failed"})
                    continue
                await page.wait_for_timeout(1500)
                conf = await page.evaluate(JS_BOOST_CONFIRM)
                if conf.get("paid"):
                    out.append({"hash": h, "ok": False, "paid_dialog": True,
                                "paid_text": conf.get("text")})
                    continue
                await page.wait_for_timeout(1500)
                ev = await page.evaluate(JS_BOOST_EVIDENCE)
                out.append({"hash": h, "ok": bool(ev), "evidence": ev,
                            "confirmed": conf.get("clicked", ""),
                            "confirmScope": conf.get("scope", "")})
            except Exception as e:
                out.append({"hash": h, "error": "%s: %s" % (type(e).__name__, e)[:120]})
        return {"status": "ok", "results": out}, 0
    finally:
        await page.close()
        await pw.stop()


async def do_chats(args):
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    if not ids:
        return {"status": "error", "errors": ["нужен --ids 111,222"]}, 1
    pw, browser, ctx = await connect()
    page = await ctx.new_page()
    out = []
    try:
        for i, cid in enumerate(ids):
            if i > 0:
                await page.wait_for_timeout(delay_ms())
            try:
                await page.goto("https://hh.ru/chat/%s?hhtmFrom=chat" % cid,
                                wait_until="domcontentloaded", timeout=20000)
                try:
                    await page.wait_for_function(WAIT_CHAT_READY, timeout=8000)
                except Exception:
                    pass
                await page.wait_for_timeout(500)
                r = await page.evaluate(JS_CHAT_EXTRACT)
                out.append({"id": cid, **r})
            except Exception as e:
                out.append({"id": cid, "error": "%s: %s" % (type(e).__name__, e)[:120]})
        return {"status": "ok", "results": out}, 0
    finally:
        await page.close()
        await pw.stop()


def main():
    ap = argparse.ArgumentParser(description="Мутации hh.ru через CDP (порт 9222)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="Статус CDP-браузера")
    sub.add_parser("ensure", help="Гарантирует запуск CDP-браузера (авто-рестарт)")
    ap_apply = sub.add_parser("apply", help="Отклик на вакансию")
    ap_apply.add_argument("--id", required=True, help="ID вакансии")
    ap_apply.add_argument("--resume", choices=["R1", "R2"], required=True)
    ap_apply.add_argument("--letter", default="",
                          help="Сопроводительное письмо (<=1500 символов)")
    ap_apply.add_argument("--hypothesis", default="")
    ap_apply.add_argument("--customization", default="")
    ap_apply_batch = sub.add_parser(
        "apply-batch", help="Параллельные отклики (JSON-батч, несколько вкладок)")
    ap_apply_batch.add_argument("--batch", required=True,
                                help="Путь к JSON-массиву {id,resume,letter,hypothesis,customization}")
    ap_apply_batch.add_argument("--concurrency", type=int, default=3,
                                help="Макс. параллельных вкладок (по умолчанию 3)")
    ap_boost = sub.add_parser("boost", help="Поднятие резюме")
    ap_boost.add_argument("--resumes", default="", help="R1,R2 (по умолчанию оба)")
    ap_chats = sub.add_parser("chats", help="Чтение чатов (батчи <=5)")
    ap_chats.add_argument("--ids", required=True, help="ID чатов через запятую")
    args = ap.parse_args()

    if args.cmd == "status":
        st = cdp_status()
        print(json.dumps({"cdp": CDP_URL, "browser": st}, ensure_ascii=False))
        sys.exit(0 if st else 1)
    if args.cmd == "ensure":
        res, code = ensure_browser()
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(code)
    if args.cmd == "apply":
        res, code = asyncio.run(do_apply(args))
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(code)
    if args.cmd == "apply-batch":
        res, code = asyncio.run(do_apply_batch(args))
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(code)
    if args.cmd == "boost":
        res, code = asyncio.run(do_boost(args))
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(code)
    if args.cmd == "chats":
        res, code = asyncio.run(do_chats(args))
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(code)


if __name__ == "__main__":
    main()
