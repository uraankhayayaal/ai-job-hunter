#!/usr/bin/env python3
"""Мутации hh.ru через CDP (порт 9222): apply / boost / chats / status.

Браузер — общий сервис: chromium с --remote-debugging-port=9222
(systemd user unit hh-browser.service; профиль ~/.pw-mcp-profile, DISPLAY=:99).
Playwright MCP подключается к тому же браузеру (--cdp-endpoint http://localhost:9222)
— не запускать свой браузер и НЕ закрывать общий (закрываются только свои вкладки).

Запуск:
  python3 scripts/cdp_actions.py status
  python3 scripts/cdp_actions.py apply --id 123 --resume R1 [--letter TEXT]
      [--hypothesis H] [--customization C]
  python3 scripts/cdp_actions.py boost [--resumes R1,R2]
  python3 scripts/cdp_actions.py chats --ids 111,222
Коды выхода: 0 = ок; 1 = ошибка/блок; 2 = капча.

Безопасность:
  - apply: guard_check.py ДО (exit 1 = блок), record_apply.py ПОСЛЕ ok=true;
  - boost: платные диалоги (₽/заказать/купить/оплат/тариф) НЕ подтверждаются;
  - captcha -> немедленный стоп (exit 2), ручное решение через Remmina (VNC :99);
  - паузы 3-7 c между действиями; screening-вопросы НЕ заполняются.
"""
import argparse
import asyncio
import json
import os
import random
import re
import subprocess
import sys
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

# ---------------------------------------------------------------------------
# JS-сниппеты (самодостаточные функции; сериализуются Playwright как есть)
# ---------------------------------------------------------------------------

JS_GET_BUTTONS = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  return [...document.querySelectorAll('button')].map(b => norm(b.textContent)).filter(Boolean).slice(0, 30);
}"""

JS_CLICK_APPLY = r"""() => {
  const norm = s => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const b = [...document.querySelectorAll('button')].find(x => vis(x) && /откликнуться/i.test(norm(x.textContent)));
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
  if (!ta) return;
  Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set.call(ta, v);
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  ta.dispatchEvent(new Event('change', { bubbles: true }));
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
    """Подключение к общему CDP-браузеру. Возвращает (pw, browser, context)."""
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    browser = await pw.chromium.connect_over_cdp(CDP_URL, timeout=10000)
    if not browser.contexts:
        await pw.stop()
        raise RuntimeError("нет контекстов в CDP-браузере (%s)" % CDP_URL)
    return pw, browser, browser.contexts[0]


def delay_ms():
    return int(random.uniform(*DELAY_RANGE) * 1000)


# ---------------------------------------------------------------------------
# Действия
# ---------------------------------------------------------------------------

async def do_apply(args):
    vid = args.id
    resume = args.resume
    title = RESUME_TITLES[resume]
    result = {"id": vid, "resume": resume}

    rc, guard = run_script("guard_check.py", "--vacancy-id", vid, "--json")
    result["guard"] = guard
    if rc != 0 or (isinstance(guard, dict) and guard.get("status") != "ok"):
        result.update(ok=False, error="guard blocked")
        return result, 1

    pw, browser, ctx = await connect()
    page = await ctx.new_page()
    try:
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

        clicked = await page.evaluate(JS_CLICK_APPLY)
        if not clicked:
            result.update(ok=False, error="no apply button",
                          buttons=await page.evaluate(JS_GET_BUTTONS))
            return result, 1

        await page.wait_for_timeout(1500)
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

        if args.letter:
            await page.evaluate(JS_FILL_LETTER, args.letter)
            await page.wait_for_timeout(500)

        sub = await page.evaluate(JS_SUBMIT)
        if not sub.get("label"):
            result.update(ok=False, error="no submit button",
                          submitScope=sub.get("scope"),
                          buttons=await page.evaluate(JS_GET_BUTTONS))
            return result, 1

        await page.wait_for_timeout(2000)
        r = await page.evaluate(JS_VERIFY)
        ok = bool(r.get("evidence"))
        result.update(ok=ok, evidence=r.get("evidence", ""),
                      submitted=sub.get("label"), submitScope=sub.get("scope"),
                      tail="" if ok else r.get("tail", ""),
                      buttons=[] if ok else r.get("buttons", []))
        if ok:
            rec_cmd = ["record_apply.py", "--vacancy-id", vid,
                       "--resume", resume, "--json"]
            if args.hypothesis:
                rec_cmd += ["--hypothesis", args.hypothesis]
            if args.customization:
                rec_cmd += ["--customization", args.customization]
            rrc, rec = run_script(*rec_cmd)
            result["record"] = rec
            if rrc != 0:
                result["record_error"] = True
        return result, (0 if ok else 1)
    finally:
        await page.close()
        await pw.stop()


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
    ap_apply = sub.add_parser("apply", help="Отклик на вакансию")
    ap_apply.add_argument("--id", required=True, help="ID вакансии")
    ap_apply.add_argument("--resume", choices=["R1", "R2"], required=True)
    ap_apply.add_argument("--letter", default="",
                          help="Сопроводительное письмо (<=1500 символов)")
    ap_apply.add_argument("--hypothesis", default="")
    ap_apply.add_argument("--customization", default="")
    ap_boost = sub.add_parser("boost", help="Поднятие резюме")
    ap_boost.add_argument("--resumes", default="", help="R1,R2 (по умолчанию оба)")
    ap_chats = sub.add_parser("chats", help="Чтение чатов (батчи <=5)")
    ap_chats.add_argument("--ids", required=True, help="ID чатов через запятую")
    args = ap.parse_args()

    if args.cmd == "status":
        st = cdp_status()
        print(json.dumps({"cdp": CDP_URL, "browser": st}, ensure_ascii=False))
        sys.exit(0 if st else 1)
    if args.cmd == "apply":
        res, code = asyncio.run(do_apply(args))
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
