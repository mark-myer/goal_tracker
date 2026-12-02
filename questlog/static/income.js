/* ─── Income dashboard ───────────────────────────────────────────
   Renders /income/summary: the year vs target and pace, today / week /
   month tiles, and four charts (this week, cumulative vs pace, weekly,
   calendar). Charts are plain SVG. Every value in a chart is also in a
   table, tiles or labels; tooltips only add convenience. */

const state = { periodId: null, summary: null };
const SVGNS = 'http://www.w3.org/2000/svg';
const DAY_MS = 86400000;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

// ── Formatting ────────────────────────────────────────────────
const usd = (v, cents = false) => (v < 0 ? '−' : '') + '$' + Math.abs(v).toLocaleString(undefined,
  { minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: cents ? 2 : 0 });
function usdCompact(v) {
  const a = Math.abs(v);
  if (a >= 1e6) return `$${+(v / 1e6).toFixed(1)}M`;
  if (a >= 10000) return `$${+(v / 1000).toFixed(a >= 100000 ? 0 : 1)}K`;
  return usd(v);
}
const hrs = (h) => `${(+h).toLocaleString(undefined, { maximumFractionDigits: 1 })} h`;
const parseDay = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const dayLabel = (s, opts = { weekday: 'short', month: 'short', day: 'numeric' }) => parseDay(s).toLocaleDateString(undefined, opts);
const isWorkday = (d) => d.getDay() !== 0 && d.getDay() !== 6;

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

// Clean axis ticks: 0..max in 4–5 steps of 1/2/2.5/5 × 10^n.
function niceTicks(max, count = 4) {
  if (max <= 0) return [0];
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw);
  const ticks = [];
  for (let v = 0; v <= max + step * 0.001; v += step) ticks.push(v);
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

