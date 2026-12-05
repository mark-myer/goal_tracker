/* ─── Work habits ────────────────────────────────────────────────
   Renders /habits/report (daily stats computed on the server from saved
   work sessions) as tiles, a day-by-day timeline and a table, and runs the
   "Ask" panel, which streams Claude's answer from /habits/ask. Every value
   in the timeline is also in the table; tooltips only add convenience. */

const SVGNS = 'http://www.w3.org/2000/svg';
const state = { days: 28, report: null, chat: [], busy: false };

// ── Helpers ───────────────────────────────────────────────────
function el(tag, attrs = {}, text) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined) node.setAttribute(k, v);
  if (text != null) node.textContent = text;
  return node;
}
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'style') node.style.cssText = v;
    else if (k === 'class') node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}
const hrs = (v) => `${(+v).toLocaleString(undefined, { maximumFractionDigits: 1 })} h`;
const parseDay = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const isoOf = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const dayLabel = (s, opts = { weekday: 'short', month: 'short', day: 'numeric' }) => parseDay(s).toLocaleDateString(undefined, opts);
// "HH:MM" (+1d) → minutes after the day's midnight
const toMin = (t) => (t ? +t.slice(0, 2) * 60 + +t.slice(3, 5) + (t.endsWith('+1d') ? 1440 : 0) : null);
const fmtMin = (m) => {
  const d = Math.floor(m / 1440), r = Math.round(m) % 1440;
  const hh = Math.floor(r / 60), mm = r % 60;
  const t = new Date(2000, 0, 1, hh, mm).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  return d ? `${t} +1d` : t;
};
// "2026-12-01T09:30" → minutes after midnight of `day`
const minOf = (iso, day) => (iso ? (parseDay(iso.slice(0, 10)) - parseDay(day)) / 60000 + +iso.slice(11, 13) * 60 + +iso.slice(14, 16) : null);
const median = (xs) => {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b), m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

const tip = h('div', { class: 'inc-tip', role: 'tooltip' });
document.body.append(tip);
function showTip(evt, title, rows) {
  tip.replaceChildren(h('div', { class: 'inc-tip-title' }, title));
  for (const r of rows) {
    const row = h('div', { class: 'inc-tip-row' });
    row.append(h('strong', {}, r.value));
    if (r.color) row.append(h('span', { class: 'inc-tip-key', style: `background:${r.color}` }));
    if (r.label) row.append(h('span', {}, r.label));
    tip.append(row);
  }
  let x, y;
  if (evt.clientX != null && evt.type !== 'focus') { x = evt.clientX; y = evt.clientY; }
  else { const b = evt.target.getBoundingClientRect(); x = b.left + b.width / 2; y = b.top; }
  tip.classList.add('show');
  const w = tip.offsetWidth, ht = tip.offsetHeight;
  tip.style.left = `${Math.min(Math.max(8, x + 14), window.innerWidth - w - 8)}px`;
  tip.style.top = `${Math.max(8, y - ht - 12)}px`;
}
const hideTip = () => tip.classList.remove('show');

const colorOf = (r) => Object.fromEntries(r.streams.map((s, i) => [s.name, s.color || ['#338ced', '#e76624'][i % 2]]));

// ── Tiles ─────────────────────────────────────────────────────
function tile(label, value, rows = [], note = '') {
  return h('div', { class: 'panel inc-tile' },
    h('div', { class: 'inc-label' }, label),
    h('div', { class: 'inc-tile-value' }, value),
    rows.length ? h('div', { class: 'inc-tile-rows' }, ...rows.map(r => h('div', { class: 'inc-tile-row' },
      r.color ? h('span', { class: 'inc-key-swatch', style: `background:${r.color}` }) : null,
      h('span', {}, r.label), h('b', {}, r.value)))) : null,
    note ? h('div', { class: 'inc-note' }, note) : null);
}

