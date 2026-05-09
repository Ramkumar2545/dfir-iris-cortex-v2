# ============================================================
# Cortex Job Monitor — Backend API
# Polls Cortex REST API every 30s, stores job history in memory,
# sends alerts via Gmail / Telegram / Outlook on job failure.
# Runs as a sidecar service inside dfir-iris-cortex-v2 stack.
# ============================================================

import os
import time
import smtplib
import requests
import threading
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from flask import Flask, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# ── Config from .env ─────────────────────────────────────────
CORTEX_URL     = os.getenv("CORTEX_URL",     "http://cortex:9001")
CORTEX_API_KEY = os.getenv("CORTEX_API_KEY", "")
POLL_INTERVAL  = int(os.getenv("MONITOR_POLL_INTERVAL", "30"))  # seconds

# Gmail
GMAIL_ENABLED  = os.getenv("GMAIL_ENABLED",  "false").lower() == "true"
GMAIL_SENDER   = os.getenv("GMAIL_SENDER",   "")
GMAIL_PASS     = os.getenv("GMAIL_APP_PASS",  "")
GMAIL_TO       = os.getenv("GMAIL_TO",       "")

# Outlook
OUTLOOK_ENABLED = os.getenv("OUTLOOK_ENABLED", "false").lower() == "true"
OUTLOOK_SENDER  = os.getenv("OUTLOOK_SENDER",  "")
OUTLOOK_PASS    = os.getenv("OUTLOOK_PASS",    "")
OUTLOOK_TO      = os.getenv("OUTLOOK_TO",      "")

# Telegram
TELEGRAM_ENABLED = os.getenv("TELEGRAM_ENABLED",  "false").lower() == "true"
TG_BOT_TOKEN     = os.getenv("TG_BOT_TOKEN",      "")
TG_CHAT_ID       = os.getenv("TG_CHAT_ID",        "")

# ── In-memory job store ──────────────────────────────────────
job_store   = {}   # job_id -> job dict
alerted_ids = set()  # job IDs already notified

HEADERS = {
    "Authorization": f"Bearer {CORTEX_API_KEY}",
    "Content-Type":  "application/json"
}

# ── Cortex polling ───────────────────────────────────────────

def fetch_jobs():
    try:
        resp = requests.post(
            f"{CORTEX_URL}/api/job/_search?range=all&sort=-createdAt",
            headers=HEADERS,
            json={"query": {}},
            timeout=10
        )
        if resp.status_code == 200:
            return resp.json()
    except Exception as e:
        print(f"[monitor] Cortex poll error: {e}")
    return []


def poll_loop():
    print(f"[monitor] Polling Cortex at {CORTEX_URL} every {POLL_INTERVAL}s")
    while True:
        jobs = fetch_jobs()
        for job in jobs:
            jid = job.get("id") or job.get("_id", "")
            job_store[jid] = {
                "id":        jid,
                "analyzer":  job.get("workerName", job.get("analyzerName", "Unknown")),
                "status":    job.get("status", "Unknown"),
                "observable": job.get("data",   ""),
                "dataType":  job.get("dataType", ""),
                "startedAt": job.get("startDate", ""),
                "endedAt":   job.get("endDate",   ""),
                "createdAt": job.get("createdAt", ""),
            }
            status = job.get("status", "").lower()
            if status in ("failure", "failed") and jid not in alerted_ids:
                alerted_ids.add(jid)
                send_alerts(job_store[jid])
        time.sleep(POLL_INTERVAL)


# ── Notification senders ─────────────────────────────────────

def build_subject(job):
    return f"[Cortex Alert] Job FAILED — {job['analyzer']} | {job['observable']}"


def build_html_body(job):
    return f"""
    <html><body style="font-family:Arial,sans-serif;background:#0d1117;color:#c9d1d9;padding:20px">
      <h2 style="color:#f85149">&#x26A0; Cortex Job Failed</h2>
      <table style="border-collapse:collapse;width:100%;max-width:600px">
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Analyzer</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['analyzer']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Observable</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['observable']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Data Type</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['dataType']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Job ID</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['id']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Started</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['startedAt']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Ended</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['endedAt']}</td></tr>
      </table>
      <p style="margin-top:16px;color:#8b949e">Sent by Cortex Job Monitor &mdash; dfir-iris-cortex-v2</p>
    </body></html>
    """


def send_gmail(job):
    if not GMAIL_ENABLED or not GMAIL_SENDER or not GMAIL_PASS:
        return
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = build_subject(job)
        msg["From"]    = GMAIL_SENDER
        msg["To"]      = GMAIL_TO
        msg.attach(MIMEText(build_html_body(job), "html"))
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
            s.login(GMAIL_SENDER, GMAIL_PASS)
            s.sendmail(GMAIL_SENDER, GMAIL_TO, msg.as_string())
        print(f"[monitor] Gmail alert sent for job {job['id']}")
    except Exception as e:
        print(f"[monitor] Gmail error: {e}")


def send_outlook(job):
    if not OUTLOOK_ENABLED or not OUTLOOK_SENDER or not OUTLOOK_PASS:
        return
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = build_subject(job)
        msg["From"]    = OUTLOOK_SENDER
        msg["To"]      = OUTLOOK_TO
        msg.attach(MIMEText(build_html_body(job), "html"))
        with smtplib.SMTP("smtp.office365.com", 587) as s:
            s.ehlo()
            s.starttls()
            s.login(OUTLOOK_SENDER, OUTLOOK_PASS)
            s.sendmail(OUTLOOK_SENDER, OUTLOOK_TO, msg.as_string())
        print(f"[monitor] Outlook alert sent for job {job['id']}")
    except Exception as e:
        print(f"[monitor] Outlook error: {e}")


def send_telegram(job):
    if not TELEGRAM_ENABLED or not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    try:
        text = (
            f"\U0001F6A8 *Cortex Job FAILED*\n"
            f"Analyzer: `{job['analyzer']}`\n"
            f"Observable: `{job['observable']}`\n"
            f"Type: `{job['dataType']}`\n"
            f"Job ID: `{job['id']}`\n"
            f"Time: `{job['endedAt']}`"
        )
        requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "Markdown"},
            timeout=10
        )
        print(f"[monitor] Telegram alert sent for job {job['id']}")
    except Exception as e:
        print(f"[monitor] Telegram error: {e}")


def send_alerts(job):
    print(f"[monitor] FAILURE detected — job {job['id']} ({job['analyzer']}) — sending alerts")
    send_gmail(job)
    send_outlook(job)
    send_telegram(job)


# ── REST API (consumed by the frontend) ──────────────────────

@app.route("/api/jobs", methods=["GET"])
def get_jobs():
    jobs = sorted(job_store.values(), key=lambda j: j.get("createdAt", ""), reverse=True)
    return jsonify(jobs)


@app.route("/api/stats", methods=["GET"])
def get_stats():
    statuses = [j["status"].lower() for j in job_store.values()]
    total    = len(statuses)
    success  = sum(1 for s in statuses if s in ("success", "successful"))
    failure  = sum(1 for s in statuses if s in ("failure", "failed"))
    running  = sum(1 for s in statuses if s in ("waiting", "running", "inprogress"))
    return jsonify({
        "total":   total,
        "success": success,
        "failure": failure,
        "running": running,
        "last_updated": datetime.utcnow().isoformat() + "Z"
    })


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "cortex_url": CORTEX_URL})


# ── Startup ──────────────────────────────────────────────────
if __name__ == "__main__":
    t = threading.Thread(target=poll_loop, daemon=True)
    t.start()
    app.run(host="0.0.0.0", port=5050, debug=False)
