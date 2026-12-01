/* ─── Odoo Settings page logic ─── */

let connections = [];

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

// ── Connection list ────────────────────────────────────────────
async function loadConnections() {
  try {
    connections = await api.listOdooConnections();
  } catch (e) {
    connections = [];
  }
  renderConnectionList();
  renderMbSelect();
  updateModelBrowserVisibility();
  renderQueryTester();
}

function renderConnectionList() {
  const el = document.getElementById('connectionList');
  if (!connections.length) {
    el.innerHTML = '<p style="color:var(--muted)">No Odoo connections saved yet.</p>';
    return;
  }
  el.innerHTML = connections.map(c => `
    <div class="connection-item" id="conn-${c.id}">
      <div class="connection-info">
        <div class="connection-name">🔗 ${escapeHtml(c.name)}</div>
        <div class="connection-details">${escapeHtml(c.url)} · ${escapeHtml(c.db)} · ${escapeHtml(c.user)}</div>
      </div>
      <div class="connection-actions">
        <button class="btn sm secondary" data-test-conn="${c.id}">Test</button>
        <button class="btn sm danger" data-delete-conn="${c.id}" title="Delete connection">🗑</button>
        <div id="test-result-${c.id}" class="test-result" style="display:none;padding:0.3rem 0.6rem;font-size:0.78rem"></div>
      </div>
    </div>`).join('');
}

function renderMbSelect() {
  const sel = document.getElementById('mbConnSelect');
  sel.innerHTML = '<option value="">— Select connection —</option>' +
    connections.map(c => `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join('');
}

function updateModelBrowserVisibility() {
  document.getElementById('modelBrowserPanel').style.display = connections.length ? '' : 'none';
}

// ── Test connection ────────────────────────────────────────────
async function testConnection(connId) {
  const resultEl = document.getElementById(`test-result-${connId}`);
  resultEl.style.display = '';
  resultEl.className = 'test-result';
  resultEl.textContent = 'Testing…';
  try {
    const res = await api.testOdooConnection(connId);
    resultEl.textContent = `✅ Odoo ${res.version} (uid ${res.uid})`;
    showToast('Connection OK!', 'success');
  } catch (e) {
    resultEl.className = 'test-result error';
    resultEl.textContent = `❌ ${e.message}`;
  }
}

// ── Delete connection ──────────────────────────────────────────
async function deleteConnection(connId) {
  const conn = connections.find(c => c.id === connId);
  if (!conn || !confirm(`Delete Odoo connection "${conn.name}"? Its saved API key will be removed.`)) return;
  try {
    await api.deleteOdooConnection(connId);
    await loadConnections();
    showToast('Connection deleted.', 'success');
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ── Add connection form ────────────────────────────────────────
async function handleAddConn(e) {
  e.preventDefault();
  const form = new FormData(document.getElementById('addConnForm'));
  const payload = {
    name:    (form.get('name') || '').trim(),
    url:     (form.get('url') || '').trim().replace(/\/$/, ''),
    db:      (form.get('db') || '').trim(),
    user:    (form.get('user') || '').trim(),
    api_key: (form.get('api_key') || '').trim(),
  };
  if (!payload.name || !payload.url || !payload.db || !payload.user || !payload.api_key) {
    showToast('All fields are required.', 'error');
    return;
  }
  const btn = document.querySelector('#addConnForm [type="submit"]');
  btn.disabled = true;
  btn.textContent = 'Saving…';
  try {
    await api.createOdooConnection(payload);
    document.getElementById('addConnForm').reset();
    await loadConnections();
    showToast('Connection saved.', 'success');
    // close details
    document.querySelector('details')?.removeAttribute('open');
  } catch (err) {
    showToast(`Failed: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Save Connection';
  }
}

