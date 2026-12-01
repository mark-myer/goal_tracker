/* ─── Income setup: yearly target + income streams ─── */

let streams = [];
let connections = [];

const KIND_LABELS = { gpi: 'GPI hours (Grace Press)', odoo: 'Odoo', manual: 'Manual entry' };
const ODOO_PRESETS = {
  timesheet: {
    label: 'Timesheet hours (my timesheets)',
    model: 'account.analytic.line', date: 'date', value: 'unit_amount',
    // Match on the employee's linked user: a timesheet's own user_id can be you even when
    // it was logged for someone else (e.g. entered on their behalf).
    domain: '[["employee_id.user_id","=","me"],["project_id","!=",false]]', unit: 'hours',
  },
  custom: { label: 'Custom (e.g. commission records)' },
};

const money = (v) => '$' + (+v).toLocaleString(undefined, { maximumFractionDigits: 2 });
const thisYear = () => new Date().getFullYear();
const todayIso = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

function node(tag, props = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') n.className = v;
    else if (k === 'style') n.style.cssText = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children) if (c != null) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
}

// ── Goal periods ──────────────────────────────────────────────
let periods = [];
let editingPeriod = null;
const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const fmtDay = (iso, opts = { month: 'short', day: 'numeric', year: 'numeric' }) => {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, opts);
};

function currentPeriod() {
  const today = todayIso();
  return periods.find(p => p.start_date <= today && today <= p.end_date) || periods[0] || null;
}

async function loadPeriods() {
  periods = await api.incomePeriods();
  const list = document.getElementById('periodList');
  list.replaceChildren(...periods.map(p => node('div', { class: 'stream-card' },
    node('div', { class: 'stream-card-top' },
      node('span', { class: 'stream-card-name' }, p.name),
      node('span', { class: 'inc-note', style: 'margin:0' }, `${fmtDay(p.start_date)} – ${fmtDay(p.end_date)}`),
      node('div', { class: 'stream-card-actions' },
        node('button', { class: 'btn sm secondary', type: 'button', onclick: () => editPeriod(p) }, '✏️ Edit'),
        node('button', { class: 'btn sm danger', type: 'button', onclick: () => deletePeriod(p) }, '🗑'))),
    node('div', { class: 'stream-card-meta' },
      `${money(p.target)} target · ${money(Math.round(p.per_workday))} per workday · ${money(Math.round(p.per_workday * 5))} per full week · ${p.workdays} workdays${p.days_off ? ` (${p.days_off} day${p.days_off === 1 ? '' : 's'} off)` : ''}`))));
  if (!periods.length) list.append(node('p', { class: 'inc-note' }, 'No goal yet. Use “12 months from today” to start counting now.'));
  if (!editingPeriod && !periods.length) fillTwelveMonths();
  await loadDaysOff();
}

function fillTwelveMonths() {
  const t = new Date();
  document.getElementById('periodStart').value = isoDate(t);
  document.getElementById('periodEnd').value = isoDate(new Date(t.getFullYear() + 1, t.getMonth(), t.getDate() - 1));
  periodHint();
}
function fillCalendarYear() {
  const y = thisYear();
  document.getElementById('periodStart').value = `${y}-01-01`;
  document.getElementById('periodEnd').value = `${y}-12-31`;
  periodHint();
}
function periodHint() {
  const start = document.getElementById('periodStart').value, end = document.getElementById('periodEnd').value;
  const target = +document.getElementById('periodTarget').value;
  const hint = document.getElementById('periodHint');
  if (!start || !end || end < start) { hint.textContent = ''; return; }
  const [ys, ms, ds] = start.split('-').map(Number), [ye, me, de] = end.split('-').map(Number);
  let wd = 0;
  for (let d = new Date(ys, ms - 1, ds); d <= new Date(ye, me - 1, de); d.setDate(d.getDate() + 1)) if (d.getDay() % 6) wd++;
  hint.textContent = target
    ? `≈ ${money(Math.round(target / wd))} per workday over ${wd} Mon–Fri days, before holidays`
    : `${wd} Mon–Fri days, before holidays`;
}

