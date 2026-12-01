/* ─── New Quest page logic ─── */

let metricCount = 0;
let odooConnections = [];

// Map from metric block idx → DomainBuilder instance
const domainBuilders = new Map();

// ── Sidebar stats ──────────────────────────────────────────────
async function loadSidebar() {
  try {
    const stats = await api.userStats();
    document.getElementById('sideLevel').textContent  = stats.level;
    document.getElementById('sideXp').textContent     = stats.total_xp.toLocaleString();
    document.getElementById('sideStreak').textContent = stats.streak;
    const xpInfo = xpProgress(stats);
    document.getElementById('sideXpBar').style.width  = `${(xpInfo.pct * 100).toFixed(1)}%`;
  } catch (_) { /* ignore */ }
}

// ── Metric block builder ───────────────────────────────────────
function addMetricBlock() {
  metricCount++;
  const idx = metricCount;
  const el  = document.createElement('div');
  el.className  = 'metric-block';
  el.dataset.idx = idx;
  el.innerHTML  = metricBlockHtml(idx);
  document.getElementById('metricBuilder').appendChild(el);
  bindMetricBlock(el, idx);
}

function metricBlockHtml(idx) {
  const connOptions = odooConnections.map(c =>
    `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join('');

  return `
    <div class="metric-block-header">
      <span class="metric-block-title">Metric #${idx}</span>
      <button type="button" class="btn sm danger" data-remove-metric="${idx}">Remove</button>
    </div>

    <div class="form-grid">
      <div class="field" style="grid-column:1/-1">
        <label>Label *</label>
        <input name="m_label" required maxlength="120" placeholder="e.g. Savings Accumulated" />
      </div>
      <div class="field">
        <label>Target Value *</label>
        <input name="m_target" type="number" step="any" required placeholder="10000" />
      </div>
      <div class="field">
        <label>Unit</label>
        <input name="m_unit" maxlength="20" placeholder="$, km, words…" />
      </div>
      <div class="field">
        <label>Initial Value</label>
        <input name="m_current" type="number" step="any" value="0" />
      </div>
      <div class="field">
        <label>Source Type</label>
        <select name="m_source_type" class="source-type-select">
          <option value="manual">Manual</option>
          <option value="url">URL (JSON)</option>
          <option value="odoo">Odoo</option>
          <option value="webhook">Webhook</option>
          <option value="gpi">Grace Press hours (GPI)</option>
        </select>
      </div>
      <div class="field">
        <label>Poll Interval (sec)</label>
        <input name="m_poll_interval" type="number" min="30" step="1" placeholder="900 = 15 min" />
      </div>
    </div>

    <!-- Source-type specific config -->
    <div class="source-config" style="display:none">
      <!-- URL config -->
      <div class="url-config" style="display:none">
        <div class="source-config-label">URL Source</div>
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1">
            <label>Endpoint URL</label>
            <input name="m_url" placeholder="https://api.example.com/data" />
          </div>
          <div class="field">
            <label>JSON Path</label>
            <input name="m_json_path" placeholder="data.total" />
          </div>
          <div class="field">
            <label>Headers (JSON)</label>
            <input name="m_headers" placeholder='{"Authorization":"Bearer ..."}' />
          </div>
        </div>
      </div>

      <!-- Odoo config -->
      <div class="odoo-config" style="display:none">
        <div class="source-config-label">Odoo Source</div>
        <div class="form-grid">
          <div class="field">
            <label>Connection</label>
            <select name="m_odoo_conn">
              ${connOptions || '<option value="">— No connections saved —</option>'}
            </select>
          </div>
          <div class="field" style="display:flex;align-items:flex-end;gap:0.4rem">
            <div style="flex:1">
              <label>Model</label>
              <input name="m_odoo_model" placeholder="account.analytic.line" />
            </div>
            <button type="button" class="btn sm secondary btn-load-fields" style="white-space:nowrap">Load Fields ▾</button>
          </div>
          <div class="field" style="grid-column:1/-1">
            <label>Domain Filters</label>
            <div class="db-container"></div>
          </div>
          <div class="field">
            <label>Field</label>
            <select name="m_odoo_field">
              <option value="">— load fields first —</option>
            </select>
          </div>
          <div class="field">
            <label>Aggregate</label>
            <select name="m_odoo_agg">
              <option value="sum">sum</option>
              <option value="count">count</option>
              <option value="avg">avg</option>
              <option value="max">max</option>
              <option value="min">min</option>
            </select>
          </div>
        </div>
      </div>

      <!-- GPI Hours API config -->
      <div class="gpi-config" style="display:none">
        <div class="source-config-label">Grace Press Hours</div>
        <p class="gpi-not-configured" style="display:none;font-size:0.85rem;color:#ff9090;margin:0 0 0.6rem">
          The GPI API isn't configured on the server. Set <code>GPI_API_URL</code> and <code>GPI_API_TOKEN</code>, then restart QuestLog.
        </p>
        <div class="form-grid">
          <div class="field">
            <label>Hours for</label>
            <select name="m_gpi_period">
              <option value="since">Everything since a date</option>
              <option value="month" selected>This month</option>
              <option value="week">This week (Mon–Sun)</option>
              <option value="day">Today</option>
            </select>
          </div>
          <div class="field gpi-since-field" style="display:none">
            <label>Start date</label>
            <input name="m_gpi_since" type="date" />
          </div>
          <div class="field">
            <label>Hourly rate <span style="color:var(--muted);font-weight:400">(for earnings)</span></label>
            <input name="m_gpi_rate" type="number" step="0.01" min="0" placeholder="e.g. 35" />
          </div>
        </div>
        <p style="font-size:0.78rem;color:var(--muted);margin:0.4rem 0 0">
          The source reports hours. With an hourly rate, the transform becomes <code>value * rate</code> so the metric tracks earnings.
          Weeks and months are US Eastern time.
        </p>
        <div style="margin-top:0.6rem">
          <button type="button" class="btn sm secondary btn-gpi-preview">▶ Preview</button>
          <div class="test-result gpi-preview-result" style="display:none"></div>
        </div>
      </div>

      <!-- Webhook config (no fields needed) -->
      <div class="webhook-config" style="display:none">
        <div class="source-config-label">Webhook Source</div>
        <p style="font-size:0.85rem;color:var(--muted)">
          This metric will accept pushes to
          <code style="background:rgba(255,255,255,0.06);padding:0.1rem 0.4rem;border-radius:4px">
            POST /webhook/metric/{id}
          </code>
          with body <code style="background:rgba(255,255,255,0.06);padding:0.1rem 0.4rem;border-radius:4px">{"value": 42}</code>
          and header <code style="background:rgba(255,255,255,0.06);padding:0.1rem 0.4rem;border-radius:4px">Authorization: Bearer &lt;QUESTLOG_WEBHOOK_TOKEN&gt;</code>
          (the token is in the server's <code>.env</code>).
        </p>
      </div>
    </div>

    <!-- Transform -->
    <div class="form-grid" style="margin-top:0.85rem">
      <div class="field" style="grid-column:1/-1">
        <label>Transform Expression <span style="color:var(--muted);font-weight:400">(optional)</span></label>
        <input name="m_transform" placeholder="value * 35  →  hours × hourly rate" />
      </div>
    </div>

    <!-- Test query -->
    <div class="source-test-area" style="display:none;margin-top:0.75rem">
      <button type="button" class="btn sm secondary btn-test-source">▶ Test Source Query</button>
      <div class="test-result" style="display:none"></div>
    </div>`;
}

function bindMetricBlock(el, idx) {
  // Remove button
  el.querySelector(`[data-remove-metric="${idx}"]`).addEventListener('click', () => {
    el.remove();
    domainBuilders.delete(idx);
  });

  // Source type switcher
  const srcSelect = el.querySelector('.source-type-select');
  srcSelect.addEventListener('change', () => updateSourceConfig(el));

  // Instantiate DomainBuilder for the Odoo domain container
  const dbContainer = el.querySelector('.db-container');
  if (dbContainer) {
    domainBuilders.set(idx, new DomainBuilder(dbContainer, '[]'));
  }

  // Load fields button
  el.querySelector('.btn-load-fields')?.addEventListener('click', () => loadOdooFields(el));

  // Test source button
  el.querySelector('.btn-test-source')?.addEventListener('click', () => testSourceNow(el));

  // GPI: show the start date only for cumulative totals; hourly rate drives the transform
  el.querySelector('[name="m_gpi_period"]').addEventListener('change', () => updateGpiFields(el));
  el.querySelector('[name="m_gpi_rate"]').addEventListener('input', () => {
    const rate = parseFloat(el.querySelector('[name="m_gpi_rate"]').value);
    el.querySelector('[name="m_transform"]').value = rate > 0 ? `value * ${rate}` : '';
  });
  el.querySelector('.btn-gpi-preview').addEventListener('click', () => previewGpi(el));
}

function updateGpiFields(el) {
  const period = el.querySelector('[name="m_gpi_period"]').value;
  el.querySelector('.gpi-since-field').style.display = period === 'since' ? '' : 'none';
}

async function previewGpi(el) {
  const out = el.querySelector('.gpi-preview-result');
  const period = el.querySelector('[name="m_gpi_period"]').value;
  const since  = el.querySelector('[name="m_gpi_since"]').value;
  const rate   = parseFloat(el.querySelector('[name="m_gpi_rate"]').value);
  out.style.display = '';
  out.className = 'test-result gpi-preview-result';
  out.textContent = 'Fetching…';
  try {
    const { hours } = await api.gpiPreview(period, period === 'since' ? since : null);
    out.textContent = rate > 0
      ? `${formatNum(hours, 'h')} × $${rate} = $${(hours * rate).toLocaleString(undefined, { maximumFractionDigits: 2 })}`
      : `${formatNum(hours, 'h')}`;
  } catch (e) {
    out.className = 'test-result gpi-preview-result error';
    out.textContent = e.message;
  }
}

let gpiConfigured = null;
async function checkGpiConfigured(el) {
  if (gpiConfigured === null) {
    try { gpiConfigured = (await api.gpiStatus()).configured; } catch (_) { gpiConfigured = true; }
  }
  el.querySelector('.gpi-not-configured').style.display = gpiConfigured ? 'none' : '';
}

function updateSourceConfig(el) {
  const type = el.querySelector('.source-type-select').value;
  const cfg  = el.querySelector('.source-config');
  const url  = el.querySelector('.url-config');
  const odoo = el.querySelector('.odoo-config');
  const wh   = el.querySelector('.webhook-config');
  const gpi  = el.querySelector('.gpi-config');
  const testArea = el.querySelector('.source-test-area');

  cfg.style.display  = type === 'manual' ? 'none' : '';
  url.style.display  = type === 'url' ? '' : 'none';
  odoo.style.display = type === 'odoo' ? '' : 'none';
  wh.style.display   = type === 'webhook' ? '' : 'none';
  gpi.style.display  = type === 'gpi' ? '' : 'none';
  if (type === 'gpi') {
    updateGpiFields(el);
    checkGpiConfigured(el);
    const unit = el.querySelector('[name="m_unit"]');
    const poll = el.querySelector('[name="m_poll_interval"]');
    if (!unit.value) unit.value = '$';
    if (!poll.value) poll.value = '900';
  }
  testArea.style.display = (type === 'url' || type === 'odoo') ? '' : 'none';
}

async function loadOdooFields(el) {
  const connId = el.querySelector('[name="m_odoo_conn"]').value;
  const model  = el.querySelector('[name="m_odoo_model"]').value.trim();
  if (!connId || !model) {
    showToast('Select a connection and enter a model name first.', 'error');
    return;
  }
  try {
    const fields = await api.odooFields(connId, model);
    const sel    = el.querySelector('[name="m_odoo_field"]');
    sel.innerHTML = fields.map(f => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`).join('');
    showToast(`Loaded ${fields.length} numeric fields.`, 'success');
  } catch (e) {
    showToast(`Load fields failed: ${e.message}`, 'error');
  }
}