// ── Tooltip (one shared element; content built with textContent) ──
const tip = h('div', { class: 'inc-tip', role: 'tooltip' });
document.body.append(tip);
function showTip(evt, title, rows) {
  tip.replaceChildren(h('div', { class: 'inc-tip-title' }, title));
  for (const r of rows) {
    const row = h('div', { class: 'inc-tip-row' });
    row.append(h('strong', {}, r.value));
    if (r.color) row.append(h('span', { class: 'inc-tip-key', style: `background:${r.color}` }));
    row.append(h('span', {}, r.label));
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

function streamRows(byStream, s) {
  return s.streams
    .filter(st => (byStream[st.id] || 0) !== 0)
    .map(st => ({ value: usd(byStream[st.id], true), label: st.name, color: st.color }));
}

function legendInto(container, streams, withTarget = false) {
  container.replaceChildren();
  for (const st of streams) {
    container.append(h('span', { class: 'inc-key' },
      h('span', { class: 'inc-key-swatch', style: `background:${st.color}` }), st.name));
  }
  if (withTarget) {
    container.append(h('span', { class: 'inc-key' },
      h('span', { class: 'inc-key-line', style: 'background:var(--pace-ink)' }), 'Target'));
  }
}

// ── Hero, tiles ───────────────────────────────────────────────
function renderHero(s) {
  document.getElementById('heroValue').replaceChildren(drill(usd(s.ytd), { start: s.start, end: s.date, title: `since ${dayLabel(s.start, { month: 'short', day: 'numeric', year: 'numeric' })}` }));
  document.getElementById('heroSub').textContent =
    `of ${usd(s.target)} target · ${s.pct.toFixed(1)}% · through ${dayLabel(s.date, { month: 'long', day: 'numeric' })}`;

  const pill = document.getElementById('pacePill');
  const ahead = s.ahead_by >= 0;
  const days = Math.abs(s.ahead_workdays);
  pill.className = `inc-pace-pill ${ahead ? 'ahead' : 'behind'}`;
  pill.replaceChildren(
    h('span', { class: 'pill-icon', 'aria-hidden': 'true' }, ahead ? '▲' : '▼'),
    h('span', {}, `${ahead ? 'Ahead of' : 'Behind'} pace by ${usd(Math.abs(s.ahead_by))}`),
    h('span', { class: 'pill-sub' }, `${days.toFixed(1)} workday${days === 1 ? '' : 's'}`),
  );

  const pct = s.target ? Math.min(100, (s.ytd / s.target) * 100) : 0;
  const pacePct = s.target ? Math.min(100, (s.expected_to_date / s.target) * 100) : 0;
  document.getElementById('yearMeterFill').style.width = `${pct}%`;
  document.getElementById('yearMeterPace').style.left = `calc(${pacePct}% - 1px)`;
  document.getElementById('yearMeter').setAttribute('aria-label',
    `${usd(s.ytd)} earned of ${usd(s.target)}; pace calls for ${usd(s.expected_to_date)} by now`);

  const diff = s.projected - s.target;
  document.getElementById('statProjectedLabel').textContent = `Projected by ${dayLabel(s.end, { month: 'short', day: 'numeric', year: 'numeric' })}`;
  document.getElementById('statProjected').textContent = usd(s.projected);
  document.getElementById('statProjectedNote').textContent = s.workdays_elapsed
    ? `${diff >= 0 ? usd(diff) + ' over' : usd(-diff) + ' short of'} target at your average so far`
    : 'Available after your first workday';
  document.getElementById('statRequired').textContent = usd(s.required_per_workday);
  document.getElementById('statRequiredNote').textContent =
    `Plan is ${usd(s.per_workday)}/workday · ${usd(s.required_per_workday * 5)}/week`;
  document.getElementById('statWorkdays').textContent = s.workdays_remaining;
  document.getElementById('statWorkdaysNote').textContent =
    `of ${s.workdays_total} in this goal${s.days_off_count ? ` (Mon–Fri, minus ${s.days_off_count} days off)` : ' (Mon–Fri)'}`;
}

function tile(container, { label, earned, target, rows, done, emptyNote, range }) {
  container.replaceChildren(h('div', { class: 'inc-label' }, label));
  const value = h('div', { class: 'inc-tile-value' }, drill(usd(earned), range));
  if (target > 0) value.append(' ', h('small', {}, `/ ${usd(target)}`));
  container.append(value);
  if (target > 0) {
    const meter = h('div', { class: 'inc-meter sm', role: 'img', 'aria-label': `${usd(earned)} of ${usd(target)}` },
      h('div', { class: 'inc-meter-fill', style: `width:${Math.min(100, (earned / target) * 100)}%` }));
    container.append(meter);
    container.append(earned >= target
      ? h('div', { class: 'inc-note inc-done' }, `✓ Target hit${earned > target ? ` · +${usd(earned - target)}` : ''}`)
      : h('div', { class: 'inc-note' }, `${usd(target - earned)} to go${done ? ` · ${done}` : ''}`));
  } else if (emptyNote) {
    container.append(h('div', { class: 'inc-note' }, emptyNote));
  }
  if (rows.length) {
    const list = h('div', { class: 'inc-tile-rows' });
    for (const r of rows) {
      const row = h('span', { class: 'inc-tile-row' },
        h('span', { class: 'stream-dot', style: `background:${r.color};width:8px;height:8px;border-radius:2px` }),
        r.name, h('b', {}, r.value));
      list.append(drill(row, { ...range, streamId: r.id }));
    }
    container.append(list);
  }
}

function renderTiles(s) {
  const unitNote = (st, units) => st.unit === 'hours' ? ` · ${hrs(units)}` : '';
  tile(document.getElementById('tileToday'), {
    label: `Today · ${dayLabel(s.date)}`,
    earned: s.today.earned, target: s.today.target,
    emptyNote: s.today.day_off ? `${s.today.day_off} — day off, no target` : 'Weekend — no target, earnings still count',
    rows: s.streams.filter(st => st.today).map(st => ({ id: st.id, name: st.name, color: st.color, value: usd(st.today) + unitNote(st, st.today_units) })),
    range: { start: s.date, end: s.date, title: 'today' },
  });
  const weekWorkdaysLeft = s.week.days.filter(d => d.future && d.target > 0).length + (s.today.workday ? 1 : 0);
  const weekNeed = s.week.target - s.week.earned;
  tile(document.getElementById('tileWeek'), {
    label: `This week · from ${dayLabel(s.week.start, { month: 'short', day: 'numeric' })}`,
    earned: s.week.earned, target: s.week.target,
    done: weekWorkdaysLeft && weekNeed > 0 ? `${usd(weekNeed / weekWorkdaysLeft)}/day for ${weekWorkdaysLeft} workday${weekWorkdaysLeft === 1 ? '' : 's'}` : '',
    rows: s.streams.filter(st => st.week).map(st => ({ id: st.id, name: st.name, color: st.color, value: usd(st.week) + unitNote(st, st.week_units) })),
    range: { start: s.week.start, end: isoAdd(s.week.start, 6) },
  });
  tile(document.getElementById('tileMonth'), {
    label: `This month · ${parseDay(s.month.start).toLocaleDateString(undefined, { month: 'long' })}`,
    earned: s.month.earned, target: s.month.target,
    rows: s.streams.filter(st => st.month).map(st => ({ id: st.id, name: st.name, color: st.color, value: usd(st.month) })),
    range: { start: s.month.start, end: isoOf(addDays(new Date(parseDay(s.month.start).getFullYear(), parseDay(s.month.start).getMonth() + 1, 1), -1)) },
  });
}

// ── Stacked columns (this week; every week) ───────────────────
function stackedColumns(container, items, s, opts) {
  const width = Math.max(container.clientWidth, 280);
  const height = opts.height;
  const m = { top: 22, right: 8, bottom: 26, left: 48 };
  const plotW = width - m.left - m.right, plotH = height - m.top - m.bottom;
  const max = Math.max(1, ...items.map(it => Math.max(it.total, it.target || 0)));
  const ticks = niceTicks(max);
  const yMax = ticks[ticks.length - 1];
  const y = v => m.top + plotH - (v / yMax) * plotH;
  const slot = plotW / items.length;
  const barW = Math.max(3, Math.min(24, slot - (opts.gap ?? 2)));

  const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img', 'aria-label': opts.label });
  for (const t of ticks) {
    svg.append(el('line', { x1: m.left, x2: width - m.right, y1: y(t), y2: y(t), stroke: t === 0 ? 'var(--axis)' : 'var(--grid)', 'stroke-width': 1 }));
    svg.append(el('text', { x: m.left - 8, y: y(t) + 4, 'text-anchor': 'end', class: 'axis-text' }, usdCompact(t)));
  }

  items.forEach((it, i) => {
    const cx = m.left + slot * i + slot / 2;
    const g = el('g', { class: 'col-group' });
    if (opts.focusable) { g.setAttribute('tabindex', '0'); g.setAttribute('aria-label', it.aria); }
    // stacked segments, bottom-up; 2px surface gap between segments; rounded top on the last
    let base = 0;
    const segs = s.streams.filter(st => (it.byStream[st.id] || 0) > 0);
    segs.forEach((st, j) => {
      const v = it.byStream[st.id];
      const y0 = y(base), y1 = y(base + v);
      const gap = j > 0 ? 2 : 0;
      const hgt = Math.max(0, y0 - y1 - gap);
      if (hgt > 0) {
        const top = j === segs.length - 1;
        const r = top ? Math.min(4, hgt, barW / 2) : 0;
        g.append(el('path', { class: 'col-seg', fill: st.color, d: roundedTop(cx - barW / 2, y1, barW, hgt, r) }));
      }
      base += v;
    });
    // target tick
    if (it.target > 0) {
      g.append(el('line', { x1: cx - barW / 2 - 4, x2: cx + barW / 2 + 4, y1: y(it.target), y2: y(it.target), stroke: 'var(--pace-ink)', 'stroke-width': 2, 'stroke-linecap': 'round' }));
    }
    if (opts.capLabels && it.total > 0) {
      // Keep the cap label clear of the target mark: if they'd touch, sit above both.
      let ly = y(it.total) - 6;
      if (it.target > 0 && Math.abs(ly - y(it.target)) < 12) ly = Math.min(ly, y(it.target)) - 8;
      g.append(el('text', { x: cx, y: ly, 'text-anchor': 'middle', class: 'value-text' }, usdCompact(it.total)));
    }
    if (it.xLabelNote) {
      g.append(el('text', { x: cx, y: y(0) - 6, 'text-anchor': 'middle', class: 'axis-text' }, it.xLabelNote));
    }
    if (it.xLabel) {
      g.append(el('text', { x: cx, y: height - 8, 'text-anchor': 'middle', class: 'axis-text', 'font-weight': it.emphasis ? 700 : 400, fill: it.emphasis ? 'var(--ink)' : undefined }, it.xLabel));
    }
    // hit area: full slot height, wider than the bar
    const hit = el('rect', { class: 'mark-hit', x: m.left + slot * i, y: m.top, width: slot, height: plotH });
    g.append(hit);
    if (it.select) {
      g.style.cursor = 'pointer';
      g.addEventListener('click', () => openRecords(it.select));
      g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openRecords(it.select); } });
    }
    const show = (e) => showTip(e, it.title, it.tipRows);
    g.addEventListener('pointermove', show);
    g.addEventListener('pointerleave', hideTip);
    g.addEventListener('focus', show);
    g.addEventListener('blur', hideTip);
    if (it.faded) g.setAttribute('opacity', '0.55');
    svg.append(g);
  });

  if (opts.xTicks) for (const t of opts.xTicks) {
    svg.append(el('text', { x: m.left + slot * t.index + slot / 2, y: height - 8, 'text-anchor': 'middle', class: 'axis-text' }, t.label));
  }
  container.replaceChildren(svg);
}