// ── Model browser ──────────────────────────────────────────────
async function loadModels() {
  const connId = document.getElementById('mbConnSelect').value;
  if (!connId) { showToast('Select a connection first.', 'error'); return; }
  const el = document.getElementById('modelList');
  el.innerHTML = '<p style="color:var(--muted)">Loading models…</p>';
  try {
    const models = await api.odooModels(connId);
    el.innerHTML = models.map(m =>
      `<div style="padding:0.3rem 0;border-bottom:1px solid var(--panel-border)">
        <code style="color:var(--primary)">${escapeHtml(m.model)}</code>
        <span style="color:var(--muted);font-size:0.8rem"> — ${escapeHtml(m.name)}</span>
      </div>`).join('');
    showToast(`${models.length} models loaded.`, 'success');
  } catch (e) {
    el.innerHTML = `<p style="color:var(--danger)">Error: ${escapeHtml(e.message)}</p>`;
  }
}

// ── Query tester ───────────────────────────────────────────────
let _qtDomainBuilder = null;

function renderQueryTester() {
  const panel = document.getElementById('queryTesterPanel');
  if (!panel) return;
  if (!connections.length) { panel.style.display = 'none'; return; }
  panel.style.display = '';

  const connOptions = connections.map(c =>
    `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join('');

  panel.innerHTML = `
    <p class="panel-title">Query Tester</p>
    <p style="font-size:0.85rem;color:var(--muted);margin:0 0 1rem">
      Run a raw Odoo query to inspect what values are returned before saving a metric.
      The result shows the full Odoo response alongside sample records.
    </p>
    <div class="form-grid">
      <div class="field">
        <label>Connection</label>
        <select id="qtConn">${connOptions}</select>
      </div>
      <div class="field">
        <label>Model</label>
        <input id="qtModel" placeholder="account.analytic.line" />
      </div>
      <div class="field" style="grid-column:1/-1">
        <label>Domain Filters</label>
        <div id="qtDomainBuilder"></div>
      </div>
      <div class="field">
        <label>Field</label>
        <div style="display:flex;gap:0.4rem">
          <input id="qtField" placeholder="unit_amount" style="flex:1" />
          <button type="button" class="btn sm secondary" id="qtLoadFields">Load ▾</button>
        </div>
      </div>
      <div class="field">
        <label>Aggregate</label>
        <select id="qtAgg">
          <option value="sum">sum</option>
          <option value="count">count</option>
          <option value="avg">avg</option>
          <option value="max">max</option>
          <option value="min">min</option>
        </select>
      </div>
    </div>
    <div style="margin-top:0.85rem;display:flex;gap:0.5rem;align-items:center">
      <button class="btn primary" id="qtRun">▶ Run Query</button>
      <span id="qtStatus" style="font-size:0.85rem;color:var(--muted)"></span>
    </div>
    <div id="qtResult" style="margin-top:1rem"></div>`;

  // Instantiate domain builder
  _qtDomainBuilder = new DomainBuilder(document.getElementById('qtDomainBuilder'), '[]');

  // Load fields
  panel.querySelector('#qtLoadFields').addEventListener('click', async () => {
    const connId = document.getElementById('qtConn').value;
    const model  = document.getElementById('qtModel').value.trim();
    if (!connId || !model) { showToast('Select connection and enter model first.', 'error'); return; }
    try {
      const fields = await api.odooFields(connId, model);
      const sel = document.getElementById('qtField');
      // Replace text input with a select
      const newSel = document.createElement('select');
      newSel.id = 'qtField';
      newSel.style.flex = '1';
      newSel.innerHTML = fields.map(f => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`).join('');
      sel.replaceWith(newSel);
      showToast(`${fields.length} fields loaded.`, 'success');
    } catch (e) { showToast(e.message, 'error'); }
  });

  // Run query
  panel.querySelector('#qtRun').addEventListener('click', runQueryTest);
}