function editPeriod(p) {
  editingPeriod = p;
  document.getElementById('periodStart').value = p.start_date;
  document.getElementById('periodEnd').value = p.end_date;
  document.getElementById('periodTarget').value = p.target;
  document.getElementById('periodName').value = p.name;
  document.getElementById('periodSubmit').textContent = 'Save changes';
  document.getElementById('periodCancel').hidden = false;
  periodHint();
  document.getElementById('periodTarget').focus();
}
function resetPeriodForm() {
  editingPeriod = null;
  document.getElementById('periodForm').reset();
  document.getElementById('periodSubmit').textContent = 'Save goal';
  document.getElementById('periodCancel').hidden = true;
  document.getElementById('periodHint').textContent = '';
}

async function savePeriod(e) {
  e.preventDefault();
  const body = {
    name: document.getElementById('periodName').value.trim(),
    start_date: document.getElementById('periodStart').value,
    end_date: document.getElementById('periodEnd').value,
    target: +document.getElementById('periodTarget').value,
  };
  try {
    const saved = editingPeriod ? await api.updateIncomePeriod(editingPeriod.id, body) : await api.createIncomePeriod(body);
    resetPeriodForm();
    await loadPeriods();
    showToast(`Goal saved: ${saved.name}.`, 'success');
    // Offer holidays for a new goal that has none yet.
    if (!saved.days_off && confirm(`Add US federal holidays between ${fmtDay(saved.start_date)} and ${fmtDay(saved.end_date)} as days off?`)) {
      await addFederal();
    }
  } catch (err) { showToast(err.message, 'error'); }
}

async function deletePeriod(p) {
  if (!confirm(`Delete the goal "${p.name}"? Your income history and days off are kept.`)) return;
  try { await api.deleteIncomePeriod(p.id); await loadPeriods(); showToast('Goal deleted.', 'success'); }
  catch (err) { showToast(err.message, 'error'); }
}

// ── Days off ──────────────────────────────────────────────────
function daysOffRange() {
  const p = currentPeriod();
  if (p) return { start: p.start_date, end: p.end_date, name: p.name };
  const y = thisYear();
  return { start: `${y}-01-01`, end: `${y}-12-31`, name: String(y) };
}

async function loadDaysOff() {
  const range = daysOffRange();
  document.getElementById('daysOffRange').textContent = `${range.name} (${fmtDay(range.start)} – ${fmtDay(range.end)})`;
  const list = document.getElementById('daysOffList');
  let days = [];
  try { days = await api.daysOff(range.start, range.end); } catch (err) { showToast(err.message, 'error'); }
  if (!days.length) { list.replaceChildren(node('p', { class: 'inc-note' }, 'No days off yet.')); return; }
  const today = todayIso();
  list.replaceChildren(node('div', { class: 'inc-table-scroll' }, node('table', { class: 'inc-table' },
    node('thead', {}, node('tr', {}, node('th', {}, 'Date'), node('th', {}, 'Day off'), node('th', {}))),
    node('tbody', {}, ...days.map(d => node('tr', { style: d.day < today ? 'opacity:0.55' : '' },
      node('td', {}, fmtDay(d.day, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })),
      node('td', {}, d.label),
      node('td', { class: 'num' }, node('button', { class: 'btn sm ghost', type: 'button', title: 'Remove (work this day)',
        onclick: async () => { try { await api.deleteDayOff(d.day); await loadPeriods(); } catch (err) { showToast(err.message, 'error'); } } }, '✕'))))))));
}

async function addFederal() {
  const range = daysOffRange();
  try {
    const added = await api.addUsFederalHolidays(range.start, range.end);
    showToast(added.length ? `Added ${added.length} holidays.` : 'Those holidays are already in your list.', 'success');
    await loadPeriods();
  } catch (err) { showToast(err.message, 'error'); }
}