function roundedTop(x, y, w, hgt, r) {
  return `M${x},${y + hgt} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + hgt} Z`;
}

function renderWeek(s) {
  const items = s.week.days.map(d => {
    const tipRows = [{ value: usd(d.earned, true), label: 'Earned' }];
    if (d.day_off) tipRows.unshift({ value: 'Day off', label: d.day_off });
    if (d.target) tipRows.push({ value: usd(d.target), label: 'Target', color: 'var(--pace-ink)' });
    tipRows.push(...streamRows(d.by_stream, s));
    return {
      total: d.earned, target: d.target, byStream: d.by_stream, faded: d.future,
      xLabel: WEEKDAYS[(parseDay(d.date).getDay() + 6) % 7], emphasis: d.date === s.date,
      title: dayLabel(d.date, { weekday: 'long', month: 'short', day: 'numeric' }), tipRows,
      aria: `${dayLabel(d.date)}: ${usd(d.earned)} earned${d.target ? ` of ${usd(d.target)} target` : ''}${d.day_off ? `, day off (${d.day_off})` : ''}`,
      xLabelNote: d.day_off ? 'off' : null,
      select: d.future ? null : { start: d.date, end: d.date },
    };
  });
  stackedColumns(document.getElementById('weekChart'), items, s,
    { height: 220, capLabels: true, focusable: true, gap: 10, label: 'Earnings per day this week, stacked by stream, with daily targets' });
}

function renderWeeks(s) {
  const items = s.weeks.map(w => {
    return {
      total: w.earned, target: w.target, byStream: w.by_stream,
      title: `Week of ${dayLabel(w.start, { month: 'short', day: 'numeric' })}`,
      select: { start: w.start < s.start ? s.start : w.start, end: isoAdd(w.start, 6) < s.date ? isoAdd(w.start, 6) : s.date },
      tipRows: [{ value: usd(w.earned, true), label: 'Earned' }, { value: usd(w.target), label: 'Target', color: 'var(--pace-ink)' }, ...streamRows(w.by_stream, s)],
    };
  });
  const xTicks = [];
  s.weeks.forEach((w, i) => {
    const d = parseDay(w.start);
    const prev = i ? parseDay(s.weeks[i - 1].start) : null;
    if (!prev || prev.getMonth() !== d.getMonth()) {
      if (i === 0 && d < parseDay(s.start)) return;
      xTicks.push({ index: i, label: monthLabel(d, s) });
    }
  });
  const container = document.getElementById('weeksChart');
  // Thin out month labels on narrow screens
  const every = container.clientWidth < 520 ? 3 : 1;
  stackedColumns(container, items, s, {
    height: 240, xTicks: xTicks.filter((_, i) => i % every === 0),
    label: 'Earnings per week, stacked by stream, with weekly targets (table below)',
  });

  // table view
  let cum = 0;
  const rows = s.weeks.map(w => {
    cum += w.earned;
    const diff = w.earned - w.target;
    return h('tr', {},
      h('td', {}, drill(dayLabel(w.start, { month: 'short', day: 'numeric' }), { start: w.start < s.start ? s.start : w.start, end: isoAdd(w.start, 6) < s.date ? isoAdd(w.start, 6) : s.date })),
      h('td', { class: 'num' }, usd(w.earned)),
      h('td', { class: 'num' }, usd(w.target)),
      h('td', { class: 'num' }, (diff >= 0 ? '+' : '') + usd(diff)),
      h('td', { class: 'num' }, usd(cum)));
  }).reverse();
  document.getElementById('weeksTable').replaceChildren(h('div', { class: 'inc-table-scroll' }, h('table', { class: 'inc-table' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Week of'), h('th', { class: 'num' }, 'Earned'), h('th', { class: 'num' }, 'Target'), h('th', { class: 'num' }, '+/−'), h('th', { class: 'num' }, 'Total so far'))),
    h('tbody', {}, ...rows))));
}

// ── Cumulative vs pace ────────────────────────────────────────
const isoOf = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);