function renderTiles(r) {
  const worked = r.days.filter(d => d.sessions);
  const starts = worked.map(d => toMin(d.first_start)).filter(v => v != null);
  const stops = worked.map(d => toMin(d.last_stop)).filter(v => v != null);
  const colors = colorOf(r), t = r.totals;
  const perDay = worked.length ? t.total_hours / worked.length : 0;
  const long = worked.filter(d => d.total_hours >= 10).length;
  document.getElementById('habTiles').replaceChildren(
    tile('Hours worked', hrs(t.total_hours),
      Object.entries(t.hours).map(([k, v]) => ({ label: k, value: hrs(v), color: colors[k] })),
      `${worked.length} days · ${hrs(perDay)} a day worked`),
    tile('Typical start', starts.length ? fmtMin(median(starts)) : '—',
      starts.length ? [{ label: 'Earliest', value: fmtMin(Math.min(...starts)) }, { label: 'Latest', value: fmtMin(Math.max(...starts)) }] : [],
      'median first start of the day'),
    tile('Typical finish', stops.length ? fmtMin(median(stops)) : '—',
      stops.length ? [{ label: 'Earliest', value: fmtMin(Math.min(...stops)) }, { label: 'Latest', value: fmtMin(Math.max(...stops)) }] : [],
      'median last stop of the day'),
    tile('Long days', String(long), [
      { label: 'Weekends worked', value: t.weekend_days_worked },
      { label: 'Days off worked', value: t.days_off_worked },
      { label: 'Jobs overlapping', value: hrs(t.overlap_hours) },
      { label: 'Logged ≠ start–stop', value: t.mismatched },
    ], '10 h or more worked in a day'),
  );
}

// ── Timeline ──────────────────────────────────────────────────
function renderTimeline(r) {
  const box = document.getElementById('timeline');
  const colors = colorOf(r);
  const lanes = r.streams.map(s => s.name);
  const byDay = {};
  for (const s of r.sessions) (byDay[s.day] ||= []).push(s);
  const today = isoOf(new Date());
  const nowMin = new Date().getHours() * 60 + new Date().getMinutes();

  // Every day in the range, oldest at the top.
  const days = [];
  for (let d = parseDay(r.start); d <= parseDay(r.end); d.setDate(d.getDate() + 1)) days.push(isoOf(d));
  const info = Object.fromEntries(r.days.map(d => [d.date, d]));

  const blocks = [];
  let untimed = 0;
  for (const day of days) {
    for (const s of byDay[day] || []) {
      const a = minOf(s.start, day);
      let b = minOf(s.end, day);
      if (a == null) { untimed++; continue; }
      if (b == null) b = s.open && day === today ? Math.max(nowMin, a + 5) : a + s.hours * 60;
      blocks.push({ day, s, a, b, open: s.open && !s.end });
    }
  }
  let lo = Math.min(7 * 60, ...blocks.map(x => x.a)), hi = Math.max(18 * 60, ...blocks.map(x => x.b));
  lo = Math.floor(lo / 60) * 60; hi = Math.min(Math.ceil(hi / 60) * 60, 36 * 60);

  const W = Math.max(box.clientWidth, 320), labelW = 92, padR = 26, top = 22;
  const laneH = 9, laneGap = 2, rowGap = 6;
  const rowH = lanes.length * laneH + (lanes.length - 1) * laneGap;
  const H = top + days.length * (rowH + rowGap) + 4;
  const x = (m) => labelW + (m - lo) / (hi - lo) * (W - labelW - padR);
  const svg = el('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img',
    'aria-label': 'Work blocks by day and time of day; the daily summary table below has the same data' });

  const step = (hi - lo) / 60 > 12 ? 180 : 120;
  for (let m = lo; m <= hi; m += 60) {
    svg.append(el('line', { x1: x(m), x2: x(m), y1: top - 4, y2: H - 4, stroke: 'var(--grid)', 'stroke-width': 1, 'stroke-opacity': (m - lo) % step ? 0.45 : 1 }));
    if ((m - lo) % step === 0) svg.append(el('text', { x: x(m), y: 12, 'text-anchor': 'middle', class: 'axis-text' }, fmtMin(m).replace(':00', '')));
  }
  days.forEach((day, i) => {
    const y = top + i * (rowH + rowGap);
    const d = info[day];
    const weekend = [0, 6].includes(parseDay(day).getDay());
    if (weekend || d?.day_off) svg.append(el('rect', { x: labelW - 4, y: y - 2, width: W - labelW - padR + 8, height: rowH + 4, rx: 3, class: 'hab-offrow' }));
    svg.append(el('text', { x: 0, y: y + rowH / 2 + 4, class: 'axis-text' + (day === today ? ' hab-today' : '') },
      dayLabel(day, { weekday: 'short', month: 'numeric', day: 'numeric' }) + (d?.day_off ? ' ·off' : '')));
  });
  for (const bl of blocks) {
    const i = days.indexOf(bl.day), lane = lanes.indexOf(bl.s.stream);
    const y = top + i * (rowH + rowGap) + lane * (laneH + laneGap);
    const x1 = x(bl.a), w = Math.max(x(bl.b) - x1, 3);
    const rect = el('rect', { x: x1, y, width: w, height: laneH, rx: 2, fill: colors[bl.s.stream], tabindex: 0,
      class: 'hab-block' + (bl.open ? ' hab-open' : '') });
    const what = [bl.s.project, bl.s.task, bl.s.description].filter(Boolean).join(' · ');
    const rows = [
      { value: `${fmtMin(bl.a)} – ${bl.open ? (bl.s.stream === 'GPI' ? 'still clocked in' : 'running') : fmtMin(bl.b)}`, color: colors[bl.s.stream], label: bl.s.stream },
      { value: hrs(bl.s.hours), label: 'logged' },
    ];
    if (what) rows.push({ value: what });
    const show = (e) => showTip(e, dayLabel(bl.day, { weekday: 'long', month: 'short', day: 'numeric' }), rows);
    rect.addEventListener('mousemove', show); rect.addEventListener('focus', show);
    rect.addEventListener('mouseleave', hideTip); rect.addEventListener('blur', hideTip);
    svg.append(rect);
  }
  box.replaceChildren(svg);

  document.getElementById('tlLegend').replaceChildren(...r.streams.map(s =>
    h('span', { class: 'inc-key' }, h('span', { class: 'inc-key-swatch', style: `background:${colors[s.name]}` }), s.name)));
  document.getElementById('tlNote').textContent = untimed
    ? `${untimed} timesheet line${untimed === 1 ? ' has' : 's have'} no start/stop time, so ${untimed === 1 ? "it isn't" : "they aren't"} drawn; ${untimed === 1 ? 'it counts' : 'they count'} in the hours.`
    : 'Shaded rows are weekends and days off.';
}

