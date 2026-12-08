/* ─── Streaks ────────────────────────────────────────────────────
   Recurring targets ("run 2 times every day") from /streaks/goals. The server
   does the streak math in the QuestLog time zone; this page renders a card per
   goal (flame + progress ring, a +1 stepper, a countdown to the end of the
   period and a calendar) and celebrates with confetti when a log completes a
   period. Clicking a calendar day logs against that day instead of today. */

const SVGNS = 'http://www.w3.org/2000/svg';
const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const state = { goals: [], selected: {}, busy: new Set(), quietUntil: 0 };

// ── Helpers ───────────────────────────────────────────────────
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'style') node.style.cssText = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) if (c != null && c !== false) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}
function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}
const num = (v) => (+v).toLocaleString(undefined, { maximumFractionDigits: 2 });
const parseDay = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const isoOf = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const addDays = (s, n) => { const d = parseDay(s); d.setDate(d.getDate() + n); return isoOf(d); };
const dayLabel = (s, opts = { weekday: 'short', month: 'short', day: 'numeric' }) => parseDay(s).toLocaleDateString(undefined, opts);
const unitOf = (g) => (g.unit ? ` ${g.unit}` : '');
const hit = (g, amount) => amount >= g.target - 1e-9;
const streakLabel = (g, n) => `${n}-${g.period === 'week' ? 'week' : 'day'} streak`;

function timeLeft(iso) {
  const ms = new Date(iso) - Date.now();
  if (ms <= 0) return 'no time';
  const mins = Math.floor(ms / 60000);
  const d = Math.floor(mins / 1440), hh = Math.floor((mins % 1440) / 60), mm = mins % 60;
  if (d) return `${d}d ${hh}h`;
  if (hh) return `${hh}h ${mm}m`;
  return `${mm}m`;
}

// Flame size and color grow with the streak.
function tier(streak) {
  if (streak <= 0) return 0;
  if (streak < 7) return 1;
  if (streak < 30) return 2;
  if (streak < 100) return 3;
  return 4;
}

// ── Confetti ──────────────────────────────────────────────────
const confetti = (() => {
  const canvas = document.getElementById('confetti');
  const ctx = canvas.getContext('2d');
  const COLORS = ['#ff4d4d', '#ff9f1c', '#ffd23f', '#3cc47a', '#4f8ef7', '#9b5de5', '#f15bb5', '#ffffff'];
  let parts = [];
  let running = false;

  function resize() {
    const dpr = window.devicePixelRatio || 1;
    canvas.width = innerWidth * dpr;
    canvas.height = innerHeight * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function burst(x, y, count = 120, spread = Math.PI * 2, angle = -Math.PI / 2, power = 11) {
    if (reduceMotion) count = Math.min(count, 25);
    for (let i = 0; i < count; i++) {
      const a = angle + (Math.random() - 0.5) * spread;
      const v = power * (0.45 + Math.random() * 0.75);
      parts.push({
        x, y,
        vx: Math.cos(a) * v,
        vy: Math.sin(a) * v,
        rot: Math.random() * Math.PI,
        vr: (Math.random() - 0.5) * 0.35,
        w: 6 + Math.random() * 6,
        h: 4 + Math.random() * 5,
        color: COLORS[(Math.random() * COLORS.length) | 0],
        round: Math.random() < 0.3,
        life: 0,
        ttl: 140 + Math.random() * 80,
      });
    }
    if (!running) { running = true; resize(); requestAnimationFrame(tick); }
  }

  function tick() {
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    parts = parts.filter(p => p.life < p.ttl && p.y < innerHeight + 40);
    for (const p of parts) {
      p.life++;
      p.vy += 0.28;
      p.vx *= 0.985;
      p.vy *= 0.985;
      p.x += p.vx;
      p.y += p.vy;
      p.rot += p.vr;
      ctx.save();
      ctx.globalAlpha = Math.max(0, 1 - Math.max(0, p.life - p.ttl * 0.7) / (p.ttl * 0.3));
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rot);
      ctx.fillStyle = p.color;
      if (p.round) { ctx.beginPath(); ctx.arc(0, 0, p.h / 2, 0, Math.PI * 2); ctx.fill(); }
      else ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h * Math.abs(Math.cos(p.life / 6)));
      ctx.restore();
    }
    if (parts.length) requestAnimationFrame(tick);
    else { running = false; ctx.clearRect(0, 0, innerWidth, innerHeight); }
  }

  // Cannons from both bottom corners plus a burst at the origin.
  function big(x, y) {
    burst(x, y, 140);
    setTimeout(() => {
      burst(0, innerHeight, 120, Math.PI / 3, -Math.PI / 3, 22);
      burst(innerWidth, innerHeight, 120, Math.PI / 3, (-2 * Math.PI) / 3, 22);
    }, 250);
    setTimeout(() => burst(innerWidth / 2, innerHeight * 0.35, 160, Math.PI * 2, 0, 14), 700);
  }

  window.addEventListener('resize', () => running && resize());
  return { burst, big };
})();