// Month starts inside the period: [{index (days from start), date}]
function monthMarks(s) {
  const start = parseDay(s.start), end = parseDay(s.end);
  const marks = [];
  for (let d = new Date(start.getFullYear(), start.getMonth(), 1); d <= end; d = new Date(d.getFullYear(), d.getMonth() + 1, 1)) {
    const at = d < start ? start : d;
    marks.push({ index: Math.round((at - start) / DAY_MS), date: d });
  }
  return marks;
}
const monthLabel = (d, s) => (parseDay(s.start).getFullYear() !== parseDay(s.end).getFullYear() && d.getMonth() === 0)
  ? `${MONTHS[0]} ’${String(d.getFullYear()).slice(2)}` : MONTHS[d.getMonth()];

function renderCumulative(s) {
  const container = document.getElementById('cumChart');
  const width = Math.max(container.clientWidth, 280);
  const height = 300;
  const m = { top: 16, right: 64, bottom: 26, left: 52 };
  const plotW = width - m.left - m.right, plotH = height - m.top - m.bottom;

  const start = parseDay(s.start);
  const pace = s.pace;  // expected cumulative at the end of every day of the period
  const n = pace.length;
  const daily = s.daily;
  const ticks = niceTicks(Math.max(s.target, s.ytd));
  const yMax = ticks[ticks.length - 1];
  const x = i => m.left + (n > 1 ? i / (n - 1) : 0) * plotW;
  const y = v => m.top + plotH - (v / yMax) * plotH;

  const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img',
    'aria-label': `Cumulative earnings ${usd(s.ytd)} versus pace ${usd(s.expected_to_date)} to date, toward ${usd(s.target)}` });
  for (const t of ticks) {
    svg.append(el('line', { x1: m.left, x2: m.left + plotW, y1: y(t), y2: y(t), stroke: t === 0 ? 'var(--axis)' : 'var(--grid)', 'stroke-width': 1 }));
    svg.append(el('text', { x: m.left - 8, y: y(t) + 4, 'text-anchor': 'end', class: 'axis-text' }, usdCompact(t)));
  }
  monthMarks(s).forEach((mk, k) => {
    if (width < 520 && k % 3) return;
    svg.append(el('text', { x: x(mk.index), y: height - 8, 'text-anchor': k === 0 ? 'start' : 'middle', class: 'axis-text' }, monthLabel(mk.date, s)));
  });

  // pace line across the whole period (flat across weekends and days off)
  const paceD = pace.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
  svg.append(el('path', { d: paceD, fill: 'none', stroke: 'var(--pace-ink)', 'stroke-width': 1.5, 'stroke-linejoin': 'round', opacity: 0.8 }));

  if (daily.length) {
    const lineD = daily.map((d, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(d.cumulative).toFixed(1)}`).join('');
    const last = daily.length - 1;
    svg.append(el('path', { d: `${lineD}L${x(last).toFixed(1)},${y(0)}L${x(0)},${y(0)}Z`, fill: 'var(--series-1)', opacity: 0.1 }));
    svg.append(el('path', { d: lineD, fill: 'none', stroke: 'var(--series-1)', 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
    svg.append(el('circle', { cx: x(last), cy: y(daily[last].cumulative), r: 5, fill: 'var(--series-1)', stroke: 'var(--chart-surface)', 'stroke-width': 2 }));
    const labelX = Math.min(x(last) + 9, width - 4);
    svg.append(el('text', { x: labelX, y: y(daily[last].cumulative) - 8, class: 'value-text', 'text-anchor': labelX > width - 60 ? 'end' : 'start' }, usdCompact(s.ytd)));
  }
  const lastCum = daily.length ? daily[daily.length - 1].cumulative : 0;
  const labelsCollide = daily.length && Math.abs(y(lastCum) - y(s.target)) < 16 && x(daily.length - 1) > width - m.right - 70;
  if (!labelsCollide) svg.append(el('text', { x: x(n - 1) + 6, y: y(s.target) + 4, class: 'axis-text' }, usdCompact(s.target)));

  // crosshair
  const cross = el('line', { y1: m.top, y2: m.top + plotH, stroke: 'var(--ink-2)', 'stroke-width': 1, opacity: 0 });
  const dot = el('circle', { r: 4, fill: 'var(--series-1)', stroke: 'var(--chart-surface)', 'stroke-width': 2, opacity: 0 });
  svg.append(cross, dot);
  const overlay = el('rect', { class: 'mark-hit', x: m.left, y: m.top, width: plotW, height: plotH });
  overlay.addEventListener('pointermove', (e) => {
    const box = svg.getBoundingClientRect();
    const px = (e.clientX - box.left) * (width / box.width);
    const i = Math.max(0, Math.min(n - 1, Math.round(((px - m.left) / plotW) * (n - 1))));
    const date = addDays(start, i);
    cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('opacity', 0.6);
    const title = date.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
    const rows = [];
    if (i < daily.length) {
      const d = daily[i];
      dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(d.cumulative)); dot.setAttribute('opacity', 1);
      const diff = d.cumulative - pace[i];
      rows.push({ value: usd(d.cumulative), label: 'Earned to date', color: 'var(--series-1)' });
      rows.push({ value: usd(pace[i]), label: 'Pace', color: 'var(--pace-ink)' });
      rows.push({ value: (diff >= 0 ? '+' : '') + usd(diff), label: diff >= 0 ? 'Ahead' : 'Behind' });
      if (d.total) rows.push({ value: usd(d.total, true), label: 'Earned that day' });
    } else {
      dot.setAttribute('opacity', 0);
      rows.push({ value: usd(pace[i]), label: 'Pace calls for', color: 'var(--pace-ink)' });
    }
    const off = s.days_off[isoOf(date)];
    if (off) rows.push({ value: 'Day off', label: off });
    showTip(e, title, rows);
  });
  overlay.addEventListener('pointerleave', () => { hideTip(); cross.setAttribute('opacity', 0); dot.setAttribute('opacity', 0); });
  overlay.addEventListener('click', (e) => {
    const box = svg.getBoundingClientRect();
    const i = Math.round((((e.clientX - box.left) * (width / box.width)) - m.left) / plotW * (n - 1));
    if (i >= 0 && i < daily.length) openRecords({ start: daily[i].date, end: daily[i].date });
  });
  overlay.style.cursor = 'pointer';
  svg.append(overlay);
  container.replaceChildren(svg);
}

// ── Calendar heatmap ──────────────────────────────────────────
// Sequential single hue (blue), dark→light = less→more, binned by each day's
// earnings relative to the daily workday target. Zero is the empty cell; days
// off carry a small dot so they read as "not expected" rather than "missed".
const HEAT_BINS = [
  { max: 0.25, color: 'var(--heat-1)', label: 'under 25% of a workday target' },
  { max: 0.5, color: 'var(--heat-2)', label: '25–50%' },
  { max: 1, color: 'var(--heat-3)', label: '50–100%' },
  { max: 1.5, color: 'var(--heat-4)', label: '100–150%' },
  { max: Infinity, color: 'var(--heat-5)', label: 'over 150%' },
];
function heatColor(total, perWorkday) {
  if (!total) return 'var(--heat-0)';
  const ratio = perWorkday ? total / perWorkday : 1;
  return HEAT_BINS.find(b => ratio <= b.max).color;
}

function renderHeat(s) {
  const container = document.getElementById('heatChart');
  const start = parseDay(s.start), end = parseDay(s.end);
  const firstMonday = addDays(start, -((start.getDay() + 6) % 7));
  const weeks = Math.ceil((Math.round((end - firstMonday) / DAY_MS) + 1) / 7);
  const left = 30, top = 18, gap = 3;
  // Fill the card's width; below ~10px cells the calendar scrolls sideways instead.
  const cell = Math.max(10, Math.min(18, Math.floor((container.clientWidth - left) / weeks) - gap));
  const step = cell + gap;
  const width = left + weeks * step, height = top + 7 * step;
  const byDate = Object.fromEntries(s.daily.map(d => [d.date, d]));

  const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, height, style: `width:${width}px;min-width:${width}px`, role: 'img',
    'aria-label': 'Calendar of daily earnings over the goal period (monthly table below)' });
  ['Mon', '', 'Wed', '', 'Fri', '', ''].forEach((t, r) => t && svg.append(el('text', { x: 0, y: top + r * step + cell - 2, class: 'axis-text' }, t)));
  let lastMonth = null;
  for (let w = 0; w < weeks; w++) {
    for (let r = 0; r < 7; r++) {
      const date = addDays(firstMonday, w * 7 + r);
      if (date < start || date > end) continue;
      const key = `${date.getFullYear()}-${date.getMonth()}`;
      if (key !== lastMonth && (date.getDate() <= 7 || date.getTime() === start.getTime())) {
        lastMonth = key;
        svg.append(el('text', { x: left + w * step, y: 11, class: 'axis-text' }, monthLabel(date, s)));
      }
      const iso = isoOf(date);
      const d = byDate[iso];
      const off = s.days_off[iso];
      const future = iso > s.date;
      const cx = left + w * step, cy = top + r * step;
      svg.append(el('rect', { x: cx, y: cy, width: cell, height: cell, rx: 2,
        fill: future ? 'transparent' : heatColor(d?.total || 0, s.per_workday),
        stroke: future ? 'var(--grid)' : (iso === s.date ? 'var(--ink)' : 'none'), 'stroke-width': iso === s.date ? 1.5 : 1 }));
      if (off) svg.append(el('circle', { cx: cx + cell / 2, cy: cy + cell / 2, r: Math.max(1.5, cell / 7), fill: 'var(--ink-2)' }));
      const rows = [];
      if (off) rows.push({ value: 'Day off', label: off });
      if (!future) {
        rows.push({ value: usd(d?.total || 0, true), label: 'Earned' });
        if (d) rows.push(...streamRows(d.by_stream, s));
      }
      if (!off && isWorkday(date)) rows.push({ value: usd(s.per_workday), label: 'Daily target', color: 'var(--pace-ink)' });
      const hit = el('rect', { class: 'mark-hit', x: cx - gap / 2, y: cy - gap / 2, width: step, height: step });
      const title = date.toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric', year: 'numeric' });
      hit.addEventListener('pointermove', (e) => showTip(e, title, rows));
      hit.addEventListener('pointerleave', hideTip);
      if (!future) {
        hit.style.cursor = 'pointer';
        hit.addEventListener('click', () => openRecords({ start: iso, end: iso }));
      }
      svg.append(hit);
    }
  }
  container.replaceChildren(svg);
  if (!renderHeat.scrolled) {
    // Bring today into view on narrow screens.
    const todayX = left + Math.floor(Math.round((parseDay(s.date) - firstMonday) / DAY_MS) / 7) * step;
    container.scrollLeft = Math.max(0, todayX - container.clientWidth / 2);
    renderHeat.scrolled = true;
  }

  const scale = document.getElementById('heatScale');
  scale.replaceChildren('Less ', h('i', { style: 'background:var(--heat-0)', title: 'Nothing' }),
    ...HEAT_BINS.map(b => h('i', { style: `background:${b.color}`, title: b.label })), ' More',
    h('span', { class: 'inc-key', style: 'margin-left:0.75rem' }, h('span', { style: 'width:6px;height:6px;border-radius:50%;background:var(--ink-2);display:inline-block' }), 'Day off'),
    h('span', { style: 'margin-left:0.75rem' }, `vs ${usd(s.per_workday)}/workday`));

  // monthly table view
  document.getElementById('monthsTable').replaceChildren(h('div', { class: 'inc-table-scroll' }, h('table', { class: 'inc-table' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Month'), h('th', { class: 'num' }, 'Earned'), h('th', { class: 'num' }, 'Target'), h('th', { class: 'num' }, 'Days with income'))),
    h('tbody', {}, ...s.months.map(r => h('tr', {},
      h('td', {}, drill(parseDay(r.start).toLocaleDateString(undefined, { month: 'long', year: 'numeric' }), {
        start: r.start < s.start ? s.start : r.start,
        end: (() => { const e = isoOf(addDays(new Date(parseDay(r.start).getFullYear(), parseDay(r.start).getMonth() + 1, 1), -1)); return e < s.date ? e : s.date; })(),
      })),
      h('td', { class: 'num' }, usd(r.earned)), h('td', { class: 'num' }, usd(r.target)), h('td', { class: 'num' }, r.days_with_income)))))));
}

// ── Streams ───────────────────────────────────────────────────
function timeAgo(iso) {
  if (!iso) return 'never';
  const mins = Math.floor((Date.now() - new Date(iso)) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  if (mins < 1440) return `${Math.floor(mins / 60)}h ago`;
  return `${Math.floor(mins / 1440)}d ago`;
}

function renderStreams(s) {
  const share = document.getElementById('streamShare');
  const total = s.streams.reduce((a, st) => a + Math.max(0, st.ytd), 0);
  share.replaceChildren();
  if (total > 0) {
    const bar = h('div', { class: 'inc-share', role: 'img', 'aria-label': s.streams.map(st => `${st.name} ${usd(st.ytd)} (${Math.round(st.ytd / total * 100)}%)`).join(', ') });
    for (const st of s.streams.filter(st => st.ytd > 0)) {
      const pct = st.ytd / total * 100;
      const part = h('div', { class: 'inc-share-part', style: `flex:${st.ytd} 1 0;background:${st.color}` });
      // print the share only if it fits (≈ 46px for "100%")
      if (pct >= 8) part.textContent = `${Math.round(pct)}%`;
      part.addEventListener('pointermove', (e) => showTip(e, st.name, [{ value: usd(st.ytd), label: `${pct.toFixed(1)}% of income` }]));
      part.addEventListener('pointerleave', hideTip);
      bar.append(part);
    }
    share.append(bar);
  }

  const rows = s.streams.map(st => {
    let status;
    if (st.last_error) status = h('span', { class: 'inc-warn', title: st.last_error }, '⚠ Sync failed');
    else if (st.missing_rate) status = h('span', { class: 'inc-warn' }, '⚠ No rate set');
    else if (st.kind === 'manual') status = 'Manual';
    else status = `Synced ${timeAgo(st.last_synced_at)}`;
    return h('tr', {},
      h('td', {}, h('span', { class: 'inc-key' }, h('span', { class: 'inc-key-swatch', style: `background:${st.color}` }), st.name)),
      h('td', { class: 'num' }, drill(usd(st.ytd), { start: s.start, end: s.date, streamId: st.id, title: `since ${dayLabel(s.start, { month: 'short', day: 'numeric', year: 'numeric' })}` })),
      h('td', { class: 'num' }, st.unit === 'hours' ? hrs(st.ytd_units) : '—'),
      h('td', { class: 'num' }, drill(usd(st.week), { start: s.week.start, end: isoAdd(s.week.start, 6), streamId: st.id })),
      h('td', { class: 'num' }, drill(usd(st.today), { start: s.date, end: s.date, streamId: st.id, title: 'today' })),
      h('td', { class: 'num' }, st.unit === 'hours' ? (st.current_rate != null ? `${usd(st.current_rate, st.current_rate % 1 !== 0)}/h` : '—') : '—'),
      h('td', {}, status));
  });
  document.getElementById('streamTable').replaceChildren(h('div', { class: 'inc-table-scroll' }, h('table', { class: 'inc-table' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Stream'), h('th', { class: 'num' }, 'So far'), h('th', { class: 'num' }, 'Hours'),
      h('th', { class: 'num' }, 'This week'), h('th', { class: 'num' }, 'Today'), h('th', { class: 'num' }, 'Rate'), h('th', {}, 'Status'))),
    h('tbody', {}, ...rows))));
}

// ── Drill-down: the records behind a total ────────────────────
const isoAdd = (iso, n) => isoOf(addDays(parseDay(iso), n));
const rangeLabel = (a, b) => a === b
  ? dayLabel(a, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
  : `${dayLabel(a, { month: 'short', day: 'numeric' })} – ${dayLabel(b, { month: 'short', day: 'numeric', year: 'numeric' })}`;

// A button that opens the drill-down; looks like the text it wraps.
function drill(content, opts) {
  const b = h('button', { type: 'button', class: 'inc-link', title: 'See the records behind this' });
  b.append(content);
  b.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); openRecords(opts); });
  return b;
}

function closeRecords() {
  document.getElementById('recordsModal')?.remove();
  document.removeEventListener('keydown', recordsEsc);
}
function recordsEsc(e) { if (e.key === 'Escape') closeRecords(); }

async function openRecords({ start, end, streamId = null, title }) {
  closeRecords();
  hideTip();
  const s = state.summary;
  const stream = streamId != null ? s.streams.find(st => st.id === streamId) : null;
  const heading = `${stream ? stream.name : 'All income'} · ${title || rangeLabel(start, end)}`;
  const body = h('div', { class: 'rec-body' }, h('p', { class: 'inc-note' }, 'Loading records from the source…'));
  const closeBtn = h('button', { type: 'button', class: 'btn ghost sm', 'aria-label': 'Close' }, '✕');
  const dialog = h('div', { class: 'rec-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': heading },
    h('div', { class: 'rec-head' }, h('h2', {}, heading), closeBtn), body);
  const overlay = h('div', { class: 'rec-overlay', id: 'recordsModal' }, dialog);
  overlay.addEventListener('click', (e) => { if (e.target === overlay) closeRecords(); });
  closeBtn.addEventListener('click', closeRecords);
  document.addEventListener('keydown', recordsEsc);
  document.body.append(overlay);
  closeBtn.focus();

  try {
    const res = await api.incomeRecords(start, end, streamId);
    body.replaceChildren(...res.streams.map(renderRecordSection));
    if (!res.streams.length) body.append(h('p', { class: 'inc-note' }, 'No active income streams.'));
  } catch (e) {
    body.replaceChildren(h('p', { class: 'inc-warn' }, `Couldn't load records: ${e.message}`));
  }
}