// ── Table ─────────────────────────────────────────────────────
function renderTable(r) {
  const names = r.streams.map(s => s.name);
  const flags = (d) => [
    d.overlap_hours ? `${hrs(d.overlap_hours)} overlap` : '',
    d.mismatched ? `${d.mismatched} logged ≠ start–stop` : '',
    d.untimed ? `${d.untimed} untimed` : '',
    d.open ? `${d.open} open` : '',
  ].filter(Boolean).join(' · ');
  const rows = [...r.days].reverse().map(d => h('tr', {},
    h('td', { class: 'hab-day' }, dayLabel(d.date), d.day_off ? h('div', { class: 'inc-note' }, d.day_off) : null),
    h('td', { class: 'num' }, d.first_start ? fmtMin(toMin(d.first_start)) : '—'),
    h('td', { class: 'num' }, d.last_stop ? fmtMin(toMin(d.last_stop)) : '—'),
    ...names.map(n => h('td', { class: 'num' }, d.hours[n] ? hrs(d.hours[n]) : '—')),
    h('td', { class: 'num' }, d.span_hours != null ? hrs(d.span_hours) : '—'),
    h('td', { class: 'num' }, d.gap_hours ? hrs(d.gap_hours) : '—'),
    h('td', { class: 'hab-flags' }, flags(d) || '—')));
  document.getElementById('dayTable').replaceChildren(h('div', { class: 'inc-table-scroll' }, h('table', { class: 'inc-table' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Day'), h('th', { class: 'num' }, 'Start'), h('th', { class: 'num' }, 'Stop'),
      ...names.map(n => h('th', { class: 'num' }, n)), h('th', { class: 'num' }, 'Span'), h('th', { class: 'num' }, 'Gaps'), h('th', {}, 'Flags'))),
    h('tbody', {}, ...rows))));
}

// ── Load ──────────────────────────────────────────────────────
function range() {
  const end = new Date();
  const start = new Date(end.getFullYear(), end.getMonth(), end.getDate() - state.days + 1);
  return { start: isoOf(start), end: isoOf(end) };
}

async function load() {
  const { start, end } = range();
  document.querySelectorAll('.hab-range button').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.days === state.days)));
  try {
    const r = await api.request(`/habits/report?start=${start}&end=${end}`);
    state.report = r;
    document.getElementById('habSubtitle').textContent =
      `${dayLabel(start, { month: 'short', day: 'numeric' })} – ${dayLabel(end, { month: 'short', day: 'numeric', year: 'numeric' })} · GPI punches and timesheets saved at each sync`;
    const empty = !r.sessions.length;
    document.getElementById('habEmpty').hidden = !empty;
    document.getElementById('habBody').hidden = empty;
    document.getElementById('habTiles').hidden = empty;
    document.getElementById('askSetup').hidden = r.ai_configured;
    document.getElementById('askForm').hidden = !r.ai_configured;
    document.getElementById('askChips').hidden = !r.ai_configured || state.chat.length > 0;
    document.getElementById('askScope').textContent = r.ai_configured
      ? `Claude sees your ${r.sessions.length} work blocks from these ${state.days} days.`
      : '';
    if (!empty) { renderTiles(r); renderTimeline(r); renderTable(r); }
  } catch (e) {
    showToast(`Couldn't load work habits: ${e.message}`, 'error');
  }
}