async function saveDayOff(e) {
  e.preventDefault();
  const from = document.getElementById('dayOffFrom').value;
  const to = document.getElementById('dayOffTo').value || from;
  const label = document.getElementById('dayOffLabel').value.trim() || 'Day off';
  if (to < from) return showToast('"Through" must be on or after the date.', 'error');
  const [y, m, d] = from.split('-').map(Number);
  const days = [];
  for (let day = new Date(y, m - 1, d); isoDate(day) <= to; day.setDate(day.getDate() + 1)) {
    if (day.getDay() % 6) days.push(isoDate(day));  // weekends already have no target
  }
  if (!days.length) return showToast('Weekends already have no target.', 'error');
  try {
    for (const day of days) await api.setDayOff(day, label);
    document.getElementById('dayOffForm').reset();
    showToast(`Added ${days.length} day${days.length === 1 ? '' : 's'} off.`, 'success');
    await loadPeriods();
  } catch (err) { showToast(err.message, 'error'); }
}

// ── Streams list ──────────────────────────────────────────────
async function loadStreams() {
  streams = await api.incomeStreams();
  renderStreams();
  renderManualPanel();
}

function describe(st) {
  const parts = [KIND_LABELS[st.kind]];
  if (st.kind === 'odoo') {
    const conn = connections.find(c => c.id === st.connection_id);
    parts.push(`${conn ? conn.name + ' · ' : ''}${st.odoo_model} · sum of ${st.odoo_value_field} by ${st.odoo_date_field}`);
  }
  if (st.unit === 'hours') {
    const current = [...st.rates].reverse().find(r => r.effective_from <= todayIso());
    parts.push(current ? `${money(current.rate)}/h` : 'no rate set');
  } else parts.push('reports dollars');
  if (!st.active) parts.push('paused');
  return parts.join(' · ');
}

function renderStreams() {
  const list = document.getElementById('streamList');
  list.replaceChildren();
  if (!streams.length) {
    list.append(node('p', { class: 'inc-note' }, 'No streams yet. Add GPI hours, your Odoo timesheets, and your commission records.'));
  }
  for (const st of streams) {
    let status;
    if (st.kind === 'manual') status = 'Entered by hand';
    else if (st.last_error) status = node('span', { class: 'inc-warn' }, `⚠ ${st.last_error}`);
    else status = st.last_synced_at ? `Last synced ${new Date(st.last_synced_at).toLocaleString()}` : 'Not synced yet';

    const card = node('div', { class: 'stream-card', id: `stream-${st.id}` },
      node('div', { class: 'stream-card-top' },
        node('span', { class: 'stream-dot', style: `background:${st.color || '#888'}` }),
        node('span', { class: 'stream-card-name' }, st.name),
        node('div', { class: 'stream-card-actions' },
          st.kind !== 'manual' ? node('button', { class: 'btn sm secondary', type: 'button', onclick: () => syncStream(st.id) }, '↻ Sync') : null,
          node('button', { class: 'btn sm secondary', type: 'button', onclick: () => openEditor(st) }, '✏️ Edit'),
          node('button', { class: 'btn sm danger', type: 'button', onclick: () => deleteStream(st) }, '🗑'))),
      node('div', { class: 'stream-card-meta' }, describe(st)),
      node('div', { class: 'stream-card-meta' }, status));
    list.append(card);
  }
}

async function syncStream(id) {
  try {
    const st = await api.syncIncomeStream(id);
    showToast(st.last_error ? `Sync failed: ${st.last_error}` : 'Synced.', st.last_error ? 'error' : 'success');
    await loadStreams();
  } catch (e) { showToast(e.message, 'error'); }
}

async function deleteStream(st) {
  if (!confirm(`Delete "${st.name}" and all of its recorded income? This can't be undone.`)) return;
  try {
    await api.deleteIncomeStream(st.id);
    showToast('Stream deleted.', 'success');
    await loadStreams();
  } catch (e) { showToast(e.message, 'error'); }
}