function fmtUnits(st, units) {
  return st.unit === 'hours' ? hrs(units) : usd(units, true);
}

// Start / Stop / Span cells. Span is flagged when it disagrees with the hours
// logged by more than 6 minutes — worth a look when reviewing timesheets.
const clock = (iso) => iso ? iso.slice(11, 16) : '';
function timeCells(st, r) {
  const startCell = h('td', { class: 'num' }, r.start ? clock(r.start) : '—');
  let stopText = '—';
  if (r.end) stopText = clock(r.end) + (r.start && r.end.slice(0, 10) !== r.start.slice(0, 10) ? ' +1d' : '');
  else if (r.open) stopText = st.kind === 'gpi' ? 'still clocked in' : 'running';
  const stopCell = h('td', { class: 'num' }, stopText);
  let spanCell = h('td', { class: 'num' }, '');
  if (r.start && r.end) {
    const span = (new Date(r.end) - new Date(r.start)) / 3600000;
    const off = st.unit === 'hours' && Math.abs(span - r.units) > 0.1;
    spanCell = h('td', { class: `num${off ? ' inc-warn' : ''}`, title: off ? `Logged ${hrs(r.units)} but start→stop spans ${hrs(span)}` : '' },
      `${off ? '⚠ ' : ''}${hrs(span)}`);
  }
  return [startCell, stopCell, spanCell];
}