// ── Ask panel ─────────────────────────────────────────────────
const STARTERS = [
  'How consistent are my start and finish times, and what stands out?',
  'Where am I losing time to gaps or context switching?',
  'Do my two jobs overlap? Which days, and what might explain it?',
  'Am I working sustainable hours? Look at long days, weekends and days off.',
  'Are my Techsystech timesheets logged accurately against start and stop?',
];

// Minimal, safe Markdown: escape first, then headings, lists, bold, italics, code.
function markdown(src) {
  const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*\w])[*_]([^*_\n]+)[*_](?=[^*\w]|$)/g, '$1<em>$2</em>');
  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of src.split('\n')) {
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)/))) { close(); out.push(`<h${Math.min(m[1].length + 2, 6)}>${inline(m[2])}</h${Math.min(m[1].length + 2, 6)}>`); }
    else if ((m = line.match(/^\s*[-*•]\s+(.*)/))) { if (list !== 'ul') { close(); out.push('<ul>'); list = 'ul'; } out.push(`<li>${inline(m[1])}</li>`); }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== 'ol') { close(); out.push('<ol>'); list = 'ol'; } out.push(`<li>${inline(m[1])}</li>`); }
    else if (!line.trim()) close();
    else { close(); out.push(`<p>${inline(line)}</p>`); }
  }
  close();
  return out.join('');
}

function renderChat() {
  const log = document.getElementById('askLog');
  log.replaceChildren(...state.chat.map(m => {
    const node = h('div', { class: `hab-msg hab-${m.role}` });
    if (m.role === 'assistant') node.innerHTML = markdown(m.content) || '<p class="inc-note">Thinking…</p>';
    else node.textContent = m.content;
    return node;
  }));
  document.getElementById('askReset').hidden = !state.chat.length;
  document.getElementById('askChips').hidden = !!state.chat.length || !state.report?.ai_configured;
  log.lastElementChild?.scrollIntoView({ block: 'nearest' });
}

async function ask(question) {
  if (state.busy || !question.trim()) return;
  state.busy = true;
  const send = document.getElementById('askSend');
  send.disabled = true;
  const { start, end } = range();
  state.chat.push({ role: 'user', content: question.trim() });
  const answer = { role: 'assistant', content: '' };
  state.chat.push(answer);
  renderChat();
  try {
    const res = await fetch('/habits/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start, end, messages: state.chat.slice(0, -1) }),
    });
    if (res.status === 401) { location.href = `/login?next=${encodeURIComponent(location.pathname)}`; return; }
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try { msg = (await res.json()).detail || msg; } catch (_) { /* ignore */ }
      throw new Error(msg);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      answer.content += decoder.decode(value, { stream: true });
      renderChat();
    }
    answer.content += decoder.decode();
    if (!answer.content.trim()) answer.content = '_No answer came back. Try again._';
  } catch (e) {
    answer.content = `**Couldn't get an answer:** ${e.message}`;
  } finally {
    // Keep failed turns out of the history sent with the next question.
    if (answer.content.startsWith("**Couldn't get an answer")) state.chat.splice(-2, 1);
    state.busy = false;
    send.disabled = false;
    renderChat();
  }
}

function initAsk() {
  document.getElementById('askChips').replaceChildren(...STARTERS.map(q => {
    const b = h('button', { class: 'btn ghost sm hab-chip', type: 'button' }, q);
    b.addEventListener('click', () => ask(q));
    return b;
  }));
  const input = document.getElementById('askInput');
  document.getElementById('askForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const q = input.value;
    input.value = '';
    ask(q);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); document.getElementById('askForm').requestSubmit(); }
  });
  document.getElementById('askReset').addEventListener('click', () => { state.chat = []; renderChat(); });
}

async function loadSidebar() {
  try {
    const stats = await api.userStats();
    document.getElementById('sideLevel').textContent = stats.level;
    document.getElementById('sideXp').textContent = stats.total_xp.toLocaleString();
    document.getElementById('sideStreak').textContent = stats.streak;
    document.getElementById('sideXpBar').style.width = `${(xpProgress(stats).pct * 100).toFixed(1)}%`;
  } catch (_) { /* sidebar is optional */ }
}

document.querySelectorAll('.hab-range button').forEach(b => b.addEventListener('click', () => {
  state.days = +b.dataset.days;
  if (state.chat.length) { state.chat = []; renderChat(); } // answers were about the old range
  load();
}));
let resizeTimer;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => state.report?.sessions.length && renderTimeline(state.report), 150);
});
setupSSE(() => load(), 'income_update');
initAsk();
load();
loadSidebar();
