/* ─── Quest Detail page logic ─── */

const questId = parseInt(window.location.pathname.split('/').pop(), 10);
let quest = null;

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

// ── Sparkline SVG ──────────────────────────────────────────────
function sparklineSvg(history, color) {
  if (!history || history.length < 2) {
    return '<svg viewBox="0 0 100 50"><text x="50" y="28" text-anchor="middle" font-size="10" fill="#8a95ae">No history</text></svg>';
  }
  const vals   = history.map(h => h.value);
  const minV   = Math.min(...vals);
  const maxV   = Math.max(...vals);
  const range  = maxV - minV || 1;
  const W = 100, H = 50, pad = 4;

  const points = vals.map((v, i) => {
    const x = pad + (i / (vals.length - 1)) * (W - pad * 2);
    const y = pad + (1 - (v - minV) / range) * (H - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');

  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <polyline points="${points}" fill="none" stroke="${escapeHtml(color)}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" opacity="0.85"/>
    <circle cx="${points.split(' ').pop().split(',')[0]}" cy="${points.split(' ').pop().split(',')[1]}" r="2.5" fill="${escapeHtml(color)}"/>
  </svg>`;
}

// ── Render quest ───────────────────────────────────────────────
async function renderQuest() {
  quest = await api.getQuest(questId);
  const color   = categoryColor(quest.category);
  const badge   = statusBadge(quest);
  const dl      = deadlineText(quest.deadline);
  const progress = Math.min(100, Math.max(0, quest.progress_pct || 0));

  // Actions toolbar
  document.getElementById('questActions').innerHTML = `
    <button class="btn secondary sm" id="btnEdit">✏️ Edit</button>
    <button class="btn secondary sm" id="btnAbandon" ${quest.status === 'abandoned' ? 'disabled' : ''}>
      ${quest.status === 'abandoned' ? '💀 Abandoned' : '💀 Abandon'}
    </button>`;

  document.getElementById('btnAbandon').addEventListener('click', async () => {
    try {
      await api.updateQuest(questId, { status: 'abandoned' });
      await renderQuest();
    } catch (e) { showToast(e.message, 'error'); }
  });

  document.getElementById('btnEdit').addEventListener('click', () => openEditModal());


  // Fetch metric histories in parallel
  const histories = await Promise.all(
    quest.metrics.map(m => api.metricHistory(m.id).catch(() => []))
  );

  const metricsHtml = quest.metrics.map((m, i) => metricCardHtml(m, histories[i], color)).join('');

  document.getElementById('questDetail').innerHTML = `
    <div class="detail-header" style="border-left:4px solid ${color};padding-left:1rem">
      <span class="detail-icon">${escapeHtml(quest.icon || '🎯')}</span>
      <div style="flex:1">
        <h1 style="margin:0 0 0.25rem;font-size:1.5rem">${escapeHtml(quest.title)}</h1>
        <div class="detail-meta">
          <span class="badge ${badge.cls}">${badge.text}</span>
          ${quest.category ? `<span class="badge" style="background:rgba(255,255,255,0.06);color:var(--muted)">${escapeHtml(quest.category)}</span>` : ''}
          <span class="badge" style="background:var(--amber-dim);color:var(--amber)">${quest.xp_reward} XP</span>
          ${dl ? `<span class="badge ${dl.overdue ? 'status-overdue' : ''}">${dl.text}</span>` : ''}
        </div>
        ${quest.description ? `<p style="color:var(--muted);margin:0.5rem 0 0;font-size:0.9rem">${escapeHtml(quest.description)}</p>` : ''}
        <div class="detail-progress-bar-track">
          <div class="detail-progress-bar-fill" id="detailBar" style="width:${progress.toFixed(1)}%"></div>
        </div>
        <div class="progress-label">${progress.toFixed(1)}% complete</div>
      </div>
    </div>

    ${quest.status === 'completed' ? `
      <div class="panel" style="border-color:rgba(60,196,122,0.3);background:rgba(60,196,122,0.06);margin-top:1rem">
        <p style="margin:0;color:var(--success);font-weight:600">✅ Quest completed! +${quest.xp_awarded} XP awarded.</p>
      </div>` : ''}

    <h2 style="font-size:0.8rem;font-weight:700;letter-spacing:0.09em;text-transform:uppercase;color:var(--muted);margin:1.5rem 0 0.75rem">Metrics</h2>

    <div class="metrics-grid" id="metricsGrid">
      ${metricsHtml || '<p style="color:var(--muted)">No metrics on this quest.</p>'}
    </div>

    <h2 style="font-size:0.8rem;font-weight:700;letter-spacing:0.09em;text-transform:uppercase;color:var(--muted);margin:1.5rem 0 0.75rem">Details</h2>
    <div class="panel">
      <div style="font-size:0.85rem;color:var(--muted);display:grid;grid-template-columns:auto 1fr;gap:0.4rem 1.5rem">
        <span>Created</span>
        <span>${new Date(quest.created_at).toLocaleDateString()}</span>
        ${quest.completed_at ? `<span>Completed</span><span>${new Date(quest.completed_at).toLocaleDateString()}</span>` : ''}
        ${quest.deadline ? `<span>Deadline</span><span>${new Date(quest.deadline).toLocaleDateString()}</span>` : ''}
      </div>
    </div>`;

  // Bind log-metric forms
  document.getElementById('metricsGrid').addEventListener('submit', handleLogSubmit);
  document.getElementById('metricsGrid').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-edit-metric]');
    if (btn) {
      const metricId = parseInt(btn.dataset.editMetric, 10);
      const metric = quest.metrics.find(m => m.id === metricId);
      if (metric) openEditMetricModal(metric);
    }
  });
}

// ── Edit Metric modal ──────────────────────────────────────────
function openEditMetricModal(metric) {
  document.getElementById('editMetricModal')?.remove();

  const overlay = document.createElement('div');
  overlay.id = 'editMetricModal';
  overlay.style.cssText = `
    position:fixed;inset:0;z-index:200;display:flex;align-items:center;justify-content:center;
    background:rgba(0,0,0,0.65);backdrop-filter:blur(4px);padding:1rem;`;

  // Build shell via innerHTML (no user data here, all static)
  overlay.innerHTML = `
    <div style="background:var(--panel);border:1px solid var(--panel-border);border-radius:14px;
                padding:1.5rem;width:100%;max-width:520px;max-height:90vh;overflow-y:auto">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1.25rem">
        <h2 style="margin:0;font-size:1.1rem">Edit Metric</h2>
        <button id="closeMetricModal" class="btn ghost sm">✕</button>
      </div>
      <form id="editMetricForm">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1">
            <label>Label</label>
            <input id="emLabel" name="label" required maxlength="120" />
          </div>
          <div class="field">
            <label>Target Value</label>
            <input id="emTarget" name="target_value" type="number" step="any" required />
          </div>
          <div class="field">
            <label>Unit</label>
            <input id="emUnit" name="unit" maxlength="20" placeholder="$, km, words…" />
          </div>
          <div class="field" style="grid-column:1/-1">
            <label>Transform Expression</label>
            <input id="emTransform" name="transform_expression" placeholder="e.g. value * 35" />
            <span style="font-size:0.78rem;color:var(--muted);margin-top:0.2rem">
              Use <code>value</code> as the raw number. Operators: + − * / round() abs()
            </span>
          </div>
          <div class="field">
            <label>Poll Interval (sec)</label>
            <input id="emPoll" name="poll_interval_sec" type="number" min="30" step="1" placeholder="e.g. 900" />
          </div>
        </div>
        <div class="form-actions" style="margin-top:1rem">
          <button type="submit" class="btn amber">Save Metric</button>
          <button type="button" id="cancelMetricEdit" class="btn ghost">Cancel</button>
          <button type="button" id="deleteMetric" class="btn danger" style="margin-left:auto">🗑 Delete</button>
        </div>
      </form>
    </div>`;

  // Set input values via DOM (safe — no HTML encoding issues with *, <, >, etc.)
  overlay.querySelector('#emLabel').value     = metric.label ?? '';
  overlay.querySelector('#emTarget').value    = metric.target_value ?? '';
  overlay.querySelector('#emUnit').value      = metric.unit ?? '';
  overlay.querySelector('#emTransform').value = metric.transform_expression ?? '';
  overlay.querySelector('#emPoll').value      = metric.poll_interval_sec ?? '';

  document.body.appendChild(overlay);

  overlay.querySelector('#closeMetricModal').addEventListener('click', () => overlay.remove());
  overlay.querySelector('#cancelMetricEdit').addEventListener('click', () => overlay.remove());
  overlay.addEventListener('click', (e) => { if (e.target === overlay) overlay.remove(); });
  overlay.querySelector('#editMetricForm').addEventListener('submit', (e) => handleEditMetricSubmit(e, metric.id));
  overlay.querySelector('#deleteMetric').addEventListener('click', () => handleDeleteMetric(metric));
  overlay.querySelector('#emLabel').focus();
}

async function handleEditMetricSubmit(e, metricId) {
  e.preventDefault();
  const form = e.target;
  const payload = {
    label:                 form.querySelector('#emLabel').value.trim(),
    target_value:          parseFloat(form.querySelector('#emTarget').value),
    unit:                  form.querySelector('#emUnit').value.trim() || null,
    transform_expression:  form.querySelector('#emTransform').value.trim() || null,
    poll_interval_sec:     parseInt(form.querySelector('#emPoll').value) || null,
  };

  const btn = form.querySelector('[type="submit"]');
  btn.disabled = true;
  btn.textContent = 'Saving…';

  try {
    await api.updateMetric(metricId, payload);
    document.getElementById('editMetricModal')?.remove();
    await renderQuest();
    showToast('Metric updated.', 'success');
  } catch (err) {
    showToast(`Save failed: ${err.message}`, 'error');
    btn.disabled = false;
    btn.textContent = 'Save Metric';
  }
}

async function handleDeleteMetric(metric) {
  if (!confirm(`Delete metric "${metric.label}" and its history? This can't be undone.`)) return;
  try {
    await api.deleteMetric(metric.id);
    document.getElementById('editMetricModal')?.remove();
    await Promise.all([renderQuest(), loadSidebar()]);
    showToast('Metric deleted.', 'success');
  } catch (err) {
    showToast(`Delete failed: ${err.message}`, 'error');
  }
}

// ── Edit Quest modal ───────────────────────────────────────────
function openEditModal() {
  // Remove existing modal if any
  document.getElementById('editModal')?.remove();

  const deadlineVal = quest.deadline
    ? new Date(new Date(quest.deadline).getTime() - new Date().getTimezoneOffset() * 60000)
        .toISOString().slice(0, 16)
    : '';

  const modal = document.createElement('div');
  modal.id = 'editModal';
  modal.style.cssText = `
    position:fixed;inset:0;z-index:200;display:flex;align-items:center;justify-content:center;
    background:rgba(0,0,0,0.65);backdrop-filter:blur(4px);padding:1rem;`;
  modal.innerHTML = `
    <div style="background:var(--panel);border:1px solid var(--panel-border);border-radius:14px;
                padding:1.5rem;width:100%;max-width:560px;max-height:90vh;overflow-y:auto">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1.25rem">
        <h2 style="margin:0;font-size:1.1rem">Edit Quest</h2>
        <button id="closeModal" class="btn ghost sm">✕</button>
      </div>
      <form id="editQuestForm">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1">
            <label>Title</label>
            <input id="eqTitle" name="title" required maxlength="120" />
          </div>
          <div class="field">
            <label>Category</label>
            <select id="eqCategory" name="category">
              <option value="">— None —</option>
              ${['Finance','Health','Work','Creative','Other'].map(c =>
                `<option value="${c}" ${quest.category === c ? 'selected' : ''}>${c}</option>`).join('')}
            </select>
          </div>
          <div class="field">
            <label>Icon (emoji)</label>
            <input id="eqIcon" name="icon" maxlength="8" />
          </div>
          <div class="field">
            <label>Deadline</label>
            <input id="eqDeadline" name="deadline" type="datetime-local" />
          </div>
          <div class="field">
            <label>XP Reward</label>
            <input id="eqXp" name="xp_reward" type="number" min="0" />
          </div>
          <div class="field">
            <label>Status</label>
            <select id="eqStatus" name="status">
              <option value="active">🔥 Active</option>
              <option value="completed">✅ Completed</option>
              <option value="abandoned">💀 Abandoned</option>
            </select>
          </div>
          <div class="field" style="grid-column:1/-1">
            <label>Description</label>
            <textarea id="eqDesc" name="description" rows="3"></textarea>
          </div>
        </div>
        <div class="form-actions" style="margin-top:1rem">
          <button type="submit" class="btn amber">Save Changes</button>
          <button type="button" id="cancelEdit" class="btn ghost">Cancel</button>
        </div>
      </form>
    </div>`;

  // Set values via DOM — no HTML-encoding risk for special chars
  modal.querySelector('#eqTitle').value       = quest.title ?? '';
  modal.querySelector('#eqIcon').value        = quest.icon ?? '';
  modal.querySelector('#eqXp').value          = quest.xp_reward ?? 0;
  modal.querySelector('#eqStatus').value      = quest.status ?? 'active';
  modal.querySelector('#eqDesc').value        = quest.description ?? '';
  modal.querySelector('#eqDeadline').value    = deadlineVal;

  document.body.appendChild(modal);
  modal.querySelector('#closeModal').addEventListener('click', () => modal.remove());
  modal.querySelector('#cancelEdit').addEventListener('click', () => modal.remove());
  modal.addEventListener('click', (e) => { if (e.target === modal) modal.remove(); });
  modal.querySelector('#editQuestForm').addEventListener('submit', handleEditSubmit);
  modal.querySelector('[name="title"]').focus();
}

async function handleEditSubmit(e) {
  e.preventDefault();
  const form = e.target;
  const deadlineRaw = form.querySelector('#eqDeadline').value;
  const payload = {
    title:       form.querySelector('#eqTitle').value.trim(),
    category:    form.querySelector('#eqCategory').value.trim() || null,
    icon:        form.querySelector('#eqIcon').value.trim() || null,
    deadline:    deadlineRaw ? new Date(deadlineRaw).toISOString() : null,
    xp_reward:   parseInt(form.querySelector('#eqXp').value) || 0,
    description: form.querySelector('#eqDesc').value.trim() || null,
    status:      form.querySelector('#eqStatus').value,
  };

  const btn = e.target.querySelector('[type="submit"]');
  btn.disabled = true;
  btn.textContent = 'Saving…';

  try {
    await api.updateQuest(questId, payload);
    document.getElementById('editModal')?.remove();
    await renderQuest();
    showToast('Quest updated.', 'success');
  } catch (err) {
    showToast(`Save failed: ${err.message}`, 'error');
    btn.disabled = false;
    btn.textContent = 'Save Changes';
  }
}

function metricCardHtml(m, history, catColor) {
  const pct    = m.target_value > 0 ? Math.min(100, (m.current_value / m.target_value) * 100) : 0;
  const latest = history[history.length - 1];
  const hasRaw = latest && latest.raw_value !== latest.value;
  const spark  = sparklineSvg(history, catColor);

  return `
    <div class="metric-card" id="mcard-${m.id}">
      <div class="metric-card-top">
        <span class="metric-label">${escapeHtml(m.label)}</span>
        ${srcBadgeHtml(m.source_type)}
      </div>

      <div style="display:flex;align-items:baseline;gap:0.4rem">
        <span class="metric-value">${formatNum(m.current_value, m.unit)}</span>
        <span class="metric-target">/ ${formatNum(m.target_value, m.unit)}</span>
      </div>

      <div class="progress-bar-track" style="margin:0.6rem 0">
        <div class="progress-bar-fill" id="mbar-${m.id}" style="width:${pct.toFixed(1)}%"></div>
      </div>

      ${history.length > 1 ? `<div class="sparkline-wrap">${spark}</div>` : ''}

      ${hasRaw ? `
        <div class="transform-preview">
          Raw: ${formatNum(latest.raw_value, null)} → Transformed: ${formatNum(latest.value, m.unit)}
        </div>` : ''}

      <div class="metric-footer">
        <span>${pct.toFixed(0)}%</span>
        ${m.last_polled_at ? `<span>Polled ${timeAgo(m.last_polled_at)}</span>` : ''}
        ${m.poll_interval_sec ? `<span>Every ${m.poll_interval_sec}s</span>` : ''}
      </div>

      ${m.source_type === 'manual' ? `
        <form class="log-form" data-metric-id="${m.id}">
          <input type="number" step="any" placeholder="Log value" required />
          <button type="submit" class="btn sm primary">Log</button>
        </form>` : m.source_type === 'webhook' ? `
        <div class="transform-preview">
          Push updates: <code>POST /webhook/metric/${m.id}</code> with <code>{"value": …}</code>
          and <code>Authorization: Bearer &lt;token&gt;</code>
        </div>` : `
        <form class="log-form" data-metric-id="${m.id}" data-test>
          <button type="submit" class="btn sm secondary" style="width:100%">▶ Refresh from source</button>
        </form>`}
      <button type="button" class="btn sm ghost" style="width:100%;margin-top:0.4rem" data-edit-metric="${m.id}">✏️ Edit Metric</button>
    </div>`;
}

function timeAgo(dateStr) {
  const diff = Date.now() - new Date(dateStr).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
}

// ── Log / test form handler ────────────────────────────────────
async function handleLogSubmit(e) {
  const form = e.target.closest('.log-form');
  if (!form) return;
  e.preventDefault();

  const metricId = parseInt(form.dataset.metricId, 10);
  const isTest   = 'test' in form.dataset;

  try {
    if (isTest) {
      await api.testMetric(metricId);
      showToast('Metric refreshed from source.', 'success');
    } else {
      const input = form.querySelector('input[type="number"]');
      await api.logMetric(metricId, parseFloat(input.value));
      input.value = '';
      showToast('Progress logged.', 'success');
    }
    await renderQuest();
  } catch (err) {
    showToast(`Error: ${err.message}`, 'error');
  }
}

// ── Completion confetti ────────────────────────────────────────
function fireCompletionConfetti() {
  if (typeof confetti === 'undefined') return;
  const colors = ['#f5a623', '#f7c948', '#4f8ef7', '#3cc47a', '#9b5de5', '#ff6b6b', '#fff'];

  // Left cannon
  confetti({ particleCount: 80, angle: 60, spread: 55, origin: { x: 0, y: 0.65 }, colors });
  // Right cannon
  confetti({ particleCount: 80, angle: 120, spread: 55, origin: { x: 1, y: 0.65 }, colors });

  // Delayed center burst
  setTimeout(() => {
    confetti({ particleCount: 120, spread: 100, startVelocity: 45, origin: { x: 0.5, y: 0.4 }, colors });
  }, 250);

  // Gravity-fall shower from top
  setTimeout(() => {
    confetti({ particleCount: 60, spread: 160, startVelocity: 10, gravity: 0.4,
      ticks: 300, origin: { x: 0.5, y: 0 }, colors });
  }, 500);

  // Final double cannon
  setTimeout(() => {
    confetti({ particleCount: 60, angle: 60, spread: 60, origin: { x: 0, y: 0.7 }, colors });
    confetti({ particleCount: 60, angle: 120, spread: 60, origin: { x: 1, y: 0.7 }, colors });
  }, 800);
}

// ── SSE live handler ───────────────────────────────────────────
function onLiveUpdate(event) {
  if (event.quest_id !== questId) return;
  renderQuest().then(() => {
    if (quest && quest.status === 'completed') {
      fireCompletionConfetti();
    }
  });
}

// ── Boot ───────────────────────────────────────────────────────
async function init() {
  if (!questId) {
    document.getElementById('questDetail').innerHTML = '<p style="color:var(--danger)">Invalid quest ID.</p>';
    return;
  }
  await Promise.all([loadSidebar(), renderQuest()]).catch(e => {
    document.getElementById('questDetail').innerHTML = `<p style="color:var(--danger)">Failed to load: ${escapeHtml(e.message)}</p>`;
  });
  setupSSE(onLiveUpdate);
}

init();