function milestoneBanner(g, n) {
  const banner = h('div', { class: 'stk-banner', role: 'status' },
    h('div', { class: 'stk-banner-icon' }, '🏆'),
    h('div', { class: 'stk-banner-title' }, streakLabel(g, n).toUpperCase()),
    h('div', { class: 'stk-banner-sub' }, `${g.icon || '🔥'} ${g.title}`));
  document.body.append(banner);
  setTimeout(() => banner.classList.add('out'), 2600);
  setTimeout(() => banner.remove(), 3200);
}

function celebrate(g, result, originEl) {
  const c = result.celebrate;
  if (!c || !c.period_hit) return;
  const card = document.querySelector(`.stk-card[data-id="${g.id}"]`);
  const target = card?.querySelector('.stk-plus') || originEl;
  const r = (target || document.body).getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  if (card) {
    card.classList.add('celebrating');
    setTimeout(() => card.classList.remove('celebrating'), 1600);
  }
  const freeze = c.freeze_earned ? ' · ❄️ Streak freeze earned!' : '';
  if (c.milestone) {
    confetti.big(x, y);
    milestoneBanner(g, c.milestone);
    if (freeze) showToast(freeze.slice(3), 'success');
  } else {
    confetti.burst(x, y);
    const msg = g.streak > 1 ? `🔥 ${streakLabel(g, g.streak)}!` : `✅ ${g.title} done${g.period === 'week' ? ' this week' : ' for today'}!`;
    showToast(msg + freeze, 'success');
  }
  if (c.freeze_earned && card) {
    const chip = card.querySelector('.stk-freeze-chip');
    chip?.classList.add('earned');
  }
}

// ── Actions ───────────────────────────────────────────────────
async function mutate(g, fn, originEl) {
  if (state.busy.has(g.id)) return;
  state.busy.add(g.id);
  state.quietUntil = Date.now() + 2500;
  try {
    const result = await fn();
    state.goals = state.goals.map(x => (x.id === g.id ? result : x));
    render();
    celebrate(result, result, originEl);
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    state.busy.delete(g.id);
  }
}

const logAmount = (g, amount, day, el) =>
  mutate(g, () => api.request(`/streaks/goals/${g.id}/log`, { method: 'POST', body: JSON.stringify({ amount, day }) }), el);
const setAmount = (g, day, amount, el) =>
  mutate(g, () => api.request(`/streaks/goals/${g.id}/days/${day}`, { method: 'PUT', body: JSON.stringify({ amount }) }), el);

// ── Card ──────────────────────────────────────────────────────
function ring(g) {
  const pct = Math.min(1, g.period_amount / g.target);
  const R = 52, C = 2 * Math.PI * R;
  const s = svg('svg', { viewBox: '0 0 120 120', class: 'stk-ring', 'aria-hidden': 'true' });
  s.append(svg('circle', { cx: 60, cy: 60, r: R, class: 'stk-ring-track' }));
  if (pct > 0) s.append(svg('circle', {
    cx: 60, cy: 60, r: R, class: `stk-ring-fill ${hit(g, g.period_amount) ? 'full' : ''}`,
    'stroke-dasharray': `${C * pct} ${C}`, transform: 'rotate(-90 60 60)',
  }));
  return s;
}