async function runQueryTest() {
  const connId = document.getElementById('qtConn').value;
  const model  = document.getElementById('qtModel').value.trim();
  const domain = _qtDomainBuilder ? _qtDomainBuilder.toJson() : '[]';
  const field  = document.getElementById('qtField').value.trim();
  const agg    = document.getElementById('qtAgg').value;

  if (!connId || !model || !field) {
    showToast('Connection, model, and field are required.', 'error');
    return;
  }

  const statusEl = document.getElementById('qtStatus');
  const resultEl = document.getElementById('qtResult');
  statusEl.textContent = 'Running…';
  resultEl.innerHTML   = '';

  try {
    const data = await api.odooRunQuery(connId, { model, domain, field, aggregate: agg });
    statusEl.textContent = '✅ Done';
    resultEl.innerHTML   = renderQueryResult(data);
  } catch (e) {
    statusEl.textContent = '';
    resultEl.innerHTML   = `<div class="test-result error">❌ ${escapeHtml(e.message)}</div>`;
  }
}

function renderQueryResult(d) {
  const sampleRows = (d.sample_records || []).map(r => {
    const val = r[d.field];
    return `<tr>
      <td style="padding:0.25rem 0.5rem;border-bottom:1px solid var(--panel-border)">${r.id ?? '—'}</td>
      <td style="padding:0.25rem 0.5rem;border-bottom:1px solid var(--panel-border);font-family:monospace;color:var(--amber)">${val ?? 'null'}</td>
    </tr>`;
  }).join('');

  return `
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.75rem;margin-bottom:0.75rem">
      <div style="background:rgba(255,255,255,0.03);border:1px solid var(--panel-border);border-radius:8px;padding:0.75rem">
        <div style="font-size:0.75rem;color:var(--muted);text-transform:uppercase;letter-spacing:0.08em;margin-bottom:0.3rem">Computed Value</div>
        <div style="font-size:1.6rem;font-family:monospace;font-weight:700;color:var(--amber)">
          ${d.computed_value != null ? Number(d.computed_value).toLocaleString(undefined, {maximumFractionDigits: 4}) : '—'}
        </div>
      </div>
      <div style="background:rgba(255,255,255,0.03);border:1px solid var(--panel-border);border-radius:8px;padding:0.75rem">
        <div style="font-size:0.75rem;color:var(--muted);text-transform:uppercase;letter-spacing:0.08em;margin-bottom:0.3rem">Matching Records</div>
        <div style="font-size:1.6rem;font-family:monospace;font-weight:700">${d.total_matching_records ?? '—'}</div>
      </div>
    </div>

    ${d.read_group_error ? `
      <div class="test-result error" style="margin-bottom:0.75rem">
        ⚠️ read_group error (fell back to search_read): ${escapeHtml(d.read_group_error)}
      </div>` : ''}

    ${d.read_group_result != null ? `
      <details style="margin-bottom:0.75rem">
        <summary>read_group raw response</summary>
        <pre style="background:rgba(0,0,0,0.3);border-radius:6px;padding:0.75rem;font-size:0.78rem;overflow-x:auto;color:#cdd9f5;max-height:200px">${escapeHtml(JSON.stringify(d.read_group_result, null, 2))}</pre>
      </details>` : ''}

    ${sampleRows ? `
      <details open>
        <summary>Sample records (up to 20 of ${d.total_matching_records})</summary>
        <div style="overflow-x:auto">
          <table style="width:100%;font-size:0.82rem;border-collapse:collapse">
            <thead>
              <tr>
                <th style="text-align:left;padding:0.25rem 0.5rem;color:var(--muted)">ID</th>
                <th style="text-align:left;padding:0.25rem 0.5rem;color:var(--muted)">${escapeHtml(d.field)}</th>
              </tr>
            </thead>
            <tbody>${sampleRows}</tbody>
          </table>
        </div>
      </details>` : '<p style="color:var(--muted);font-size:0.85rem">No records match the domain filter.</p>'}
  `;
}

// ── Boot ───────────────────────────────────────────────────────
async function init() {
  await Promise.all([loadSidebar(), loadConnections()]);

  document.getElementById('connectionList').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-test-conn]');
    if (btn) testConnection(parseInt(btn.dataset.testConn, 10));
    const del = e.target.closest('[data-delete-conn]');
    if (del) deleteConnection(parseInt(del.dataset.deleteConn, 10));
  });

  document.getElementById('addConnForm').addEventListener('submit', handleAddConn);
  document.getElementById('btnLoadModels').addEventListener('click', loadModels);
}

init();