// ── Editor ────────────────────────────────────────────────────
function field(label, input, opts = {}) {
  return node('div', { class: 'field', style: opts.full ? 'grid-column:1/-1' : '' }, node('label', {}, label), input, opts.hint ? node('span', { class: 'inc-note' }, opts.hint) : null);
}

function openEditor(existing) {
  closeEditor();
  const st = existing || { name: '', kind: 'gpi', unit: 'hours', active: true, odoo_domain: '[]', rates: [{ effective_from: `${thisYear()}-01-01`, rate: '' }] };

  const name = node('input', { required: true, maxlength: 80, value: st.name, placeholder: 'e.g. GPI hours, Techsystech hourly, Commissions' });
  const kind = node('select', {}, ...Object.entries(KIND_LABELS).map(([v, l]) => node('option', { value: v, selected: st.kind === v }, l)));
  const unit = node('select', {},
    node('option', { value: 'hours', selected: st.unit === 'hours' }, 'Hours × hourly rate'),
    node('option', { value: 'currency', selected: st.unit === 'currency' }, 'Dollars (already money)'));
  const active = node('input', { type: 'checkbox', checked: st.active, style: 'width:auto' });

  // Odoo
  const conn = node('select', {}, ...(connections.length
    ? connections.map(c => node('option', { value: c.id, selected: c.id === st.connection_id }, c.name))
    : [node('option', { value: '' }, '— Add a connection in Odoo Settings —')]));
  const preset = node('select', {}, ...Object.entries(ODOO_PRESETS).map(([k, p]) => node('option', { value: k }, p.label)));
  const model = node('input', { value: st.odoo_model || '', placeholder: 'account.analytic.line' });
  const dateField = node('input', { value: st.odoo_date_field || 'date', placeholder: 'date' });
  const valueField = node('input', { value: st.odoo_value_field || '', placeholder: 'unit_amount', list: 'valueFieldOptions', style: 'flex:1;min-width:0' });
  const valueOptions = node('datalist', { id: 'valueFieldOptions' });
  const loadFields = node('button', { type: 'button', class: 'btn sm secondary' }, 'Load fields ▾');
  const domainBox = node('div');
  const odooBlock = node('div', { class: 'form-grid', style: 'margin-top:0.75rem' },
    field('Odoo connection', conn),
    field('Preset', preset),
    field('Model', model),
    field('Date field', dateField, { hint: 'The day each record counts on.' }),
    field('Amount field', node('div', { style: 'display:flex;gap:0.4rem' }, valueField, loadFields), { hint: 'Summed per day (hours, or dollars).' }),
    valueOptions,
    field('Filters', domainBox, { full: true, hint: '"me" means your Odoo user.' }));
  let domainBuilder = null;
  const makeDomain = (json) => { domainBuilder = new DomainBuilder(domainBox, json || '[]'); };
  makeDomain(st.odoo_domain);
  if (existing?.kind === 'odoo') preset.value = 'custom';

  preset.addEventListener('change', () => {
    const p = ODOO_PRESETS[preset.value];
    if (!p.model) return;
    model.value = p.model; dateField.value = p.date; valueField.value = p.value; unit.value = p.unit;
    makeDomain(p.domain);
    sync();
  });
  loadFields.addEventListener('click', async () => {
    if (!conn.value || !model.value.trim()) return showToast('Pick a connection and model first.', 'error');
    try {
      const fields = await api.odooFields(conn.value, model.value.trim());
      valueOptions.replaceChildren(...fields.map(f => node('option', { value: f })));
      showToast(`${fields.length} numeric fields — start typing in Amount field.`, 'success');
    } catch (e) { showToast(e.message, 'error'); }
  });

  // Rates
  const rateRows = node('div');
  const addRate = (r = { effective_from: todayIso(), rate: '' }) => {
    const row = node('div', { class: 'rate-row' },
      node('input', { type: 'date', value: r.effective_from, 'aria-label': 'Effective from', required: true }),
      node('input', { type: 'number', min: 0, step: '0.01', value: r.rate, placeholder: '$ per hour', 'aria-label': 'Rate per hour', required: true }),
      node('button', { type: 'button', class: 'btn sm ghost', title: 'Remove rate', onclick: () => row.remove() }, '✕'));
    rateRows.append(row);
  };
  (st.rates.length ? st.rates : [{ effective_from: `${thisYear()}-01-01`, rate: '' }]).forEach(addRate);
  const rateBlock = node('div', { style: 'margin-top:0.75rem' },
    node('label', {}, 'Hourly rate'),
    node('p', { class: 'inc-note', style: 'margin:0.1rem 0 0.5rem' }, 'Add a row when your rate changes; each rate applies from its date until the next one.'),
    rateRows,
    node('button', { type: 'button', class: 'btn sm ghost', onclick: () => addRate() }, '+ Rate change'));

  const preview = node('div', { class: 'test-result', style: 'display:none' });
  const previewBtn = node('button', { type: 'button', class: 'btn sm secondary' }, '▶ Preview last 30 days');

  const form = node('form', { class: 'stream-editor' },
    node('h3', { style: 'margin:0 0 0.75rem;font-size:1rem' }, existing ? `Edit ${existing.name}` : 'New income stream'),
    node('div', { class: 'form-grid' },
      field('Name', name),
      field('Source', kind),
      field('Counts as', unit),
      field('Active', node('label', { style: 'display:flex;gap:0.4rem;align-items:center' }, active, 'Include in totals and syncing'))),
    odooBlock, rateBlock,
    node('div', { style: 'margin-top:0.75rem' }, previewBtn, preview),
    node('div', { class: 'form-actions', style: 'margin-top:1rem' },
      node('button', { type: 'submit', class: 'btn amber' }, existing ? 'Save' : 'Add stream'),
      node('button', { type: 'button', class: 'btn ghost', onclick: closeEditor }, 'Cancel')));

  const sync = () => {
    odooBlock.style.display = kind.value === 'odoo' ? '' : 'none';
    if (kind.value === 'gpi') unit.value = 'hours';
    unit.disabled = kind.value === 'gpi';
    rateBlock.style.display = unit.value === 'hours' ? '' : 'none';
    previewBtn.style.display = kind.value === 'manual' ? 'none' : '';
    rateRows.querySelectorAll('input').forEach(i => { i.required = unit.value === 'hours'; });
  };
  kind.addEventListener('change', () => {
    if (kind.value === 'odoo' && !model.value) { preset.value = 'timesheet'; preset.dispatchEvent(new Event('change')); }
    sync();
  });
  unit.addEventListener('change', sync);
  sync();

  const payload = () => {
    const rates = unit.value === 'hours'
      ? [...rateRows.querySelectorAll('.rate-row')].map(r => {
          const [d, v] = r.querySelectorAll('input');
          return { effective_from: d.value, rate: parseFloat(v.value) };
        }).filter(r => r.effective_from && !Number.isNaN(r.rate))
      : [];
    const p = { name: name.value.trim(), kind: kind.value, unit: unit.value, active: active.checked, rates, color: existing?.color ?? null, sort_order: existing?.sort_order ?? streams.length };
    if (kind.value === 'odoo') {
      Object.assign(p, {
        connection_id: conn.value ? +conn.value : null, odoo_model: model.value.trim(),
        odoo_date_field: dateField.value.trim(), odoo_value_field: valueField.value.trim(), odoo_domain: domainBuilder.toJson(),
      });
    }
    return p;
  };

  previewBtn.addEventListener('click', async () => {
    preview.style.display = ''; preview.className = 'test-result'; preview.textContent = 'Fetching…';
    try {
      const p = payload();
      const res = await api.previewIncomeStream({ ...p, name: p.name || 'preview' });
      const rate = p.rates.length ? p.rates[p.rates.length - 1].rate : null;
      const days = Object.entries(res.days);
      const head = p.unit === 'hours'
        ? `${res.total_units.toLocaleString()} h over ${days.length} day(s)${rate ? ` ≈ ${money(res.total_units * rate)} at ${money(rate)}/h` : ''}`
        : `${money(res.total_units)} over ${days.length} day(s)`;
      preview.replaceChildren(node('div', { style: 'font-weight:600' }, head),
        node('div', { class: 'inc-note' }, days.slice(-7).map(([d, v]) => `${d}: ${v}`).join(' · ') || 'No records in the last 30 days.'));
    } catch (e) { preview.className = 'test-result error'; preview.textContent = e.message; }
  });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = form.querySelector('[type="submit"]');
    btn.disabled = true; btn.textContent = 'Saving & syncing…';
    try {
      const saved = existing ? await api.updateIncomeStream(existing.id, payload()) : await api.createIncomeStream(payload());
      closeEditor();
      showToast(saved.last_error ? `Saved, but sync failed: ${saved.last_error}` : 'Saved.', saved.last_error ? 'error' : 'success');
      await loadStreams();
    } catch (err) {
      showToast(err.message, 'error');
      btn.disabled = false; btn.textContent = existing ? 'Save' : 'Add stream';
    }
  });

  const anchor = existing ? document.getElementById(`stream-${existing.id}`) : document.getElementById('streamList').firstChild;
  if (anchor) anchor.before(form); else document.getElementById('streamList').append(form);
  if (existing && anchor) anchor.hidden = true;  // the editor stands in for the card
  name.focus();
}