function flame(g) {
  const t = tier(g.streak);
  return h('div', { class: `stk-flame-wrap tier-${t} ${g.status}` },
    ring(g),
    h('div', { class: 'stk-flame', 'aria-hidden': 'true' },
      t ? h('span', { class: 'stk-fire' }, '🔥') : h('span', { class: 'stk-ember' }, g.icon || '🔥'),
      t >= 2 ? h('span', { class: 'stk-spark s1' }, '✦') : null,
      t >= 3 ? h('span', { class: 'stk-spark s2' }, '✦') : null,
      t >= 4 ? h('span', { class: 'stk-spark s3' }, '✦') : null),
    h('div', { class: 'stk-count' },
      h('b', {}, g.streak),
      h('span', {}, g.period === 'week' ? (g.streak === 1 ? 'week' : 'weeks') : (g.streak === 1 ? 'day' : 'days'))));
}

function statusLine(g) {
  const left = g.target - g.period_amount;
  const noun = g.period === 'week' ? 'this week' : 'today';
  const when = h('span', { class: 'stk-countdown', 'data-ends': g.period_ends_at }, timeLeft(g.period_ends_at));
  if (g.status === 'done') {
    return h('p', { class: 'stk-status done' }, '✅ ', g.streak > 1 ? `Done ${noun} — ${streakLabel(g, g.streak)} safe` : `Done ${noun}!`);
  }
  if (g.status === 'rest') {
    return h('p', { class: 'stk-status rest' }, '😴 Rest day', g.streak ? ` — your ${streakLabel(g, g.streak)} is safe` : '', '. Logging still counts.');
  }
  if (g.status === 'at_risk') {
    return h('p', { class: 'stk-status at-risk' }, '⏳ ', when, ` left to keep your ${streakLabel(g, g.streak)} — ${num(left)} to go`,
      g.freezes_banked ? h('span', { class: 'stk-status-sub' }, ' (a ❄️ freeze will cover a miss)') : null);
  }
  return h('p', { class: 'stk-status' }, `${num(left)} to go ${noun} to ${g.best ? 'restart' : 'start'} your streak · `, when, ' left');
}

function cellClass(g, c, before) {
  if (hit(g, c.amount)) return 'hit';
  if (c.frozen) return 'frozen';
  if (c.rest) return 'rest';
  if (c.amount > 0) return 'part';
  return before ? 'void' : '';
}
const cellNote = (c) => (c.frozen ? ' — saved by a freeze ❄️' : c.rest ? ' — rest day' : '');

function calendar(g) {
  const sel = state.selected[g.id] || g.today;
  if (g.period === 'week') {
    const row = h('div', { class: 'stk-weeks', role: 'list', 'aria-label': 'Last 26 weeks' });
    for (const w of g.history) {
      const before = w.start < g.first_period;
      const cls = cellClass(g, w, before);
      row.append(h('span', {
        class: `stk-cell ${cls} ${w.start === g.period_start ? 'now' : ''}`, role: 'listitem',
        title: `Week of ${dayLabel(w.start, { month: 'short', day: 'numeric' })}: ${num(w.amount)} of ${num(g.target)}${unitOf(g)}${cellNote(w)}`,
      }));
    }
    return row;
  }
  const grid = h('div', { class: 'stk-cal', role: 'grid', 'aria-label': 'Daily history — pick a day to log it' });
  for (const d of g.history) {
    const before = d.start < g.first_period;
    const cls = cellClass(g, d, before);
    const label = `${dayLabel(d.start)}: ${num(d.amount)} of ${num(g.target)}${unitOf(g)}${cellNote(d)}`;
    grid.append(h('button', {
      type: 'button', role: 'gridcell', title: label, 'aria-label': label,
      'aria-pressed': d.start === sel ? 'true' : 'false',
      class: `stk-cell ${cls} ${d.start === g.today ? 'now' : ''}`,
      onclick: () => { state.selected[g.id] = d.start === g.today ? null : d.start; render(); },
    }));
  }
  return grid;
}

