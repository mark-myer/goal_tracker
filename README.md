# QuestLog (goal_tracker)

QuestLog is a FastAPI + SQLite goal-tracker app with quests, metrics, XP/leveling, webhook updates, Odoo integration, and SSE live updates.

## Prerequisites

- Python 3.11+ (3.12 tested)
- `pip`
- Linux/macOS shell (or equivalent on Windows)

## 1) Install

```bash
git clone https://github.com/mark-myer/goal_tracker.git
cd goal_tracker
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## 2) Configure environment

QuestLog reads configuration from environment variables:

- `DATABASE_URL` (optional)  
  Default: `sqlite:///./questlog.db`
- `ENCRYPTION_KEY` (recommended for persistent Odoo API key encryption)  
  Must be a valid Fernet key.

Generate a key:

```bash
python - <<'PY'
from cryptography.fernet import Fernet
print(Fernet.generate_key().decode())
PY
```

- `ODOO_VERIFY_SSL` (optional, default `true`) — set to `false` only for an Odoo
  server with a self-signed certificate; it disables TLS verification and exposes
  the Odoo API key to interception.
- `GPI_API_URL` / `GPI_API_TOKEN` (optional) — base URL and bearer token of the
  [GPI Hours API](../gpi-hours-api), which enables the **Grace Press hours** metric source.
- `INCOME_SYNC_SEC` (optional, default `900`) — how often income streams re-sync.
- `QUESTLOG_TZ` (optional, default `America/New_York`) — time zone for income days and weeks.
- `QUESTLOG_PASSWORD` — password for the web UI and API.
- `QUESTLOG_WEBHOOK_TOKEN` — bearer token webhooks must send (see below).
- `QUESTLOG_SESSION_SECRET` — signs login cookies.

If any of these three are unset, QuestLog generates a random value on first start
and saves it to `.env` in the working directory (check that file for your initial
password). Under systemd the service user must be able to write `.env`, or set the
values explicitly with `Environment=` lines. Changing `QUESTLOG_PASSWORD` signs out
every existing session.

Then export variables:

```bash
export ENCRYPTION_KEY='PASTE_YOUR_FERNET_KEY_HERE'
# optional override
export DATABASE_URL='sqlite:///./questlog.db'
```

## 3) Run locally

```bash
uvicorn questlog.main:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/` and sign in with `QUESTLOG_PASSWORD`. Everything except
`/login`, `/health`, the favicon and the stylesheet requires a session; unauthenticated
API calls get `401`, page loads redirect to `/login`.

- App/API root: `http://localhost:8000/`
- OpenAPI docs: `http://localhost:8000/docs`
- SSE stream: `http://localhost:8000/events`

### Streaks

`/streaks` tracks recurring targets like "run 2 times every day" or "ride twice a
week" (Mon–Sun). Logs are per-day totals in `QUESTLOG_TZ`; a day or week counts once
its total reaches the target. An unfinished current period shows as "at risk" with a
countdown rather than breaking the streak; it only breaks once the period ends. Click
a calendar day to backfill it.

Two things carry a streak over a miss: **rest days** (weekdays a daily streak skips;
hitting one anyway still counts) and **freezes** (one earned per 7 days, or 4 weeks, hit
in a row, banked up to 2, spent automatically on a missed period; can be turned off per
streak). Both are replayed from the log history, so backfilling stays consistent. API: `GET/POST /streaks/goals`,
`PUT/DELETE /streaks/goals/{id}`, `POST /streaks/goals/{id}/log` (`{"amount": 1}`,
negative to undo, optional `day`) and `PUT /streaks/goals/{id}/days/{day}`.

### Income goal dashboard

The home page (`/`) tracks an income target across every income source. The quest board
is at `/board`.

Set it up under **Income Setup** (`/income-settings`):

1. **Income goal**: a target over any date range, e.g. $100,000 from Dec 1, 2026 to
   Nov 30, 2027 (**12 months from today** fills this in), or a calendar year. The dashboard
   shows the goal containing today; with several goals, a selector switches between them.