function renderRecordSection(st) {
  const section = h('section', { class: 'rec-section' });
  const head = h('div', { class: 'rec-section-head' },
    h('span', { class: 'inc-key' }, h('span', { class: 'inc-key-swatch', style: `background:${st.color}` }), h('strong', {}, st.name)),
    h('span', { class: 'rec-total' }, usd(st.total_amount, true)),
    h('span', { class: 'inc-note', style: 'margin:0' },
      `${st.unit === 'hours' ? hrs(st.total_units) + ' · ' : ''}${st.records.length}${st.truncated ? '+' : ''} record${st.records.length === 1 ? '' : 's'}`));
  section.append(head);
  if (st.source) section.append(h('div', { class: 'inc-note rec-source' }, `Source: ${st.source}`));
  if (st.error) {
    section.append(h('p', { class: 'inc-warn' }, `⚠ Couldn't load records: ${st.error}`));
    return section;
  }
  if (Math.abs(st.total_units - st.synced_units) > 0.005) {
    section.append(h('p', { class: 'inc-warn rec-callout' },
      `⚠ The dashboard has ${fmtUnits(st, st.synced_units)} for this range, but the source now has ${fmtUnits(st, st.total_units)}. ` +
      'Use “Sync now” to update the dashboard.'));
  }
  if (st.truncated) section.append(h('p', { class: 'inc-note' }, 'Showing the newest 2,000 records; pick a shorter range to see all.'));
  if (!st.records.length) { section.append(h('p', { class: 'inc-note' }, 'No records in this range.')); return section; }
  if (st.has_times) {
    const mismatched = st.records.filter(r => r.start && r.end && st.unit === 'hours'
      && Math.abs((new Date(r.end) - new Date(r.start)) / 3600000 - r.units) > 0.1).length;
    if (mismatched) section.append(h('p', { class: 'inc-note' }, `⚠ ${mismatched} record${mismatched === 1 ? '' : 's'} where the hours logged differ from start→stop.`));
  }

  // Group-by summary: makes it quick to spot records that shouldn't count
  // (another employee's timesheets, an internal project, …).
  const groupable = st.columns.filter(c => c.key !== 'name');
  const summary = h('div', { class: 'rec-groups' });
  if (groupable.length) {
    const select = h('select', { class: 'rec-group-select', 'aria-label': 'Group totals by' },
      h('option', { value: '' }, 'No grouping'),
      ...groupable.map(c => h('option', { value: c.key }, `Totals by ${c.label}`)));
    const renderGroups = () => {
      const key = select.value;
      summary.replaceChildren();
      if (!key) return;
      const groups = new Map();
      for (const r of st.records) {
        const k = String(r.details[key] || '—');
        const g = groups.get(k) || { units: 0, amount: 0, n: 0 };
        g.units += r.units; g.amount += r.amount || 0; g.n += 1;
        groups.set(k, g);
      }
      const rows = [...groups.entries()].sort((a, b) => b[1].amount - a[1].amount);
      summary.append(h('table', { class: 'inc-table rec-table' },
        h('thead', {}, h('tr', {}, h('th', {}, select.selectedOptions[0].textContent.replace('Totals by ', '')),
          h('th', { class: 'num' }, st.value_label || 'Units'), h('th', { class: 'num' }, 'Amount'), h('th', { class: 'num' }, 'Records'))),
        h('tbody', {}, ...rows.map(([k, g]) => h('tr', {}, h('td', {}, k),
          h('td', { class: 'num' }, fmtUnits(st, g.units)), h('td', { class: 'num' }, usd(g.amount, true)), h('td', { class: 'num' }, g.n))))));
    };
    select.addEventListener('change', renderGroups);
    section.append(h('div', { class: 'rec-tools' }, select));
    // Default to the column most likely to reveal extra records.
    const preferred = ['employee_id', 'user_id', 'project_id'].find(k => groupable.some(c => c.key === k));
    if (preferred && st.kind === 'odoo') { select.value = preferred; renderGroups(); }
  }
  section.append(summary);

  const cols = st.columns;
  const times = st.has_times;
  const table = h('table', { class: 'inc-table rec-table' },
    h('thead', {}, h('tr', {},
      h('th', {}, 'Date'),
      ...(times ? [h('th', {}, 'Start'), h('th', {}, 'Stop'), h('th', { class: 'num', title: 'Stop minus start' }, 'Span')] : []),
      h('th', { class: 'num' }, st.value_label || 'Units'),
      st.unit === 'hours' ? h('th', { class: 'num' }, 'Rate') : null,
      h('th', { class: 'num' }, 'Amount'),
      ...cols.map(c => h('th', {}, c.label)),
      h('th', {}))),
    h('tbody', {}, ...st.records.map(r => h('tr', {},
      h('td', { style: 'white-space:nowrap' }, dayLabel(r.day, { weekday: 'short', month: 'short', day: 'numeric' })),
      ...(times ? timeCells(st, r) : []),
      h('td', { class: 'num' }, st.unit === 'hours' ? hrs(r.units) : usd(r.units, true)),
      st.unit === 'hours' ? h('td', { class: 'num' }, r.rate != null ? `${usd(r.rate, r.rate % 1 !== 0)}/h` : h('span', { class: 'inc-warn' }, 'no rate')) : null,
      h('td', { class: 'num' }, r.amount != null ? usd(r.amount, true) : '—'),
      ...cols.map(c => h('td', { class: 'rec-detail' }, String(r.details[c.key] ?? ''))),
      h('td', {}, r.url ? h('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer', class: 'rec-open', title: 'Open in Odoo' }, '↗') : '')))));
  section.append(h('div', { class: 'inc-table-scroll' }, table));
  return section;
}