function closeEditor() {
  document.querySelector('.stream-editor')?.remove();
  document.querySelectorAll('.stream-card[hidden]').forEach(c => { c.hidden = false; });
}

// ── Manual entries ────────────────────────────────────────────
function renderManualPanel() {
  const manual = streams.filter(s => s.kind === 'manual');
  const panel = document.getElementById('manualPanel');
  panel.hidden = !manual.length;
  if (!manual.length) return;
  const select = document.getElementById('manualStream');
  select.replaceChildren(...manual.map(s => node('option', { value: s.id }, s.name)));
  const label = () => {
    const s = manual.find(m => m.id === +select.value);
    document.getElementById('manualUnitsLabel').textContent = s?.unit === 'hours' ? 'Hours' : 'Amount ($)';
  };
  select.onchange = label;
  label();
  const day = document.getElementById('manualDay');
  if (!day.value) day.value = todayIso();
}

async function saveManual(e) {
  e.preventDefault();
  try {
    await api.setIncomeDay(+document.getElementById('manualStream').value, document.getElementById('manualDay').value, +document.getElementById('manualUnits').value);
    document.getElementById('manualUnits').value = '';
    showToast('Saved.', 'success');
  } catch (err) { showToast(err.message, 'error'); }
}

// ── Boot ──────────────────────────────────────────────────────
async function loadSidebar() {
  try {
    const stats = await api.userStats();
    document.getElementById('sideLevel').textContent = stats.level;
    document.getElementById('sideXp').textContent = stats.total_xp.toLocaleString();
    document.getElementById('sideStreak').textContent = stats.streak;
    document.getElementById('sideXpBar').style.width = `${(xpProgress(stats).pct * 100).toFixed(1)}%`;
  } catch (_) { /* optional */ }
}

async function init() {
  try { connections = await api.listOdooConnections(); } catch (_) { connections = []; }
  await Promise.all([loadPeriods(), loadStreams(), loadSidebar()]);
  document.getElementById('periodForm').addEventListener('submit', savePeriod);
  document.getElementById('periodCancel').addEventListener('click', resetPeriodForm);
  document.getElementById('fill12').addEventListener('click', fillTwelveMonths);
  document.getElementById('fillYear').addEventListener('click', fillCalendarYear);
  ['periodStart', 'periodEnd', 'periodTarget'].forEach(id => document.getElementById(id).addEventListener('input', periodHint));
  document.getElementById('addFederal').addEventListener('click', addFederal);
  document.getElementById('dayOffForm').addEventListener('submit', saveDayOff);
  document.getElementById('manualForm').addEventListener('submit', saveManual);
  document.getElementById('addStreamBtn').addEventListener('click', () => openEditor(null));
}

init();
