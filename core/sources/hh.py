"""Адаптер hh.ru (JobSource): поиск, детали, отклики, статусы, boost, чаты.

Детали — SSR HTML (hh.ru/vacancy/{id}) + текстовый разбор (hh_text);
поиск — NAPI (api.hh.ru/vacancies?keywords=...) с fallback на seed-файлы
браузерного поиска r{N}_p*.json (search_dir, по умолчанию .scratch/vac/).
Мутации (apply/boost/chats/sync_statuses) — через CDP-браузер
(connect_over_cdp); общий браузер не закрывается, закрывается только своя
вкладка. Капча в любой мутации фиксируется в результате (captcha=True).

resume_* берутся из предоставленного маппинга (конструктор), а не из hh.ru
без авторизации; если маппинга нет — SourceNotSupported (ручной режим).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import random
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from core.sources.base import (
    DEFAULT_SOURCE,
    CaptchaError,
    JobSource,
    ReloginRequiredError,
    SourceError,
    SourceNotSupported,
)
from core.sources.hh_text import CAPTCHA_MARK, html_to_lines, parse_details
from core.sources.registry import register_source

UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]
BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru,en;q=0.8",
}
RETRY_STATUSES = (429, 500, 502, 503, 504)
CURRENCY_SYMBOLS = {"RUB": "₽", "USD": "$", "EUR": "€"}
SEARCH_FILE_RE = re.compile(r"^r(\d)_p(\d+)\.json$")
POSTSUBMIT_PREFERRED = ["Удалённо", "Удаленно", "Гибрид", "Москва"]
DELAY_RANGE = (3.0, 7.0)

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
# Состояние сессии hh.ru (пробник check_session + детект в мутациях): без
# сессии auth-required страницы редиректят на логин (passport/login/auth);
# фолбэк — форма входа (поле пароля + текст «Войти/Логин»).
JS_LOGIN_STATE = r"""() => {
  const url = location.href;
  const T = document.body ? (document.body.innerText || '') : '';
  const loginUrl = /passport\.hh\.ru|\/login|\/auth\?|signin/i.test(url);
  const loginForm = !!document.querySelector('input[type="password"]') && /войти|логин/i.test(T);
  const captcha = /подтвердите, что вы не робот|капча/i.test(T);
  return { url, login: loginUrl || loginForm, captcha };
}"""
WAIT_APPLY_FLOW = r"""() => {
  const v = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dlg = [...document.querySelectorAll(
    '[role="dialog"],[role="alertdialog"],[aria-modal="true"]')].some(v);
  return dlg || /\/applicant\/vacancy_response/.test(location.href);
}"""
WAIT_DIALOG = r"""() => {
  const v = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  return [...document.querySelectorAll(
    '[role="dialog"],[role="alertdialog"],[aria-modal="true"]')].some(v);
}"""
WAIT_NEGOTIATIONS_READY = r"""() => !!document.querySelector('[data-qa="negotiations-item"]')
  || /подтвердите, что вы не робот/.test(document.body.innerText || '')"""

# Лента «Отклики и приглашения» (порт scripts/extract_negotiations.js):
# page — по aria-current в nav-кнопках (URL ненадёжен); id вакансии — только
# из referral-ссылки a[href*="/vacancy/"] (может быть пустым — строку не пропускать).
JS_NEGOTIATIONS_EXTRACT = r"""async () => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const STATUSES = ['Не просмотрен', 'Просмотрен', 'Приглашение', 'Собеседование', 'Отказ', 'Выход на работу'];

  const tabs = {};
  for (const t of document.querySelectorAll('[role="tab"]')) {
    const txt = norm(t.textContent);
    if (!txt) continue;
    const m = txt.match(/^(.*?)(\d+)$/);
    if (m) tabs[m[1].trim()] = m[2];
    else tabs[txt] = '';
  }

  let page = '';
  const navBtns = [...document.querySelectorAll('nav button')];
  for (const b of navBtns) {
    const t = norm(b.textContent);
    if (/^\d+$/.test(t) && b.getAttribute('aria-current') === 'true') page = t;
  }
  const pages = navBtns.map(b => norm(b.textContent)).filter(t => /^\d+$/.test(t));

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
    break;
  }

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
}"""

@register_source("hh")
class HHSource(JobSource):
    """Адаптер hh.ru.

    Поиск — NAPI keyword-запрос (strong+medium ключи из config.triage.keywords)
    с fallback на seed-файлы браузерного поиска; детали — SSR HTML. Мутации —
    CDP-браузер. `transport` — injectable httpx.BaseTransport (тесты).
    Капча при сборе деталей бросает SourceError (решить вручную и повторить).
    """

    name = "hh"

    def __init__(
        self,
        config: dict | None = None,
        base_url: str = "https://api.hh.ru",
        web_base: str = "https://hh.ru",
        search_dir: str | Path | None = None,
        transport: httpx.BaseTransport | None = None,
        cdp_url: str = "http://127.0.0.1:9222",
        resumes: dict[str, dict] | None = None,
        income_answer: str = "",
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
        pool: Any | None = None,
        user_id: int | None = None,
    ) -> None:
        self._config = config or {}
        self._base_url = base_url.rstrip("/")
        self._web_base = web_base.rstrip("/")
        self._search_dir = Path(search_dir) if search_dir else Path.cwd() / ".scratch" / "vac"
        self._transport = transport
        self._cdp_url = cdp_url
        self._pool = pool
        self._user_id = user_id
        self._resumes = {k.strip().upper(): v for k, v in (resumes or {}).items()}
        self._income_answer = income_answer
        self._sleep = sleep_fn
        self._rng = rng or random.Random()
        fetch_cfg = self._config.get("fetch", {})
        self._timeout = float(fetch_cfg.get("timeout", 25))
        self._delay_min = float(fetch_cfg.get("delay_min", 1.2))
        self._delay_max = float(fetch_cfg.get("delay_max", 2.2))
        self._batch_limit = int(fetch_cfg.get("batch_limit", 50))

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "search": True,
            "fetch_details": True,
            "apply": True,
            "sync_statuses": True,
            "boost": True,
            "chats": True,
            "resume": bool(self._resumes),
        }

    # -- resume (из предоставленного маппинга, не из hh.ru без auth) --------

    def _slot(self, resume_slot: str) -> str:
        slot = resume_slot.strip().upper()
        if slot not in self._resumes:
            raise SourceNotSupported(
                f"resume_slot={resume_slot!r} не в маппинге резюме; ручной режим"
            )
        return slot

    def resume_text(self, resume_slot: str) -> str:
        info = self._resumes[self._slot(resume_slot)]
        text = str(info.get("text", "")).strip()
        if not text:
            raise SourceNotSupported(f"нет текста резюме для {resume_slot!r}")
        return text

    def resume_title(self, resume_slot: str) -> str:
        info = self._resumes[self._slot(resume_slot)]
        title = str(info.get("title", "")).strip()
        if not title:
            raise SourceNotSupported(f"нет заголовка резюме для {resume_slot!r}")
        return title

    def resume_hash(self, resume_slot: str) -> str:
        info = self._resumes[self._slot(resume_slot)]
        h = str(info.get("hash", "")).strip()
        if not h:
            raise SourceNotSupported(f"нет hash резюме для {resume_slot!r}")
        return h

    # -- поиск ---------------------------------------------------------------

    def _keywords_for(self, resume_slot: str) -> list[str]:
        slot = resume_slot.strip().upper()
        kw = self._config.get("triage", {}).get("keywords", {}).get(slot, {})
        words = [str(w) for w in list(kw.get("strong", [])) + list(kw.get("medium", []))]
        if not words:
            raise SourceError(f"нет ключевых слов для {slot} в config.triage.keywords")
        return words

    def search(
        self,
        resume_slot: str,
        page: int = 0,
        per_page: int = 50,
        **kw: Any,
    ) -> list[dict]:
        """Список search-item общей схемы. `kw["backend"]`: auto|napi|seed."""
        backend = str(kw.get("backend", "auto"))
        if backend not in ("auto", "napi", "seed"):
            raise SourceError(f"неизвестный backend={backend!r}")
        if backend in ("auto", "napi"):
            try:
                return self._search_napi(resume_slot, page, per_page)
            except SourceError:
                if backend == "napi":
                    raise
        return self._search_seed(resume_slot, page, per_page)

    def _search_napi(self, resume_slot: str, page: int, per_page: int) -> list[dict]:
        keywords = " ".join(self._keywords_for(resume_slot))
        params = {
            "keywords": keywords,
            "page": page,
            "per_page": min(per_page, 100),
            "order": "DATEDESC",
        }
        data = self._get_json(f"{self._base_url}/vacancies", params=params)
        return [self._napi_to_item(it) for it in data.get("items", [])]

    @staticmethod
    def _napi_to_item(it: dict) -> dict:
        vid = str(it.get("id", ""))
        salary = it.get("salary") or {}
        s_from, s_to = salary.get("from"), salary.get("to")
        cur = CURRENCY_SYMBOLS.get(str(salary.get("currency", "RUB")), "")
        if s_from is not None and s_to is not None:
            sal = f"{s_from}–{s_to} {cur}".strip()
        elif s_from is not None:
            sal = f"от {s_from} {cur}".strip()
        elif s_to is not None:
            sal = f"до {s_to} {cur}".strip()
        else:
            sal = "не указана"
        company = (it.get("employer") or {}).get("name", "")
        url = it.get("alternate_url") or f"https://hh.ru/vacancy/{vid}"
        return {
            "id": vid,
            "source": DEFAULT_SOURCE,
            "company": company,
            "title": it.get("name", ""),
            "url": url,
            "salary": sal,
        }

    def _search_seed(self, resume_slot: str, page: int, per_page: int) -> list[dict]:
        slot = resume_slot.strip().upper()
        n = slot[1:] if slot.startswith("R") else ""
        if not n.isdigit():
            raise SourceError(f"не могу определить номер резюме из {resume_slot!r}")
        merged: dict[str, dict] = {}
        order: list[tuple[int, str]] = []
        if self._search_dir.is_dir():
            for p in sorted(self._search_dir.iterdir()):
                m = SEARCH_FILE_RE.match(p.name)
                if not m or m.group(1) != n:
                    continue
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                for it in data.get("items", []):
                    item = self._normalize_seed_item(it)
                    if not item["id"] or item["id"] in merged:
                        continue
                    merged[item["id"]] = item
                    order.append((int(m.group(2)), item["id"]))
        order.sort(key=lambda t: (t[0], t[1]))
        items = [merged[i] for _, i in order]
        start = page * per_page
        return items[start : start + per_page]

    @staticmethod
    def _normalize_seed_item(it: dict) -> dict:
        vid = str(it.get("id", "")).strip()
        return {
            "id": vid,
            "source": DEFAULT_SOURCE,
            "company": str(it.get("company", "")),
            "title": str(it.get("title", "")),
            "url": f"https://hh.ru/vacancy/{vid}",
            "salary": "не указана",
        }

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        headers = dict(BASE_HEADERS)
        headers["User-Agent"] = self._rng.choice(UA_LIST)
        last_exc: Exception | None = None
        for attempt in (1, 2):
            try:
                with httpx.Client(
                    timeout=self._timeout, transport=self._transport, headers=headers
                ) as client:
                    resp = client.get(url, params=params)
                if resp.status_code in RETRY_STATUSES:
                    if attempt == 1:
                        self._sleep(5.0)
                        continue
                    raise SourceError(f"hh.ru: {resp.status_code} после повтора: {url}")
                if resp.status_code in (401, 403):
                    raise SourceError(f"hh.ru: доступ запрещён ({resp.status_code}): {url}")
                if resp.status_code >= 400:
                    raise SourceError(f"hh.ru: {resp.status_code}: {url}")
                return resp.json()
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == 1:
                    self._sleep(5.0)
                    continue
                raise SourceError(f"hh.ru: сетевая ошибка: {exc}") from exc
        raise SourceError(f"hh.ru: сетевая ошибка: {last_exc}")

    # -- детали --------------------------------------------------------------

    def fetch_details(self, ids: list[str]) -> list[dict]:
        """Список detail-объектов общей схемы. Капча -> SourceError (решить
        вручную и повторить); 404/410 и сетевые сбои пропускаются."""
        ids = [str(i).strip() for i in ids if str(i).strip()]
        if not ids:
            return []
        if len(ids) > self._batch_limit:
            raise SourceError(f"слишком много id: {len(ids)} > batch_limit={self._batch_limit}")
        details: list[dict] = []
        for i, vid in enumerate(ids):
            if i:
                self._sleep(self._rng.uniform(self._delay_min, self._delay_max))
            try:
                detail, status = self._fetch_one(vid)
            except SourceError as exc:
                if "капча" in str(exc):
                    raise
                continue
            if status != "ok":
                continue
            details.append(detail)
        return details

    def _fetch_one(self, vid: str) -> tuple[dict, str]:
        url = f"{self._web_base}/vacancy/{vid}"
        headers = dict(BASE_HEADERS)
        headers["User-Agent"] = self._rng.choice(UA_LIST)
        last_exc: Exception | None = None
        for attempt in (1, 2):
            try:
                with httpx.Client(
                    timeout=self._timeout, transport=self._transport, headers=headers
                ) as client:
                    resp = client.get(url)
                if resp.status_code in RETRY_STATUSES:
                    if attempt == 1:
                        self._sleep(5.0)
                        continue
                    raise SourceError(f"hh.ru: {resp.status_code} после повтора: {url}")
                if resp.status_code in (404, 410):
                    return {}, "closed"
                if resp.status_code >= 400:
                    raise SourceError(f"hh.ru: {resp.status_code}: {url}")
                lines = html_to_lines(resp.text)
                if CAPTCHA_MARK in resp.text.lower():
                    raise CaptchaError(f"hh.ru: капча на {url}")
                if len(lines) < 20:
                    return {}, "failed"
                d = parse_details(lines, vid)
                if d.get("captcha"):
                    raise CaptchaError(f"hh.ru: капча на {url}")
                d["source"] = DEFAULT_SOURCE
                d["url"] = url
                return d, "ok"
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == 1:
                    self._sleep(5.0)
                    continue
                raise SourceError(f"hh.ru: сетевая ошибка: {exc}") from exc
        raise SourceError(f"hh.ru: сетевая ошибка: {last_exc}")

    # -- CDP-мутации ----------------------------------------------------------

    def _cdp_page(self, action: Callable[[Any], Awaitable[dict]]) -> dict:
        """CDP: своя вкладка, action, закрыть вкладку. Общий браузер не закрываем.

        Pool-режим (этап 4): action в изолированном контексте пользователя
        (BrowserPool); иначе — дефолтный контекст браузера (общий профиль).
        """
        if self._pool is not None:
            return asyncio.run(self._run_pooled(action))
        return asyncio.run(self._run_shared(action))

    async def _run_pooled(self, action: Callable[[Any], Awaitable[dict]]) -> dict:
        """Pool-режим: новая вкладка в контексте пользователя (одна CDP-сессия)."""
        if self._pool is None:
            raise SourceError("pool-режим: не задан pool")
        if self._user_id is None:
            raise SourceError("pool-режим: нет user_id (build_source должен передать)")

        async def fn(ctx: Any) -> dict:
            page = await ctx.new_page()
            try:
                return await action(page)
            finally:
                await page.close()

        return await self._pool.with_context(self._user_id, fn)

    async def _run_shared(self, action: Callable[[Any], Awaitable[dict]]) -> dict:
        """Общий режим: дефолтный контекст браузера (contexts[0])."""
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        try:
            try:
                browser = await pw.chromium.connect_over_cdp(
                    self._cdp_url, timeout=10000
                )
            except Exception as exc:
                raise SourceError(
                    f"CDP: не подключиться к {self._cdp_url}: {exc}"
                ) from exc
            if not browser.contexts:
                raise SourceError(f"CDP: нет контекстов браузера ({self._cdp_url})")
            ctx = browser.contexts[0]
            if not ctx.pages:
                keeper = await ctx.new_page()
                await keeper.goto("about:blank")
            page = await ctx.new_page()
            try:
                return await action(page)
            finally:
                await page.close()
        finally:
            await pw.stop()

    # -- сессия hh.ru (пробник + детект истечения) ---------------------------

    async def _is_login_page(self, page: Any) -> bool:
        """True — страница редиректнула на логин (сессия истекла)."""
        state = await page.evaluate(JS_LOGIN_STATE)
        return bool(state.get("login"))

    def check_session(self) -> dict[str, Any]:
        """Пробник сессии hh.ru (уведомление о повторном логине в ЛК, этап 4).

        Открывает auth-required страницу (лента переговоров) и детектит
        редирект на логин. Возвращает
        {"logged_in": bool, "url": str, "captcha": bool, "source": "hh"}.
        Капча не блокирует пробник (captcha=True, logged_in по редиректу).
        """

        async def action(page: Any) -> dict[str, Any]:
            url = f"{self._web_base}/applicant/negotiations"
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            state = await page.evaluate(JS_LOGIN_STATE)
            return {
                "logged_in": not state.get("login"),
                "url": state.get("url", ""),
                "captcha": bool(state.get("captcha")),
            }

        data = self._cdp_page(action)
        data["source"] = DEFAULT_SOURCE
        return data

    def apply(
        self,
        vacancy_id: str,
        resume_slot: str,
        letter: str = "",
        **kw: Any,
    ) -> dict[str, Any]:
        vid = str(vacancy_id).strip()
        if not vid:
            raise SourceError("пустой vacancy_id")
        title = self.resume_title(resume_slot)
        income = str(kw.get("income_answer") or self._income_answer or "")
        prefs = list(kw.get("postsubmit_preferred") or POSTSUBMIT_PREFERRED)
        return self._cdp_page(
            lambda page: self._apply_on_page(page, vid, title, letter, income, prefs)
        )

    async def _apply_on_page(
        self, page: Any, vid: str, title: str, letter: str, income: str, prefs: list[str]
    ) -> dict[str, Any]:
        url = f"{self._web_base}/vacancy/{vid}"
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.wait_for_function(WAIT_VACANCY_READY, timeout=30000)
        except Exception:
            if await page.evaluate(JS_CAPTCHA):
                return {"ok": False, "captcha": True, "stage": "vacancy"}
            return {"ok": False, "error": "страница вакансии не загрузилась", "stage": "vacancy"}
        if await page.evaluate(JS_CAPTCHA):
            return {"ok": False, "captcha": True, "stage": "vacancy"}
        for _ in range(15):
            if await page.evaluate(JS_WAIT_APPLY_BTN):
                break
            await page.wait_for_timeout(2000)
        if not await page.evaluate(JS_WAIT_APPLY_BTN):
            return {"ok": False, "error": "кнопка «Откликнуться» не найдена", "stage": "vacancy"}
        if not await page.evaluate(JS_CLICK_APPLY):
            return {"ok": False, "error": "не удалось нажать «Откликнуться»", "stage": "vacancy"}
        await page.wait_for_timeout(1500)
        if await self._is_login_page(page):
            raise ReloginRequiredError(
                f"hh.ru: сессия истекла, требуется повторный логин ({page.url})"
            )
        if "/applicant/vacancy_response" in page.url:
            return await self._apply_page_flow(page, title, letter, income, prefs)
        return await self._apply_modal_flow(page, title, letter)

    async def _apply_page_flow(
        self, page: Any, title: str, letter: str, income: str, prefs: list[str]
    ) -> dict[str, Any]:
        state = await page.evaluate(JS_RESPONSE_STATE)
        if state.get("captcha"):
            return {"ok": False, "captcha": True, "stage": "response"}
        if income:
            await page.evaluate(JS_FILL_INCOME, income)
        for f in state.get("fields", []):
            if f.get("val"):
                continue
            if re.search(r"доход|зарплат", str(f.get("ctx", "")), re.I):
                continue
            return {
                "ok": False,
                "error": f"вопрос требует ручного ответа: {str(f.get('ctx', ''))[:120]}",
                "stage": "response",
            }
        card = await page.evaluate(JS_PAGE_RESUME_TEXT)
        if card and title.lower() not in str(card).lower():
            pick = await page.evaluate(JS_PICK_RESUME_OPTION, title)
            if not pick.get("ok"):
                return {
                    "ok": False,
                    "error": f"не выбралось резюме: {pick.get('reason')}",
                    "stage": "resume",
                    "options": pick.get("options", []),
                }
        if letter:
            if await page.evaluate(JS_OPEN_LETTER):
                await page.wait_for_timeout(800)
            if not await page.evaluate(JS_FILL_LETTER_FIELD, letter):
                return {"ok": False, "error": "не удалось заполнить сопроводительное", "stage": "letter"}
        sub = await page.evaluate(JS_SUBMIT_RESPONSE)
        if not sub.get("label"):
            return {"ok": False, "error": "не найдена кнопка отправки", "stage": "submit"}
        await page.wait_for_timeout(2000)
        for _ in range(3):
            dlg = await page.evaluate(JS_POSTSUBMIT_DIALOG)
            if not dlg.get("dialogFound"):
                break
            picked = await page.evaluate(JS_PICK_POSTSUBMIT_OPTION, prefs)
            if not picked.get("ok"):
                break
            await page.wait_for_timeout(1000)
        with contextlib.suppress(Exception):
            await page.wait_for_function(
                "() => !/\\/applicant\\/vacancy_response/.test(location.href)", timeout=20000
            )
        ver = await page.evaluate(JS_VERIFY)
        return {
            "ok": bool(ver.get("evidence")),
            "evidence": ver.get("evidence", ""),
            "tail": ver.get("tail", ""),
            "stage": "done",
        }

    async def _apply_modal_flow(self, page: Any, title: str, letter: str) -> dict[str, Any]:
        try:
            await page.wait_for_function(WAIT_APPLY_FLOW, timeout=20000)
        except Exception:
            if await page.evaluate(JS_CAPTCHA):
                return {"ok": False, "captcha": True, "stage": "dialog"}
            return {"ok": False, "error": "диалог отклика не открылся", "stage": "dialog"}
        state = await page.evaluate(JS_APPLY_DIALOG_STATE, title)
        if state.get("captcha"):
            return {"ok": False, "captcha": True, "stage": "dialog"}
        if not state.get("resumeMatches") and await page.evaluate(JS_CLICK_RESUME_CARD):
            await page.wait_for_timeout(800)
        if letter and not state.get("hasTextarea") and await page.evaluate(JS_CLICK_ADD_LETTER):
            await page.wait_for_timeout(800)
        if letter and not await page.evaluate(JS_FILL_LETTER, letter):
            return {"ok": False, "error": "не удалось заполнить сопроводительное", "stage": "letter"}
        for _ in range(10):
            if await page.evaluate(JS_SUBMIT_ENABLED):
                break
            await page.wait_for_timeout(1000)
        if not await page.evaluate(JS_SUBMIT_ENABLED):
            st = await page.evaluate(JS_MODAL_STATE, title)
            return {
                "ok": False,
                "error": "кнопка отправки неактивна",
                "stage": "submit",
                "buttons": st.get("buttons", []),
            }
        sub = await page.evaluate(JS_SUBMIT)
        if not sub.get("label"):
            return {"ok": False, "error": "не найдена кнопка отправки", "stage": "submit"}
        await page.wait_for_timeout(2500)
        ver = await page.evaluate(JS_VERIFY)
        return {
            "ok": bool(ver.get("evidence")),
            "evidence": ver.get("evidence", ""),
            "tail": ver.get("tail", ""),
            "stage": "done",
        }

    def sync_statuses(self, **_kw: Any) -> dict[str, Any]:
        async def action(page: Any) -> dict[str, Any]:
            url = f"{self._web_base}/applicant/negotiations"
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            if await self._is_login_page(page):
                raise ReloginRequiredError(
                    f"hh.ru: сессия истекла, требуется повторный логин ({page.url})"
                )
            try:
                await page.wait_for_function(WAIT_NEGOTIATIONS_READY, timeout=30000)
            except Exception:
                return {"source": DEFAULT_SOURCE, "captcha": True, "items": []}
            if await page.evaluate(JS_CAPTCHA):
                return {"source": DEFAULT_SOURCE, "captcha": True, "items": []}
            data = await page.evaluate(JS_NEGOTIATIONS_EXTRACT)
            data["source"] = DEFAULT_SOURCE
            return data

        return self._cdp_page(action)

    def boost(self, resume_slots: list[str]) -> dict[str, Any]:
        slots = [s.strip().upper() for s in resume_slots if s.strip()]
        if not slots:
            raise SourceError("пустой список resume_slots")
        hashes: list[tuple[str, str]] = []
        for slot in slots:
            try:
                hashes.append((slot, self.resume_hash(slot)))
            except SourceNotSupported:
                continue
        if not hashes:
            raise SourceNotSupported("нет hash резюме для boost; ручной режим")

        async def action(page: Any) -> dict[str, Any]:
            out: dict[str, Any] = {}
            for i, (slot, h) in enumerate(hashes):
                if i:
                    await page.wait_for_timeout(int(self._rng.uniform(*DELAY_RANGE) * 1000))
                url = f"{self._web_base}/resume/{h}"
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                if await self._is_login_page(page):
                    raise ReloginRequiredError(
                        f"hh.ru: сессия истекла, требуется повторный логин ({page.url})"
                    )
                scan = await page.evaluate(JS_BOOST_SCAN)
                if scan.get("captcha"):
                    out[slot] = {"ok": False, "captcha": True}
                    continue
                btns = [
                    b["t"]
                    for b in scan.get("btns", [])
                    if re.search(r"поднять|продвинуть", str(b.get("t", "")), re.I)
                ]
                if not btns:
                    out[slot] = {
                        "ok": False,
                        "error": "кнопка поднятия не найдена",
                        "cooldown": scan.get("cooldown", ""),
                    }
                    continue
                if not await page.evaluate(JS_BOOST_CLICK, btns[0]):
                    out[slot] = {"ok": False, "error": "не удалось нажать кнопку поднятия"}
                    continue
                await page.wait_for_timeout(1200)
                conf = await page.evaluate(JS_BOOST_CONFIRM)
                if conf.get("paid"):
                    out[slot] = {"ok": False, "paid": True, "text": conf.get("text", "")}
                    continue
                if not conf.get("clicked"):
                    out[slot] = {"ok": False, "error": "нет кнопки подтверждения"}
                    continue
                await page.wait_for_timeout(1500)
                evidence = await page.evaluate(JS_BOOST_EVIDENCE)
                out[slot] = {
                    "ok": bool(evidence),
                    "evidence": evidence,
                    "cooldown": scan.get("cooldown", ""),
                }
            return out

        data = self._cdp_page(action)
        data["source"] = DEFAULT_SOURCE
        return data

    def chats(self, ids: list[str]) -> dict[str, Any]:
        ids = [str(i).strip() for i in ids if str(i).strip()]
        if not ids:
            raise SourceError("пустой список chat ids")

        async def action(page: Any) -> dict[str, Any]:
            out: dict[str, Any] = {}
            for cid in ids:
                url = f"{self._web_base}/chat/{cid}?hhtmFrom=chat"
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                if await self._is_login_page(page):
                    raise ReloginRequiredError(
                        f"hh.ru: сессия истекла, требуется повторный логин ({page.url})"
                    )
                try:
                    await page.wait_for_function(WAIT_CHAT_READY, timeout=30000)
                except Exception:
                    out[cid] = {"captcha": await page.evaluate(JS_CAPTCHA), "messages": []}
                    continue
                data = await page.evaluate(JS_CHAT_EXTRACT)
                data["chat_id"] = cid
                out[cid] = data
            return out

        data = self._cdp_page(action)
        data["source"] = DEFAULT_SOURCE
        return data


__all__ = ["HHSource", "POSTSUBMIT_PREFERRED", "DELAY_RANGE"]