2. **Holidays & days off**: **+ US federal holidays** adds the observed federal holidays in
   your goal's range. When one falls on a weekend it's taken the Friday before or the Monday
   after. Remove any you work, and add vacation ranges. Days off have no target; their share
   is spread over the remaining workdays, so a day off never puts you behind pace.
3. **Income streams**, each synced into a per-day ledger:
   - **GPI hours**: Grace Press time clock hours (needs `GPI_API_URL` / `GPI_API_TOKEN`).
   - **Odoo**: sums a field per day across matching records. The *Timesheet hours* preset
     uses `account.analytic.line` → `unit_amount` by `date` where the timesheet's employee is
     linked to your Odoo user. For commissions,
     pick the model that holds your commission records, its date field and amount field,
     and set *Counts as* to dollars. Use **Preview** to check the numbers before saving.
   - **Manual**: amounts you enter by date.
4. **Hourly rates** for hour-based streams, with an effective date for each change. Dollars
   are hours × the rate in effect that day, so editing a rate re-prices past days too.

The target is spread evenly over the goal's workdays (Mon–Fri minus days off). Income counts
on the day it was earned (the day worked, or the record's date). Streams sync every 15
minutes (`INCOME_SYNC_SEC`), when saved, and from **Sync now**; a failed sync keeps the last
good data and shows the error on the stream. Dates use US Eastern time (`QUESTLOG_TZ`).

Click any amount, day, bar, week or month on the dashboard to see the records behind it:
Odoo records (with description, project, task, employee and user, and a link to open each in
Odoo), GPI punches, or manual entries. Each is priced at the rate in effect that day, and you
can group totals by employee, user or project to spot records that shouldn't count. If the
Odoo model has `start_time` / `stop_time` fields (datetime, float time such as `9.5` = 09:30,
or `"HH:MM"` text), the panel shows Start, Stop and Span, and flags records whose logged hours
differ from stop − start. GPI punches show clock-in and clock-out the same way. If the
source has changed since the last sync, the panel says so.

Each sync also saves the **work sessions** behind hourly streams: every GPI punch and every
Odoo timesheet line (start, stop, hours, project, task, description) in the `work_sessions`
table. Currency streams such as commissions aren't saved as sessions. A sync replaces the
sessions in its date range; older ones are kept, and a failed sync changes nothing, so the
history survives the time clock or Odoo being offline. Read them in time order, across both
jobs, with `GET /income/sessions?start=YYYY-MM-DD&end=YYYY-MM-DD[&stream_id=N]`. Times are
local wall-clock times.

The dashboard shows progress against target and pace (ahead or behind, in dollars and
workdays), the projected total by the goal's end, what's needed per remaining workday,
today / this week / this month against target, and charts by day, week and over the whole
goal. Days off are marked on the calendar.

### Work habits page and AI panel

**Work Habits** (`/habits`) shows the saved work sessions for the last 7 days to 13 weeks:
hours per job, typical start and finish, long days, weekend and day-off work, overlaps between
the jobs, and timesheets whose logged hours differ from start–stop. A day-by-day timeline
draws each punch and timesheet line, and a table lists the same numbers.

The **Ask about my work habits** panel sends that range's daily summary and work blocks to the
Claude API and streams the answer; follow-up questions keep the conversation. To turn it on,
add a key from the [Claude Console](https://platform.claude.com/) to `.env` and restart:

```
ANTHROPIC_API_KEY=sk-ant-...
# optional
QUESTLOG_AI_MODEL=claude-opus-5-5
QUESTLOG_AI_EFFORT=medium   # low | medium | high
```

Each question is billed to that API key. The data block is prompt-cached, so follow-ups on the
same range cost less. Nothing is sent until you ask a question.

### Claude connector (ask Claude about QuestLog from claude.ai)

QuestLog can act as a remote MCP server, so Claude (claude.ai, the desktop and mobile apps)
can read your income progress and work sessions. Questions asked this way count against your
Claude plan instead of an API key.

1. Set the address QuestLog is reachable at in `.env` and restart:
   ```
   QUESTLOG_PUBLIC_URL=https://questlog.example.com
   ```
   Without it the connector is off and none of its routes exist.
2. In Claude, open **Settings → Connectors → Add custom connector** and enter
   `https://questlog.example.com/mcp`.
3. Claude opens a QuestLog page asking for your **QuestLog password**. Enter it and choose
   **Allow access**.

Claude then has three read-only tools: income goal progress, a daily work summary (exact
per-day start/stop, span, gaps, overlaps and logging mismatches) and the individual work
sessions. Ask things like "How consistent were my start times this month?" in any chat.

Security: sign-in is OAuth with PKCE, run by the MCP Python SDK. Tokens are stored only as
hashes. Access tokens last an hour and refresh tokens 90 days, rotating on use. **Changing
`QUESTLOG_PASSWORD` disconnects every connector.** The rest of QuestLog still requires the
normal login; the connector's routes (`/mcp`, `/.well-known/*`, `/authorize`, `/token`,
`/register`, `/revoke`, `/connect`) do their own authentication. If something in front of
QuestLog (e.g. Cloudflare Access) blocks those paths, Claude can't connect.

### Grace Press hours and earnings (GPI source)

With `GPI_API_URL` and `GPI_API_TOKEN` set, metrics can use the **Grace Press hours (GPI)**
source. Choose what to count:

- **Today**, **This week** (Mon–Sun) or **This month**: hours in the current period, which
  resets when the period rolls over. Good for "work 40 hours this week" goals.
- **Everything since a date**: cumulative hours from a start date, for goals like
  "earn $5,000 by March". Completed months are cached for 6 hours to keep requests down.

The source returns hours. Enter an hourly rate in the form and the transform becomes
`value * <rate>`, so the metric tracks earnings. Periods follow US Eastern time, like the
API itself. GPI metrics poll at most once a minute, as the API asks.

### Pushing values via webhook

Webhook metrics accept a bearer token instead of a session cookie:

```bash
curl -X POST https://your-domain.example/webhook/metric/42 \
  -H "Authorization: Bearer $QUESTLOG_WEBHOOK_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"value": 123}'
```

The token only unlocks `/webhook/...`; it cannot read or change anything else.

## 4) Run tests

```bash
python -m pytest -q
```

## 5) Host in production

Use a process manager + reverse proxy. A common setup is **systemd + Nginx**.

### systemd service

Create `/etc/systemd/system/questlog.service`:

```ini
[Unit]
Description=QuestLog FastAPI service
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=/opt/goal_tracker
Environment="ENCRYPTION_KEY=PASTE_YOUR_FERNET_KEY_HERE"
Environment="DATABASE_URL=sqlite:////opt/goal_tracker/questlog.db"
Environment="QUESTLOG_PASSWORD=CHOOSE_A_STRONG_PASSWORD"
Environment="QUESTLOG_WEBHOOK_TOKEN=PASTE_A_RANDOM_TOKEN"
Environment="QUESTLOG_SESSION_SECRET=PASTE_ANOTHER_RANDOM_VALUE"
ExecStart=/opt/goal_tracker/.venv/bin/uvicorn questlog.main:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

Enable/start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now questlog
sudo systemctl status questlog
```

### Nginx reverse proxy

Create `/etc/nginx/sites-available/questlog`:

```nginx
server {
    listen 80;
    server_name your-domain.example;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # important for SSE (/events)
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600;
    }
}
```

Enable site:

```bash
sudo ln -s /etc/nginx/sites-available/questlog /etc/nginx/sites-enabled/questlog
sudo nginx -t
sudo systemctl reload nginx
```

Login cookies are marked `Secure` when the request arrives over HTTPS (directly or via
`X-Forwarded-Proto: https`, which Cloudflare and the Nginx config above send). Failed
logins are rate-limited per client IP (10 per 15 minutes, using `CF-Connecting-IP`
when present), so make sure the origin is only reachable through your proxy.

For HTTPS, add TLS via Let's Encrypt (`certbot`) or your standard ingress setup.

## Notes

- SQLite is simplest for single-user/small-team usage.
- Keep `ENCRYPTION_KEY` stable across restarts if you use Odoo connections; changing it prevents decrypting previously stored API keys.