// ── Page ──────────────────────────────────────────────────────
function renderSetup(s) {
  const setup = document.getElementById('incSetup');
  const body = document.getElementById('incBody');
  const needGoal = !s.has_goal, needStreams = !s.streams.length;
  setup.hidden = !(needGoal || needStreams);
  body.hidden = needGoal || needStreams;
  if (setup.hidden) return;
  setup.replaceChildren(
    h('h2', {}, needGoal ? 'Set your income goal' : 'Add where your income comes from'),
    h('p', {}, needGoal
      ? 'Pick a yearly number, then connect your income streams (GPI hours, Odoo timesheets, commissions).'
      : 'Connect GPI hours, Odoo timesheets or commissions, or log income by hand.'),
    h('a', { href: '/income-settings', class: 'btn amber' }, needGoal ? 'Set target' : 'Add income streams'));
}

function render() {
  const s = state.summary;
  document.getElementById('incYear').textContent = s.period ? s.period.name : '';
  document.getElementById('heroLabel').textContent = `Earned since ${dayLabel(s.start, { month: 'short', day: 'numeric', year: 'numeric' })}`;
  const range = `${dayLabel(s.start, { month: 'short', day: 'numeric', year: 'numeric' })} – ${dayLabel(s.end, { month: 'short', day: 'numeric', year: 'numeric' })}`;
  document.getElementById('incSubtitle').textContent = s.has_goal
    ? `${range} · target ${usd(s.target)} · ${usd(s.per_workday)} per workday · ${usd(s.per_workday * 5)} per full week`
    : 'No income goal set yet';
  renderSetup(s);
  if (document.getElementById('incBody').hidden) return;
  legendInto(document.querySelector('#weekChart').closest('section').querySelector('[data-legend]'), s.streams, true);
  legendInto(document.querySelector('[data-legend-target]'), s.streams, true);
  renderHero(s);
  renderTiles(s);
  renderWeek(s);
  renderCumulative(s);
  renderWeeks(s);
  renderHeat(s);
  renderStreams(s);
}

