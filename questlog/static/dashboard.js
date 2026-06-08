/* ─── Dashboard logic ─── */

const state = { quests: [], stats: null };

// ── Sidebar stats ──────────────────────────────────────────────
function renderSidebar(stats) {
  document.getElementById('sideLevel').textContent  = stats.level;
  document.getElementById('sideXp').textContent     = stats.total_xp.toLocaleString();
  document.getElementById('sideStreak').textContent = stats.streak;
  const xpInfo = xpToNextLevel(stats.total_xp);
  document.getElementById('sideXpBar').style.width  = `${(xpInfo.pct * 100).toFixed(1)}%`;
}

// ── Quest board ────────────────────────────────────────────────
function renderBoard() {
  const board = document.getElementById('questBoard');
  const summary = document.getElementById('questSummary');
  const quests = state.quests;

  if (!quests.length) {
    board.innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">🗺️</div>
        <p>No quests yet. Ready to begin your adventure?</p>
        <a href="/new-quest" class="btn amber">+ Create your first Quest</a>
      </div>`;
    summary.textContent = '0 quests';
    return;
  }

  const active    = quests.filter(q => q.status === 'active').length;
  const completed = quests.filter(q => q.status === 'completed').length;
  summary.textContent = `${active} active · ${completed} completed`;

  // Group by category
  const groups = {};
  for (const q of quests) {
    const cat = q.category || 'Uncategorized';
    if (!groups[cat]) groups[cat] = [];
    groups[cat].push(q);
  }

  board.innerHTML = Object.entries(groups).map(([cat, qs]) => {
    const color = categoryColor(cat);
    return `
      <div class="category-section">
        <div class="category-header">
          <div class="category-dot" style="background:${color}"></div>
          <span class="category-title">${escapeHtml(cat)}</span>
          <span class="category-count">${qs.length}</span>
        </div>
        <div class="quest-grid">
          ${qs.map(questCardHtml).join('')}
        </div>
      </div>`;
  }).join('');
}

function questCardHtml(q) {
  const progress = Math.min(100, Math.max(0, q.progress_pct || 0));
  const color    = categoryColor(q.category);
  const badge    = statusBadge(q);
  const dl       = deadlineText(q.deadline);

  const chips = q.metrics.map(m => `
    <span class="metric-chip">
      ${srcBadgeHtml(m.source_type)}
      <span>${escapeHtml(m.label)}: ${formatNum(m.current_value, m.unit)} / ${formatNum(m.target_value, m.unit)}</span>
    </span>`).join('');

  return `
    <a class="quest-card" href="/quest/${q.id}" style="border-left-color:${color}" data-quest-id="${q.id}" id="qcard-${q.id}">
      <div class="quest-card-top">
        <span class="quest-icon">${escapeHtml(q.icon || '🎯')}</span>
        <div class="quest-badges">
          <span class="badge ${badge.cls}">${badge.text}</span>
          ${q.xp_reward ? `<span class="badge" style="background:var(--amber-dim);color:var(--amber)">${q.xp_reward} XP</span>` : ''}
        </div>
        <div class="quest-card-actions">
          <button class="btn sm danger" data-delete="${q.id}" title="Delete quest">🗑</button>
        </div>
      </div>
      <div class="quest-title">${escapeHtml(q.title)}</div>
      ${q.description ? `<div class="quest-desc">${escapeHtml(q.description)}</div>` : ''}
      ${chips ? `<div class="metric-chips">${chips}</div>` : ''}
      <div class="quest-progress-wrap">
        <div class="progress-bar-track">
          <div class="progress-bar-fill" id="qbar-${q.id}" style="width:${progress.toFixed(1)}%"></div>
        </div>
      </div>
      <div class="quest-footer">
        <span class="quest-xp">+${q.xp_reward} XP</span>
        <span>${progress.toFixed(0)}%</span>
        ${dl ? `<span class="quest-deadline${dl.overdue ? ' overdue' : ''}">${dl.text}</span>` : ''}
      </div>
    </a>`;
}

// ── Load data ──────────────────────────────────────────────────
async function loadDashboard() {
  const [quests, stats] = await Promise.all([api.listQuests(), api.userStats()]);
  state.quests = quests;
  state.stats  = stats;
  renderBoard();
  renderSidebar(stats);
}

// ── Delete quest ───────────────────────────────────────────────
async function handleDelete(questId) {
  try {
    await api.deleteQuest(questId);
    await loadDashboard();
    showToast('Quest deleted.', 'success');
  } catch (e) {
    showToast(`Delete failed: ${e.message}`, 'error');
  }
}

// ── SSE live update handler ────────────────────────────────────
function onLiveUpdate(event) {
  const card = document.getElementById(`qcard-${event.quest_id}`);
  const bar  = document.getElementById(`qbar-${event.quest_id}`);
  if (bar) {
    const pct = Math.min(100, Math.max(0, event.quest_progress || 0));
    bar.style.width = `${pct.toFixed(1)}%`;
    bar.classList.remove('glowing');
    // force reflow to restart animation
    void bar.offsetWidth;
    bar.classList.add('glowing');
  }
  if (card) {
    card.classList.remove('updated');
    void card.offsetWidth;
    card.classList.add('updated');
  }

  // Check for quest completion
  loadDashboard().then(() => {
    const quest = state.quests.find(q => q.id === event.quest_id);
    if (quest && quest.status === 'completed') {
      fireConfetti();
    }
  });
}

// ── Confetti ───────────────────────────────────────────────────
function fireConfetti() {
  if (typeof confetti === 'undefined') return;
  const colors = ['#f5a623', '#f7c948', '#4f8ef7', '#3cc47a', '#9b5de5', '#ff6b6b', '#fff'];
  confetti({ particleCount: 80, angle: 60, spread: 55, origin: { x: 0, y: 0.65 }, colors });
  confetti({ particleCount: 80, angle: 120, spread: 55, origin: { x: 1, y: 0.65 }, colors });
  setTimeout(() => {
    confetti({ particleCount: 100, spread: 100, startVelocity: 45, origin: { x: 0.5, y: 0.4 }, colors });
  }, 250);
  setTimeout(() => {
    confetti({ particleCount: 60, spread: 160, startVelocity: 10, gravity: 0.4,
      ticks: 300, origin: { x: 0.5, y: 0 }, colors });
  }, 500);
}

// ── Boot ───────────────────────────────────────────────────────
async function init() {
  document.getElementById('refreshBtn').addEventListener('click', async () => {
    try {
      await loadDashboard();
      showToast('Dashboard refreshed.', 'success');
    } catch (e) {
      showToast(`Refresh failed: ${e.message}`, 'error');
    }
  });

  document.getElementById('questBoard').addEventListener('click', (e) => {
    const deleteBtn = e.target.closest('[data-delete]');
    if (deleteBtn) {
      e.preventDefault();
      e.stopPropagation();
      handleDelete(Number(deleteBtn.dataset.delete));
    }
  });

  try {
    await loadDashboard();
  } catch (e) {
    showToast(`Failed to load dashboard: ${e.message}`, 'error');
  }

  setupSSE(onLiveUpdate);
}

init();
