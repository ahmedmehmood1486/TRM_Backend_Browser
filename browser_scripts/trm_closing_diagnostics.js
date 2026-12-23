// Read-only TRM folder/closing dialog diagnostic.
// Run in Chrome DevTools Console on a folder and again with the
// Mark Items as Closed dialog open. It never clicks, edits, saves or posts.
// It reports structure, not form values, actual passenger names or credentials.
(() => {
  const clean = s => String(s || '').replace(/\s+/g, ' ').trim().slice(0, 150);
  const visible = el => el.getClientRects().length > 0 &&
    getComputedStyle(el).visibility !== 'hidden';
  const meta = el => ({
    tag: el.tagName.toLowerCase(),
    id: el.id || undefined,
    name: el.getAttribute('name') || undefined,
    type: el.getAttribute('type') || undefined,
    class: clean(el.getAttribute('class')) || undefined,
    title: clean(el.getAttribute('title')) || undefined,
    ariaLabel: clean(el.getAttribute('aria-label')) || undefined,
    role: el.getAttribute('role') || undefined,
    disabled: Boolean(el.disabled),
    readOnly: Boolean(el.readOnly)
  });

  const tables = [...document.querySelectorAll('table')].filter(visible).map(table => {
    const header = [...table.querySelectorAll('thead tr')].at(-1);
    if (!header) return null;
    const headers = [...header.cells].map(c => clean(c.innerText));
    const relevant = /ticket no|supplier|payable|buying|commission|closing date|rec#|pax|description/i.test(headers.join(' '));
    if (!relevant) return null;
    const bodyRows = [...table.querySelectorAll('tbody tr')].filter(visible);
    const patterns = new Map();

    for (const row of bodyRows) {
      const cells = [...row.cells].map((cell, i) => ({
        column: headers[i] || String(i + 1),
        controls: [...cell.querySelectorAll('input,select,textarea,button,a,[role="button"],i,svg')]
          .slice(0, 10).map(meta),
        cellClass: clean(cell.getAttribute('class')) || undefined
      })).filter(c => c.controls.length || c.cellClass);
      const key = JSON.stringify(cells, (k, v) => k === 'id' || k === 'name' ? undefined : v);
      if (!patterns.has(key)) patterns.set(key, {count: 0, cells});
      patterns.get(key).count++;
      if (patterns.size >= 16) break;
    }
    return {table: meta(table), headers, visibleRowCount: bodyRows.length,
      rowPatterns: [...patterns.values()]};
  }).filter(Boolean);

  const relevantButtons = [...document.querySelectorAll('button,[role="button"],input[type="button"],input[type="submit"],a')]
    .filter(visible).map(el => {
      const label = clean(el.innerText || el.getAttribute('title') || el.getAttribute('aria-label'));
      return {label, ...meta(el)};
    }).filter(el => /closing|save|loss|approval|add more|refund|credit/i.test(el.label + ' ' + (el.title || '') + ' ' + (el.ariaLabel || '')))
    .slice(0, 50);

  const fields = [...document.querySelectorAll('label')].filter(visible).map(el => {
    const label = clean(el.innerText);
    const control = el.control;
    return {label, control: control ? meta(control) : null};
  }).filter(el => /booked by|vendor reference|available balance|closing date|loss|lead pax/i.test(el.label));

  const report = {path: location.pathname, tables, relevantButtons, fields};
  console.log(JSON.stringify(report, null, 2));
  return report;
})();