async function load() {
  const body = document.getElementById('incBody');
  body.classList.add('inc-stale');
  try {
    state.summary = await api.incomeSummary(state.periodId);
    if (!state.periodId && state.summary.period) document.getElementById('periodSelect').value = state.summary.period.id;
    render();
  } catch (e) {
    showToast(`Couldn't load income: ${e.message}`, 'error');
  } finally {
    body.classList.remove('inc-stale');
  }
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

async function initPeriods() {
  const select = document.getElementById('periodSelect');
  let periods = [];
  try { periods = await api.incomePeriods(); } catch (_) { /* ignore */ }
  select.hidden = periods.length < 2;
  select.replaceChildren(...periods.map(p => h('option', { value: p.id }, p.name)));
  select.addEventListener('change', () => { state.periodId = +select.value; renderHeat.scrolled = false; load(); });
}

async function init() {
  await initPeriods();
  await Promise.all([load(), loadSidebar()]);

  document.getElementById('syncBtn').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true; btn.textContent = '↻ Syncing…';
    try {
      const { synced } = await api.syncIncome();
      const failed = Object.values(synced).filter(ok => !ok).length;
      showToast(failed ? `${failed} stream(s) failed to sync — see Status below.` : 'Income synced.', failed ? 'error' : 'success');
      await load();
    } catch (err) { showToast(`Sync failed: ${err.message}`, 'error'); }
    finally { btn.disabled = false; btn.textContent = '↻ Sync now'; }
  });

  let resizeTimer;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => state.summary && render(), 150);
  });

  // Server pushes after each background sync; also refresh every 5 minutes so
  // "today" moves along with open GPI punches.
  setupSSE(() => load(), 'income_update');
  setInterval(load, 5 * 60 * 1000);
}

init();