function amountEditor(g, day, amount) {
  const btn = h('button', { type: 'button', class: 'stk-amount', title: 'Set an exact amount' },
    h('b', {}, num(amount)), h('span', {}, ` / ${num(g.target)}${unitOf(g)}`));
  btn.addEventListener('click', () => {
    const input = h('input', { type: 'number', min: '0', step: 'any', value: amount, class: 'stk-amount-input', 'aria-label': 'Amount' });
    let finished = false;
    const done = (save) => {
      if (finished) return;
      finished = true;
      const v = parseFloat(input.value);
      if (save && Number.isFinite(v) && v >= 0 && v !== amount) setAmount(g, day, v, input);
      else render();
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); done(true); }
      if (e.key === 'Escape') done(false);
    });
    input.addEventListener('blur', () => done(true));
    btn.replaceWith(input);
    input.focus();
    input.select();
  });
  return btn;
}

function card(g) {
  const sel = state.selected[g.id] || g.today;
  const isToday = sel === g.today;
  const dayAmount = g.days[sel] || 0;
  const step = g.target >= 20 ? Math.max(1, Math.round(g.target / 10)) : 1;
  const busy = state.busy.has(g.id);

  const head = h('div', { class: 'stk-head' },
    h('div', {},
      h('h2', { class: 'stk-title' }, h('span', { class: 'stk-icon' }, g.icon || '🎯'), g.title),
      h('div', { class: 'stk-goal' }, `${num(g.target)}${unitOf(g)} every ${g.period}`)),
    h('button', { class: 'btn ghost sm', title: 'Edit streak', 'aria-label': `Edit ${g.title}`, onclick: () => openEditor(g) }, '✏️'));

  const stepper = h('div', { class: 'stk-stepper' },
    h('div', { class: 'stk-day-label' }, isToday ? 'Today' : dayLabel(sel),
      !isToday ? h('button', { class: 'stk-linkbtn', type: 'button', onclick: () => { state.selected[g.id] = null; render(); } }, 'back to today') : null),
    h('div', { class: 'stk-controls' },
      h('button', {
        class: 'btn secondary stk-minus', type: 'button', disabled: busy || dayAmount <= 0, 'aria-label': `Remove ${step}`,
        onclick: (e) => logAmount(g, -Math.min(step, dayAmount), sel, e.currentTarget),
      }, '−'),
      amountEditor(g, sel, dayAmount),
      h('button', {
        class: `btn amber stk-plus ${g.status === 'at_risk' && isToday ? 'urgent' : ''}`, type: 'button', disabled: busy,
        onclick: (e) => logAmount(g, step, sel, e.currentTarget),
      }, `+${num(step)}`)));

  const meta = h('div', { class: 'stk-meta' },
    h('span', {}, '🏅 Best ', h('b', {}, g.best)),
    g.next_milestone ? h('span', {}, '🏆 Next ', h('b', {}, g.next_milestone), ` (${g.next_milestone - g.streak} to go)`) : null,
    h('span', {}, '✔️ ', h('b', {}, g.total_hits), ` ${g.period === 'week' ? 'weeks' : 'days'} hit`),
    g.freezes ? h('span', {
      class: 'stk-freeze-chip',
      title: g.next_freeze_in != null
        ? `Freezes cover a missed ${g.period} automatically. Next one in ${g.next_freeze_in} ${g.period === 'week' ? 'weeks' : 'days'} hit in a row.`
        : 'Freeze bank is full. Freezes cover a missed period automatically.',
    }, '❄️ ', h('b', {}, g.freezes_banked), `/${g.freezes_max}`,
      g.next_freeze_in != null ? ` · next in ${g.next_freeze_in}` : ' · full') : null);

  const body = h('div', { class: 'stk-body' }, flame(g), h('div', { class: 'stk-side' }, statusLine(g), stepper, meta));

  const node = h('section', {
    class: `panel stk-card tier-${tier(g.streak)} ${g.status}`, 'data-id': g.id, 'aria-label': g.title,
  }, head, body, calendar(g));
  if (g.period === 'week' && g.active) {
    const picker = h('input', { type: 'date', max: g.today, value: sel, class: 'stk-date', 'aria-label': 'Day to log' });
    picker.addEventListener('change', () => { if (picker.value) { state.selected[g.id] = picker.value === g.today ? null : picker.value; render(); } });
    node.append(h('label', { class: 'stk-date-row' }, 'Log for day ', picker));
  }
  return node;
}

