/* ─── Shared API client ─── */
const api = {
  async request(path, options = {}) {
    const res = await fetch(path, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options,
    });
    if (res.status === 401) {
      window.location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
      throw new Error('Session expired');
    }
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try {
        const detail = (await res.json()).detail;
        // FastAPI validation errors are a list of {loc, msg}; show their messages.
        if (Array.isArray(detail)) msg = detail.map(d => d.msg).join('; ') || msg;
        else if (detail) msg = detail;
      } catch (_) { /* ignore */ }
      throw new Error(msg);
    }
    if (res.status === 204) return null;
    return res.json();
  },
  listQuests: () => api.request('/quests'),
  getQuest: (id) => api.request(`/quests/${id}`),
  createQuest: (data) => api.request('/quests', { method: 'POST', body: JSON.stringify(data) }),
  updateQuest: (id, d) => api.request(`/quests/${id}`, { method: 'PATCH', body: JSON.stringify(d) }),
  deleteQuest: (id) => api.request(`/quests/${id}`, { method: 'DELETE' }),
  addMetric: (qid, d) => api.request(`/quests/${qid}/metrics`, { method: 'POST', body: JSON.stringify(d) }),
  updateMetric: (id, d) => api.request(`/metrics/${id}`, { method: 'PATCH', body: JSON.stringify(d) }),
  deleteMetric: (id) => api.request(`/metrics/${id}`, { method: 'DELETE' }),
  logMetric: (id, v) => api.request(`/metrics/${id}/log`, { method: 'POST', body: JSON.stringify({ raw_value: v }) }),
  testMetric: (id) => api.request(`/metrics/${id}/test`, { method: 'POST' }),
  metricHistory: (id, n = 50) => api.request(`/metrics/${id}/history?limit=${n}`),
  userStats: () => api.request('/user/stats'),
  listOdooConnections: () => api.request('/odoo/connections'),
  createOdooConnection: (d) => api.request('/odoo/connections', { method: 'POST', body: JSON.stringify(d) }),
  testOdooConnection: (id) => api.request(`/odoo/connections/${id}/test`, { method: 'POST' }),
  deleteOdooConnection: (id) => api.request(`/odoo/connections/${id}`, { method: 'DELETE' }),
  odooModels: (id) => api.request(`/odoo/connections/${id}/models`),
  odooFields: (id, m) => api.request(`/odoo/connections/${id}/fields?model=${encodeURIComponent(m)}`),
  incomeSummary: (periodId) => api.request(`/income/summary${periodId ? `?period_id=${periodId}` : ''}`),
  incomeRecords: (start, end, streamId) => api.request(`/income/records?start=${start}&end=${end}${streamId != null ? `&stream_id=${streamId}` : ''}`),
  incomePeriods: () => api.request('/income/periods'),
  createIncomePeriod: (d) => api.request('/income/periods', { method: 'POST', body: JSON.stringify(d) }),
  updateIncomePeriod: (id, d) => api.request(`/income/periods/${id}`, { method: 'PUT', body: JSON.stringify(d) }),
  deleteIncomePeriod: (id) => api.request(`/income/periods/${id}`, { method: 'DELETE' }),
  daysOff: (start, end) => api.request(`/income/days-off?start=${start}&end=${end}`),
  setDayOff: (day, label) => api.request(`/income/days-off/${day}`, { method: 'PUT', body: JSON.stringify({ label }) }),
  deleteDayOff: (day) => api.request(`/income/days-off/${day}`, { method: 'DELETE' }),
  addUsFederalHolidays: (start, end) => api.request(`/income/days-off/us-federal?start=${start}&end=${end}`, { method: 'POST' }),
  incomeStreams: () => api.request('/income/streams'),
  createIncomeStream: (d) => api.request('/income/streams', { method: 'POST', body: JSON.stringify(d) }),
  updateIncomeStream: (id, d) => api.request(`/income/streams/${id}`, { method: 'PUT', body: JSON.stringify(d) }),
  deleteIncomeStream: (id) => api.request(`/income/streams/${id}`, { method: 'DELETE' }),
  syncIncomeStream: (id) => api.request(`/income/streams/${id}/sync`, { method: 'POST' }),
  syncIncome: () => api.request('/income/sync', { method: 'POST' }),
  previewIncomeStream: (d) => api.request('/income/streams/preview', { method: 'POST', body: JSON.stringify(d) }),
  setIncomeDay: (id, day, units) => api.request(`/income/streams/${id}/days/${day}`, { method: 'PUT', body: JSON.stringify({ units }) }),
  gpiStatus: () => api.request('/gpi/status'),
  gpiPreview: (period, sinceDate) => api.request(
    `/gpi/preview?period=${encodeURIComponent(period)}${sinceDate ? `&since_date=${encodeURIComponent(sinceDate)}` : ''}`),
  odooRunQuery: (id, d) => api.request(`/odoo/connections/${id}/query`, { method: 'POST', body: JSON.stringify(d) }),
};