async function testSourceNow(el) {
  const resultEl = el.querySelector('.test-result');
  resultEl.style.display = '';
  resultEl.className = 'test-result';
  resultEl.textContent = 'Running…';

  const type      = el.querySelector('.source-type-select').value;
  const transform = el.querySelector('[name="m_transform"]').value.trim();

  try {
    let raw;
    if (type === 'url') {
      // We test by POSTing a temporary metric, but easier: just show config check
      resultEl.textContent = 'URL source: save the quest first, then use the "Test" button on the metric.';
      return;
    }
    if (type === 'odoo') {
      resultEl.textContent = 'Odoo source: save the quest first, then use the "Test" button on the metric.';
      return;
    }
    resultEl.textContent = 'No test available for this source type.';
  } catch (e) {
    resultEl.className = 'test-result error';
    resultEl.textContent = `Error: ${e.message}`;
  }
}

// ── Read metric block payload ──────────────────────────────────
function readMetricBlock(el) {
  const v = (name) => el.querySelector(`[name="${name}"]`)?.value?.trim() ?? '';
  const label  = v('m_label');
  const target = parseFloat(v('m_target'));
  if (!label || isNaN(target)) return null;

  const metric = {
    label,
    target_value: target,
    unit:         v('m_unit') || null,
    current_value: parseFloat(v('m_current')) || 0,
    source_type:  v('m_source_type') || 'manual',
    poll_interval_sec: parseInt(v('m_poll_interval')) || null,
    transform_expression: v('m_transform') || null,
  };

  if (metric.source_type === 'url') {
    const url = v('m_url');
    const jp  = v('m_json_path');
    if (url && jp) {
      let headers = null;
      try { headers = v('m_headers') ? JSON.parse(v('m_headers')) : null; } catch (_) { /* ignore */ }
      metric.source_url = { url, json_path: jp, headers };
    }
  }

  if (metric.source_type === 'odoo') {
    const connId = v('m_odoo_conn');
    const model  = v('m_odoo_model');
    const field  = el.querySelector('[name="m_odoo_field"]')?.value?.trim();
    if (connId && model && field) {
      const idx = parseInt(el.dataset.idx, 10);
      const domainJson = domainBuilders.get(idx)?.toJson() ?? '[]';
      metric.source_odoo = {
        connection_id: parseInt(connId),
        odoo_model: model,
        odoo_domain: domainJson,
        odoo_field: field,
        odoo_aggregate: v('m_odoo_agg') || 'sum',
      };
    }
  }

  if (metric.source_type === 'gpi') {
    const period = v('m_gpi_period') || 'month';
    metric.source_gpi = { period, since_date: period === 'since' ? (v('m_gpi_since') || null) : null };
  }

  return metric;
}

