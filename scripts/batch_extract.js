// Батч-обход вакансий: открыть каждую и извлечь детали.
//
// Использование: Playwright MCP → run_code_unsafe, code = <содержимое этого файла>
// (заполнить IDS, батчи по ~10). Результат вернуть inline (в сниппете нет fs/require).
//
// Ограничения run_code_unsafe (ESM VM):
//   - require('fs') → ReferenceError: require is not defined
//   - await import('node:fs') → ERR_VM_DYNAMIC_IMPORT_CALLBACK_MISSING
// → файлы из сниппета писать нельзя, данные возвращаются inline.
//
// Извлекатель дублирует scripts/extract_vacancy.js (держать в синхроне).
async (page) => {
  const IDS = [/* например: 140981043, 140977446, ... (батчи по ~10) */];

  const EXTRACT = () => {
    const id = (location.pathname.match(/vacancy\/(\d+)/) || [])[1] || '';

    let salary = '', best = Infinity;
    for (const e of document.querySelectorAll('div,span,p,h1,h2,h3,strong,b')) {
      const t = (e.textContent || '').trim();
      if (t && t.length < 150 && t.length < best && /₽|уровень дохода не указано/i.test(t)) {
        best = t.length;
        salary = t;
      }
    }

    const after = (label) => {
      const h = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,strong'))
        .find((x) => (x.textContent || '').trim() === label);
      if (!h) return '';
      let n = h.nextElementSibling;
      const out = [];
      while (n && !/^H[1-6]$/.test(n.tagName)) {
        out.push((n.textContent || '').trim());
        n = n.nextElementSibling;
      }
      return out.join(' ').replace(/\s+/g, ' ').trim();
    };

    const section = (label) => {
      const h = Array.from(document.querySelectorAll('strong,h2,h3,h4,h5'))
        .find((x) => (x.textContent || '').trim() === label);
      if (!h) return '';
      let n = h.nextElementSibling;
      const out = [];
      while (n && !/^H[1-6]$/.test(n.tagName)) {
        out.push((n.textContent || '').trim());
        n = n.nextElementSibling;
      }
      return out.join(' ').replace(/\s+/g, ' ').trim();
    };

    const loc = after('Где работать');
    const cond = after('Условия');
    const req = section('Требования') || section('Что мы ждём') || section('Ожидания');
    const resp = section('Обязанности') || section('Чем предстоит заниматься');
    const title = ((document.querySelector('h1') || {}).textContent || '').trim();

    return {
      id,
      title: title.slice(0, 200),
      salary: salary.slice(0, 150),
      loc: loc.slice(0, 150),
      cond: cond.slice(0, 300),
      remote: /удалённо|удаленно/i.test(cond),
      req: req.slice(0, 1500),
      resp: resp.slice(0, 1500),
    };
  };

  const out = [];
  for (const id of IDS) {
    try {
      await page.goto('https://hh.ru/vacancy/' + id, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForTimeout(1000);
      out.push(await page.evaluate(EXTRACT));
    } catch (e) {
      out.push({ id, error: String(e).slice(0, 120) });
    }
  }
  return out;
}