/* ─── Utilities ─── */
function escapeHtml(s) {
  if (s == null) return '';
  return String(s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function categoryColor(cat) {
  switch ((cat || '').toLowerCase()) {
    case 'health': return 'var(--cat-health)';
    case 'creative': return 'var(--cat-creative)';
    case 'finance': return 'var(--cat-finance)';
    case 'work': return 'var(--cat-work)';
    default: return 'var(--cat-default)';
  }
}

function statusBadge(quest) {
  const now = Date.now();
  const deadline = quest.deadline ? new Date(quest.deadline).getTime() : null;
  if (quest.status === 'completed') return { cls: 'status-completed', text: '✅ Complete' };
  if (quest.status === 'abandoned') return { cls: 'status-abandoned', text: '💀 Abandoned' };
  if (deadline && deadline < now) return { cls: 'status-overdue', text: '⏳ Overdue' };
  return { cls: 'status-active', text: '🔥 Active' };
}

function deadlineText(dateStr) {
  if (!dateStr) return null;
  const diff = new Date(dateStr) - Date.now();
  if (diff < 0) return { text: 'Overdue', overdue: true };
  const days = Math.floor(diff / 86400000);
  if (days === 0) return { text: 'Due today', overdue: false };
  if (days === 1) return { text: '1 day left', overdue: false };
  return { text: `${days}d left`, overdue: false };
}

function srcBadgeHtml(sourceType) {
  const map = { odoo: 'src-odoo', url: 'src-url', webhook: 'src-webhook', manual: 'src-manual', gpi: 'src-gpi' };
  const cls = map[sourceType] || 'src-manual';
  return `<span class="src-badge ${escapeHtml(cls)}">${escapeHtml((sourceType || 'manual').toUpperCase())}</span>`;
}

function formatNum(v, unit) {
  if (v == null) return '—';
  const n = parseFloat(v);
  const s = n % 1 === 0 ? n.toLocaleString() : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return unit ? `${s} ${escapeHtml(unit)}` : s;
}

// Fraction of the way from the current level to the next, using the
// thresholds the server returns in /user/stats.
function xpProgress(stats) {
  const span = stats.next_level_xp - stats.level_floor_xp;
  const pct = span > 0 ? (stats.total_xp - stats.level_floor_xp) / span : 1;
  return { pct: Math.max(0, Math.min(1, pct)) };
}

/* ─── Toast ─── */
let _toastTimer = null;
function showToast(msg, type = '') {
  let el = document.getElementById('_toast');
  if (!el) {
    el = document.createElement('p');
    el.id = '_toast';
    el.className = 'status-message';
    el.setAttribute('role', 'status');
    el.setAttribute('aria-live', 'polite');
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.className = `status-message show ${type}`.trim();
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => { el.className = `status-message ${type}`.trim(); }, 3000);
}

/* ─── SSE live updates ─── */
// EventSource retries on its own after a dropped connection, but gives up for
// good if the server (or a proxy like Cloudflare) answers with a non-200 status.
// This wrapper reopens the stream with backoff in that case.
function setupSSE(onUpdate, eventName = 'metric_update') {
  let src = null;
  let delay = 2000;
  const MAX_DELAY = 60000;

  const connect = () => {
    src = new EventSource('/events');
    src.onopen = () => { delay = 2000; };
    src.addEventListener(eventName, (e) => {
      try { onUpdate(JSON.parse(e.data)); } catch (_) { /* ignore */ }
    });
    src.onerror = () => {
      if (src.readyState !== EventSource.CLOSED) return; // browser is retrying
      console.warn(`SSE closed; reconnecting in ${delay / 1000}s`);
      setTimeout(connect, delay);
      delay = Math.min(delay * 2, MAX_DELAY);
    };
  };

  connect();
  return { close: () => src && src.close() };
}

/* ─── Domain Builder ─── */
// Creates a visual multi-condition Odoo domain builder inside a given container element.
// Usage:
//   const db = new DomainBuilder(containerEl, initialDomainJson);
//   const json = db.toJson();   // → '[["field","=","value"],...]'
//
// The builder renders rows of [field | operator | value] + an "Add Filter" button.
// A "Raw JSON" toggle lets power users view/edit the compiled domain directly.

const DOMAIN_OPERATORS = [
  { value: '=',       label: '= equals' },
  { value: '!=',      label: '≠ not equals' },
  { value: '>',       label: '> greater than' },
  { value: '>=',      label: '≥ greater or equal' },
  { value: '<',       label: '< less than' },
  { value: '<=',      label: '≤ less or equal' },
  { value: 'ilike',   label: 'contains (ilike)' },
  { value: 'not ilike', label: 'not contains' },
  { value: 'in',      label: 'in list' },
  { value: 'not in',  label: 'not in list' },
];

const DOMAIN_PRESETS_SHARED = [
  { label: 'My records',  domain: [['user_id', '=', 'me']] },
  { label: 'This month',  domain: [['date', '>=', new Date().toISOString().slice(0, 7) + '-01']] },
  { label: 'Active only', domain: [['active', '=', true]] },
];

function _parseValue(str) {
  const s = str.trim();
  if (s === 'me')    return 'me';       // server will replace with uid
  if (s === 'true')  return true;
  if (s === 'false') return false;
  if (s === 'null')  return null;
  // in/not in: comma-separated list → array
  if (s.startsWith('[')) {
    try { return JSON.parse(s); } catch (_) { /* fall through */ }
  }
  const n = Number(s);
  if (s !== '' && !Number.isNaN(n)) return n;
  return s;
}

function _valueToStr(v) {
  if (Array.isArray(v)) return JSON.stringify(v);
  if (v === null) return 'null';
  return String(v);
}

class DomainBuilder {
  constructor(container, initialJson = '[]') {
    this.container  = container;
    this._rows      = [];   // [{ field, operator, value }]
    this._rawMode   = false;
    this._rawJson   = '[]';

    // Parse initial domain
    try {
      const parsed = JSON.parse(initialJson || '[]');
      if (Array.isArray(parsed)) {
        this._rows = parsed
          .filter(r => Array.isArray(r) && r.length === 3)
          .map(([f, op, v]) => ({ field: String(f), operator: String(op), value: _valueToStr(v) }));
      }
    } catch (_) { /* start empty */ }

    if (this._rows.length === 0) this._rows.push({ field: '', operator: '=', value: '' });

    this._render();
  }

  toJson() {
    if (this._rawMode) {
      try { JSON.parse(this._rawJson); return this._rawJson; } catch (_) { return '[]'; }
    }
    const conditions = this._rows
      .filter(r => r.field.trim() !== '')
      .map(r => [r.field.trim(), r.operator, _parseValue(r.value)]);
    return JSON.stringify(conditions);
  }

  setRows(domainArray) {
    this._rows = domainArray
      .filter(r => Array.isArray(r) && r.length === 3)
      .map(([f, op, v]) => ({ field: String(f), operator: String(op), value: _valueToStr(v) }));
    if (this._rows.length === 0) this._rows.push({ field: '', operator: '=', value: '' });
    this._rawJson = JSON.stringify(domainArray);
    this._render();
  }

  _syncFromInputs() {
    const rows = this.container.querySelectorAll('.db-row');
    this._rows = Array.from(rows).map(row => ({
      field:    row.querySelector('.db-field').value,
      operator: row.querySelector('.db-op').value,
      value:    row.querySelector('.db-val').value,
    }));
  }

  _render() {
    const opOptions = DOMAIN_OPERATORS.map(o =>
      `<option value="${o.value}">${escapeHtml(o.label)}</option>`).join('');

    const rowsHtml = this._rows.map((row, i) => `
      <div class="db-row" style="display:flex;gap:0.35rem;align-items:center">
        <input class="db-field" value="${escapeHtml(row.field)}" placeholder="field (e.g. user_id)" style="flex:2;min-width:0" />
        <select class="db-op" style="flex:1.5;min-width:0">${opOptions.replace(
          `value="${escapeHtml(row.operator)}"`,
          `value="${escapeHtml(row.operator)}" selected`
        )}</select>
        <input class="db-val" value="${escapeHtml(row.value)}" placeholder="value (e.g. me, 42, true)" style="flex:2;min-width:0" />
        <button type="button" class="btn sm ghost db-remove" data-idx="${i}" title="Remove filter"
          style="flex-shrink:0;padding:0.3rem 0.5rem;font-size:0.9rem" ${this._rows.length === 1 ? 'disabled' : ''}>✕</button>
      </div>`).join('');

    const presetsHtml = DOMAIN_PRESETS_SHARED.map(p =>
      `<button type="button" class="btn sm ghost db-preset" data-preset='${JSON.stringify(p.domain)}'>${escapeHtml(p.label)}</button>`
    ).join('');

    this.container.innerHTML = `
      <div class="db-rows" style="display:flex;flex-direction:column;gap:0.4rem;margin-bottom:0.5rem">
        ${rowsHtml}
      </div>
      <div style="display:flex;gap:0.4rem;flex-wrap:wrap;align-items:center;margin-bottom:0.5rem">
        <button type="button" class="btn sm secondary db-add">+ Add Filter</button>
        <span style="font-size:0.78rem;color:var(--muted)">Presets:</span>
        ${presetsHtml}
        <button type="button" class="btn sm ghost db-toggle-raw" style="margin-left:auto">
          ${this._rawMode ? '◀ Builder' : 'Raw JSON ▶'}
        </button>
      </div>
      <div class="db-raw-wrap" style="display:${this._rawMode ? '' : 'none'}">
        <textarea class="db-raw" rows="3" placeholder='[["field","=","value"]]'
          style="font-family:monospace;font-size:0.82rem">${escapeHtml(this.toJson())}</textarea>
      </div>`;

    this._bind();
  }

  _bind() {
    // Add row
    this.container.querySelector('.db-add').addEventListener('click', () => {
      this._syncFromInputs();
      this._rows.push({ field: '', operator: '=', value: '' });
      this._render();
    });

    // Remove row
    this.container.querySelectorAll('.db-remove').forEach(btn => {
      btn.addEventListener('click', () => {
        this._syncFromInputs();
        const idx = parseInt(btn.dataset.idx, 10);
        if (this._rows.length > 1) this._rows.splice(idx, 1);
        this._render();
      });
    });

    // Presets
    this.container.querySelectorAll('.db-preset').forEach(btn => {
      btn.addEventListener('click', () => {
        try { this.setRows(JSON.parse(btn.dataset.preset)); } catch (_) { /* ignore */ }
      });
    });

    // Toggle raw mode
    this.container.querySelector('.db-toggle-raw').addEventListener('click', () => {
      if (!this._rawMode) {
        // switching to raw: compile current rows into raw textarea
        this._syncFromInputs();
        this._rawJson = this.toJson();
      } else {
        // switching back: try to parse raw JSON into rows
        const raw = this.container.querySelector('.db-raw')?.value?.trim() || '[]';
        try {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) {
            this._rows = parsed
              .filter(r => Array.isArray(r) && r.length === 3)
              .map(([f, op, v]) => ({ field: String(f), operator: String(op), value: _valueToStr(v) }));
            if (this._rows.length === 0) this._rows.push({ field: '', operator: '=', value: '' });
          }
        } catch (_) { /* keep current rows */ }
      }
      this._rawMode = !this._rawMode;
      this._render();
    });

    // Keep raw textarea in sync
    this.container.querySelector('.db-raw')?.addEventListener('input', (e) => {
      this._rawJson = e.target.value;
    });

    // Keep row inputs in sync on change (no full re-render needed)
    this.container.querySelectorAll('.db-field,.db-op,.db-val').forEach(inp => {
      inp.addEventListener('change', () => this._syncFromInputs());
    });
  }
}
