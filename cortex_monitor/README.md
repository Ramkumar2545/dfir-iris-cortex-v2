# Cortex Job Monitor

Lightweight job monitoring service for the [`dfir-iris-cortex-v2`](https://github.com/Ramkumar2545/dfir-iris-cortex-v2) stack.

Polls Cortex job history on a schedule, exposes a live dashboard and JSON API, and fires instant alerts when a job **succeeds or fails** — via Gmail, Outlook, and Telegram.

---

## Features

| Feature | Detail |
|---|---|
| Live dashboard | `http://localhost:5050` |
| Status counters | Total / Success / Failure / Running |
| Search & filter | By analyzer, observable, or status |
| Auto-refresh | Every 30 seconds (green dot pulses) |
| Failure alerts | `FAILURE_ALERT_ENABLED=true` (default on) |
| Success alerts | `SUCCESS_ALERT_ENABLED=true` (default off) |
| Notification channels | Gmail, Outlook (SMTP), Telegram Bot API |
| Structured logging | Timestamps + level via Python `logging` |
| Log rotation | 5 × 10 MB JSON files via Docker logging driver |
| Secrets | All in `.env` — never in frontend code |

---

## File Layout

```text
dfir-iris-cortex-v2/
├── cortex_monitor/
│   ├── app.py            ← Flask backend (poll + alert + API)
│   ├── Dockerfile
│   ├── requirements.txt
│   └── README.md         ← this file
├── frontend/
│   └── index.html        ← dark dashboard (mounted read-only)
├── docker-compose.yml  ← cortex-monitor service block appended here
└── .env.example        ← all monitor vars documented here
```

---

## Environment Variables

All vars live in the **main project `.env`**. Copy from `.env.example`.

### Core

| Variable | Default | Description |
|---|---|---|
| `CORTEX_API_KEY` | _(from Cortex UI)_ | Cortex API key |
| `MONITOR_POLL_INTERVAL` | `30` | Poll interval in seconds |
| `LOG_LEVEL` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

### Alert Toggles

| Variable | Default | Description |
|---|---|---|
| `FAILURE_ALERT_ENABLED` | `true` | Send alerts on job failure |
| `SUCCESS_ALERT_ENABLED` | `false` | Send alerts on job success |

### Gmail

| Variable | Description |
|---|---|
| `GMAIL_ENABLED` | `true` / `false` |
| `GMAIL_SENDER` | Your Gmail address |
| `GMAIL_APP_PASS` | Google App Password (NOT account password) |
| `GMAIL_TO` | Recipient address |

> Generate App Password: [myaccount.google.com](https://myaccount.google.com) → Security → App passwords

### Outlook / Office 365

| Variable | Description |
|---|---|
| `OUTLOOK_ENABLED` | `true` / `false` |
| `OUTLOOK_SENDER` | Your Outlook address |
| `OUTLOOK_PASS` | Outlook password |
| `OUTLOOK_TO` | Recipient address |

### Telegram

| Variable | Description |
|---|---|
| `TELEGRAM_ENABLED` | `true` / `false` |
| `TG_BOT_TOKEN` | Token from [@BotFather](https://t.me/BotFather) |
| `TG_CHAT_ID` | Chat ID from `getUpdates` |

---

## Quick Start

```bash
# 1. Pull latest changes
git pull

# 2. Copy and edit env
cp .env.example .env
nano .env    # fill in CORTEX_API_KEY + notification vars

# 3. Build and start (first time or after code changes)
docker compose up -d --build

# 4. Check monitor is running
docker compose ps cortex-monitor

# 5. Open dashboard
open http://localhost:5050
```

To rebuild only the monitor (without restarting the full stack):

```bash
docker compose up -d --build cortex-monitor
```

---

## Dashboard

Open `http://localhost:5050` in your browser.

- **Stat cards** — Total / Success / Failure / Running counts update every 30s
- **Green dot** — pulses red momentarily on each refresh to confirm the poll is live
- **Search box** — filter rows by analyzer name or observable value
- **Status dropdown** — filter by Success / Failure / Running
- **Refresh button** — force an immediate API call

---

## API Endpoints

| Endpoint | Method | Response |
|---|---|---|
| `/api/jobs` | GET | All jobs sorted by `createdAt` desc |
| `/api/stats` | GET | Counts + `last_updated` timestamp |
| `/api/health` | GET | Service status + alert config |

Example:

```bash
curl http://localhost:5050/api/health | python3 -m json.tool
```

```json
{
  "status": "ok",
  "cortex_url": "http://cortex:9001",
  "failure_alert_enabled": true,
  "success_alert_enabled": false,
  "poll_interval_seconds": 30
}
```

---

## Logs

The monitor uses Python structured logging with timestamps and log levels.

```bash
# Follow live logs
docker logs -f cortex_monitor

# Last 200 lines
docker logs --tail 200 cortex_monitor

# Via compose
docker compose logs -f cortex-monitor
```

Sample output:

```
2026-05-09T20:15:00 INFO     [cortex_monitor] Starting poll loop → http://cortex:9001 every 30s
2026-05-09T20:15:00 INFO     [cortex_monitor] Alert config — FAILURE_ALERT=True  SUCCESS_ALERT=False  Gmail=False  Outlook=False  Telegram=True
2026-05-09T20:15:30 INFO     [cortex_monitor] Cortex poll OK — 14 jobs returned
2026-05-09T20:15:30 INFO     [cortex_monitor] ALERT triggered — job_id=abc123 status=FAILURE analyzer=VirusTotal_GetReport observable=8.8.8.8
2026-05-09T20:15:30 INFO     [cortex_monitor] Telegram alert sent — job_id=abc123 chat_id=-100xxxxxxxxx
```

Log files are rotated automatically by Docker: **5 files × 10 MB max**.

---

## Alert Examples

### Telegram — Failure
```
🚨 Cortex Job FAILURE
Analyzer: `VirusTotal_GetReport`
Observable: `8.8.8.8`
Type: `ip`
Job ID: `abc123def456`
Time: `2026-05-09T20:15:28Z`
```

### Telegram — Success
```
✅ Cortex Job SUCCESS
Analyzer: `AbuseIPDB_1_0`
Observable: `1.2.3.4`
Type: `ip`
Job ID: `xyz789ghi012`
Time: `2026-05-09T20:15:29Z`
```

### Gmail / Outlook — HTML Email
Dark-themed HTML table with analyzer, observable, data type, job ID, start time, end time, and a color-coded header (green for success, red for failure).

---

## Alert Deduplication

Each `(job_id, status)` pair is tracked in memory.

- A job triggers **one failure alert** per failure event.
- If the same job later reaches success, it triggers **one success alert**.
- No duplicate spam across polls.

---

## Security Notes

- All secrets (`CORTEX_API_KEY`, `GMAIL_APP_PASS`, `TG_BOT_TOKEN`, etc.) stay in `.env`.
- The browser only calls `localhost:5050/api/*` — never Cortex directly.
- Bind port 5050 to `127.0.0.1` only if you want to restrict to localhost:
  ```yaml
  ports:
    - "127.0.0.1:5050:5050"
  ```
- Use a Gmail **App Password**, not your main Google account password.

---

## Troubleshooting

### Dashboard shows no data
- Confirm `cortex_monitor` container is running: `docker compose ps`
- Check `CORTEX_API_KEY` is valid and belongs to an org with jobs
- Confirm Cortex container is healthy: `docker compose ps cortex`

### Alerts not received
- Set `LOG_LEVEL=DEBUG` in `.env` and restart the monitor
- Check logs for auth errors or HTTP status codes
- For Gmail, confirm you are using an **App Password**, not your account password
- For Telegram, verify `TG_CHAT_ID` by calling `getUpdates` API manually

### Monitor container keeps restarting
- Check logs: `docker logs cortex_monitor`
- Most common cause: `CORTEX_API_KEY` is empty or Cortex is not yet healthy

---

## Notes

This service is intentionally designed as an **extra block inside `docker-compose.yml`** rather than a separate standalone project, so it shares the same Docker networks (`cortex_net`, `iris_backend`) and `.env` file as the main DFIR-IRIS + Cortex stack with zero friction.