// ── Form submit ────────────────────────────────────────────────
async function handleSubmit(e) {
  e.preventDefault();
  const form = new FormData(document.getElementById('newQuestForm'));

  const deadlineRaw = form.get('deadline');
  const payload = {
    title:       (form.get('title') || '').trim(),
    category:    (form.get('category') || '').trim() || null,
    icon:        (form.get('icon') || '').trim() || null,
    deadline:    deadlineRaw ? new Date(deadlineRaw).toISOString() : null,
    xp_reward:   parseInt(form.get('xp_reward')) || 0,
    description: (form.get('description') || '').trim() || null,
    metrics: [],
  };

  if (!payload.title) {
    showToast('Quest title is required.', 'error');
    return;
  }

  for (const block of document.querySelectorAll('.metric-block')) {
    const m = readMetricBlock(block);
    if (m) payload.metrics.push(m);
  }

  const btn = document.querySelector('[type="submit"]');
  btn.disabled = true;
  btn.textContent = 'Creating…';

  try {
    await api.createQuest(payload);
    window.location.href = '/board';
  } catch (err) {
    showToast(`Failed to create quest: ${err.message}`, 'error');
    btn.disabled = false;
    btn.textContent = 'Create Quest';
  }
}

// ── Boot ───────────────────────────────────────────────────────
async function init() {
  await loadSidebar();

  try {
    odooConnections = await api.listOdooConnections();
  } catch (_) { /* ignore */ }

  document.getElementById('addMetricBtn').addEventListener('click', addMetricBlock);
  document.getElementById('newQuestForm').addEventListener('submit', handleSubmit);

  // Add one metric block by default
  addMetricBlock();
}

init();