// ── Page ──────────────────────────────────────────────────────
function tiles(active) {
  const today = active.filter(g => g.period === 'day' && g.status !== 'rest');
  const doneToday = today.filter(g => g.status === 'done').length;
  const atRisk = active.filter(g => g.status === 'at_risk');
  const longest = active.reduce((a, g) => (!a || g.streak > a.streak ? g : a), null);
  const tile = (label, value, sub) => h('div', { class: 'panel inc-tile' },
    h('div', { class: 'inc-label' }, label), h('div', { class: 'inc-tile-value' }, value), sub ? h('div', { class: 'inc-note' }, sub) : null);
  const box = document.getElementById('stkTiles');
  box.replaceChildren(
    tile('Done today', today.length ? h('span', {}, doneToday, h('small', {}, ` / ${today.length}`)) : '—',
      today.length && doneToday === today.length ? '🎉 All daily streaks done' : null),
    tile('Hottest streak', longest && longest.streak ? h('span', {}, `🔥 ${longest.streak}`) : '—',
      longest && longest.streak ? `${longest.icon || ''} ${longest.title}`.trim() : 'Log something to light a fire'),
    tile('Needs you', atRisk.length ? h('span', { class: 'stk-risk' }, atRisk.length) : h('span', { class: 'inc-done' }, '0'),
      atRisk.length ? h('span', {}, 'Streaks end in ', h('span', { class: 'stk-countdown', 'data-ends': atRisk.map(g => g.period_ends_at).sort()[0] }, timeLeft(atRisk.map(g => g.period_ends_at).sort()[0]))) : 'Every streak is safe'));
  box.hidden = !active.length;
}

function render() {
  const active = state.goals.filter(g => g.active);
  const paused = state.goals.filter(g => !g.active);
  document.getElementById('stkEmpty').hidden = state.goals.length > 0;
  document.getElementById('stkList').replaceChildren(...active.map(card));
  document.getElementById('stkPaused').replaceChildren(...paused.map(card));
  document.getElementById('stkPausedWrap').hidden = !paused.length;
  tiles(active);
  const atRisk = active.filter(g => g.status === 'at_risk').length;
  document.getElementById('stkSubtitle').textContent = !active.length
    ? 'Daily and weekly goals that build on themselves.'
    : atRisk ? `${atRisk} streak${atRisk > 1 ? 's' : ''} still need${atRisk > 1 ? '' : 's'} you — keep the fire going.`
    : 'Everything is lit. 🔥';
}

async function load() {
  try {
    state.goals = await api.request('/streaks/goals');
    render();
  } catch (err) {
    document.getElementById('stkSubtitle').textContent = `Could not load streaks: ${err.message}`;
  }
}

// Countdowns tick; when a period ends, reload so the streak math rolls over.
setInterval(() => {
  let rolled = false;
  document.querySelectorAll('.stk-countdown').forEach(el => {
    if (new Date(el.dataset.ends) <= Date.now()) rolled = true;
    el.textContent = timeLeft(el.dataset.ends);
  });
  if (rolled) { state.selected = {}; load(); }
}, 30000);

// ── Editor ────────────────────────────────────────────────────
const ICONS = ['🏃', '🚴', '🏋️', '🧘', '🚶', '📚', '✍️', '💧', '🥗', '😴', '🎸', '🧠', '💻', '🙏'];

function openEditor(g = null) {
  let fieldSeq = 0;
  const field = (label, input) => {
    input.id = `stkf${++fieldSeq}`;
    return h('div', { class: 'field' }, h('label', { for: input.id }, label), input);
  };
  const title = h('input', { required: true, maxlength: '80', value: g?.title || '', placeholder: 'Run' });
  const icon = h('input', { maxlength: '16', value: g?.icon || '', placeholder: '🏃', class: 'stk-icon-input' });
  const target = h('input', { type: 'number', min: '0.01', step: 'any', required: true, value: g?.target ?? 1 });
  const unit = h('input', { maxlength: '30', value: g?.unit || '', placeholder: 'times, km, minutes…' });
  const period = h('select', {},
    h('option', { value: 'day', selected: g?.period !== 'week' }, 'Every day'),
    h('option', { value: 'week', selected: g?.period === 'week' }, 'Every week (Mon–Sun)'));
  const start = h('input', { type: 'date', value: g?.start_date || isoOf(new Date()) });
  const paused = h('input', { type: 'checkbox', checked: g ? !g.active : false });
  const freezes = h('input', { type: 'checkbox', checked: g ? g.freezes : true });
  const restSet = new Set(g?.rest_days || []);
  const restBoxes = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((name, i) => {
    const box = h('input', { type: 'checkbox', value: i, checked: restSet.has(i) });
    return h('label', { class: 'stk-rest-day' }, box, name);
  });
  const restRow = h('div', { class: 'field full stk-rest' },
    h('span', { class: 'stk-rest-label' }, 'Rest days (skipped without breaking the streak)'),
    h('div', { class: 'stk-rest-days' }, restBoxes));
  const syncRest = () => { restRow.hidden = period.value !== 'day'; };
  period.addEventListener('change', syncRest);
  syncRest();

  const picks = h('div', { class: 'stk-icon-picks' }, ICONS.map(i =>
    h('button', { type: 'button', class: 'stk-icon-pick', onclick: () => { icon.value = i; } }, i)));

  const close = () => overlay.remove();
  const form = h('form', { class: 'stk-form' },
    h('div', { class: 'form-grid' },
      field('Name', title),
      field('Icon', icon),
      h('div', { class: 'field full' }, picks),
      field('Target', target),
      field('Unit', unit),
      field('How often', period),
      field('Counting from', start),
      restRow),
    h('label', { class: 'stk-check' }, freezes, ' ❄️ Streak freezes — earn one every 7 days (4 weeks) in a row, up to 2; each covers one missed period automatically'),
    g ? h('label', { class: 'stk-check' }, paused, ' Paused (hide from the main list)') : null,
    h('p', { class: 'inc-note' }, 'Example: target 2, unit “runs”, every day. Logs count in your QuestLog time zone, and the streak only breaks once a period ends without hitting the target (and no freeze is left).'),
    h('div', { class: 'form-actions' },
      h('button', { class: 'btn amber', type: 'submit' }, g ? 'Save' : 'Start streak'),
      h('button', { class: 'btn ghost', type: 'button', onclick: close }, 'Cancel'),
      g ? h('button', {
        class: 'btn danger', type: 'button', style: 'margin-left:auto',
        onclick: async () => {
          if (!confirm(`Delete “${g.title}” and its whole history?`)) return;
          try { await api.request(`/streaks/goals/${g.id}`, { method: 'DELETE' }); close(); load(); } catch (err) { showToast(err.message, 'error'); }
        },
      }, 'Delete') : null));

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = {
      title: title.value.trim(), icon: icon.value.trim() || null, target: parseFloat(target.value),
      unit: unit.value.trim() || null, period: period.value, start_date: start.value || null,
      rest_days: period.value === 'day' ? restBoxes.map(l => l.firstChild).filter(b => b.checked).map(b => +b.value) : [],
      freezes: freezes.checked,
      active: !paused.checked, sort_order: g?.sort_order ?? 0,
    };
    try {
      await api.request(g ? `/streaks/goals/${g.id}` : '/streaks/goals', { method: g ? 'PUT' : 'POST', body: JSON.stringify(payload) });
      state.quietUntil = Date.now() + 2500;
      close();
      await load();
      if (!g) showToast(`🔥 ${payload.title} streak started`, 'success');
    } catch (err) { showToast(err.message, 'error'); }
  });

  const dialog = h('div', { class: 'rec-dialog stk-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': g ? 'Edit streak' : 'New streak' },
    h('div', { class: 'rec-head' }, h('h2', {}, g ? 'Edit streak' : 'New streak'),
      h('button', { class: 'btn ghost sm', type: 'button', 'aria-label': 'Close', onclick: close }, '✕')),
    form);
  const overlay = h('div', { class: 'rec-overlay', onclick: (e) => { if (e.target === overlay) close(); } }, dialog);
  overlay.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
  document.body.append(overlay);
  title.focus();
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

document.getElementById('newStreak').addEventListener('click', () => openEditor());
document.getElementById('newStreakEmpty').addEventListener('click', () => openEditor());
// Another tab or device logged something; skip the echo of our own changes.
setupSSE(() => { if (Date.now() > state.quietUntil) load(); }, 'streak_update');
load();
loadSidebar();
