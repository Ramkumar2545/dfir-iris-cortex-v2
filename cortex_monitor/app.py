# ============================================================
# Cortex Job Monitor — Backend API
# Polls Cortex REST API every MONITOR_POLL_INTERVAL seconds.
# Sends alerts via Gmail / Outlook / Telegram on job Success OR Failure.
# Structured logging via Python logging module (LOG_LEVEL in .env).
# Runs as a sidecar service inside dfir-iris-cortex-v2 stack.
# ============================================================

import os
import time
import logging
import smtplib
import requests
import threading
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from flask import Flask, jsonify
from flask_cors import CORS

# ── Logging setup ─────────────────────────────────────────────
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)-8s [cortex_monitor] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S"
)
logger = logging.getLogger("cortex_monitor")

app = Flask(__name__)
CORS(app)

# ── Config from .env ──────────────────────────────────────────
CORTEX_URL     = os.getenv("CORTEX_URL",     "http://cortex:9001")
CORTEX_API_KEY = os.getenv("CORTEX_API_KEY", "")
POLL_INTERVAL  = int(os.getenv("MONITOR_POLL_INTERVAL", "30"))

# Alert toggles
FAILURE_ALERT_ENABLED = os.getenv("FAILURE_ALERT_ENABLED", "true").lower()  == "true"
SUCCESS_ALERT_ENABLED = os.getenv("SUCCESS_ALERT_ENABLED", "false").lower() == "true"

# Gmail
GMAIL_ENABLED = os.getenv("GMAIL_ENABLED",  "false").lower() == "true"
GMAIL_SENDER  = os.getenv("GMAIL_SENDER",   "")
GMAIL_PASS    = os.getenv("GMAIL_APP_PASS",  "")
GMAIL_TO      = os.getenv("GMAIL_TO",       "")

# Outlook
OUTLOOK_ENABLED = os.getenv("OUTLOOK_ENABLED", "false").lower() == "true"
OUTLOOK_SENDER  = os.getenv("OUTLOOK_SENDER",  "")
OUTLOOK_PASS    = os.getenv("OUTLOOK_PASS",    "")
OUTLOOK_TO      = os.getenv("OUTLOOK_TO",      "")

# Telegram
TELEGRAM_ENABLED = os.getenv("TELEGRAM_ENABLED",  "false").lower() == "true"
TG_BOT_TOKEN     = os.getenv("TG_BOT_TOKEN",      "")
TG_CHAT_ID       = os.getenv("TG_CHAT_ID",        "")

# ── In-memory store ───────────────────────────────────────────
job_store      = {}   # job_id -> job dict
alerted_events = set()  # (job_id, normalized_status) already notified

HEADERS = {
    "Authorization": f"Bearer {CORTEX_API_KEY}",
    "Content-Type":  "application/json"
}

# ── Status helpers ────────────────────────────────────────────

def normalize_status(status: str) -> str:
    s = (status or "").strip().lower()
    if s in ("success", "successful"):
        return "success"
    if s in ("failure", "failed"):
        return "failure"
    if s in ("waiting", "running", "inprogress"):
        return "running"
    return s or "unknown"


def should_alert(status: str) -> bool:
    ns = normalize_status(status)
    return (ns == "success" and SUCCESS_ALERT_ENABLED) or \
           (ns == "failure" and FAILURE_ALERT_ENABLED)


# ── Cortex polling ────────────────────────────────────────────

def fetch_jobs():
    try:
        resp = requests.post(
            f"{CORTEX_URL}/api/job/_search?range=all&sort=-createdAt",
            headers=HEADERS,
            json={"query": {}},
            timeout=10
        )
        if resp.status_code == 200:
            logger.debug("Cortex poll OK — %d jobs returned", len(resp.json()))
            return resp.json()
        logger.warning("Cortex poll returned HTTP %s", resp.status_code)
    except Exception as exc:
        logger.error("Cortex poll error: %s", exc)
    return []


def poll_loop():
    logger.info("Starting poll loop → %s every %ds", CORTEX_URL, POLL_INTERVAL)
    logger.info(
        "Alert config — FAILURE_ALERT=%s  SUCCESS_ALERT=%s  "
        "Gmail=%s  Outlook=%s  Telegram=%s",
        FAILURE_ALERT_ENABLED, SUCCESS_ALERT_ENABLED,
        GMAIL_ENABLED, OUTLOOK_ENABLED, TELEGRAM_ENABLED
    )
    while True:
        jobs = fetch_jobs()
        for job in jobs:
            jid    = job.get("id") or job.get("_id", "")
            status = job.get("status", "Unknown")
            ns     = normalize_status(status)

            job_store[jid] = {
                "id":         jid,
                "analyzer":   job.get("workerName", job.get("analyzerName", "Unknown")),
                "status":     status,
                "observable": job.get("data",      ""),
                "dataType":   job.get("dataType",   ""),
                "startedAt":  job.get("startDate",  ""),
                "endedAt":    job.get("endDate",    ""),
                "createdAt":  job.get("createdAt",  ""),
            }

            event_key = (jid, ns)
            if should_alert(status) and event_key not in alerted_events:
                alerted_events.add(event_key)
                logger.info(
                    "ALERT triggered — job_id=%s status=%s analyzer=%s observable=%s",
                    jid, ns.upper(), job_store[jid]["analyzer"], job_store[jid]["observable"]
                )
                send_alerts(job_store[jid])
            else:
                logger.debug("No alert — job_id=%s status=%s", jid, ns)

        time.sleep(POLL_INTERVAL)


# ── Notification builders ─────────────────────────────────────

def build_subject(job):
    ns    = normalize_status(job["status"]).upper()
    emoji = "SUCCESS" if ns == "SUCCESS" else "FAILED"
    return f"[Cortex Alert] Job {emoji} \u2014 {job['analyzer']} | {job['observable']}"


def build_html_body(job):
    ns    = normalize_status(job["status"])
    color = "#3fb950" if ns == "success" else "#f85149"
    icon  = "&#x2705;" if ns == "success" else "&#x26A0;"
    label = "SUCCEEDED" if ns == "success" else "FAILED"
    return f"""
    <html><body style="font-family:Arial,sans-serif;background:#0d1117;color:#c9d1d9;padding:20px">
      <h2 style="color:{color}">{icon} Cortex Job {label}</h2>
      <table style="border-collapse:collapse;width:100%;max-width:700px">
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Status</b></td>
            <td style="padding:8px;border:1px solid #30363d;color:{color}"><b>{job['status']}</b></td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Analyzer</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['analyzer']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Observable</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['observable']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Data Type</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['dataType']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Job ID</b></td>
            <td style="padding:8px;border:1px solid #30363d;font-family:monospace;font-size:12px">{job['id']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Started</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['startedAt']}</td></tr>
        <tr><td style="padding:8px;border:1px solid #30363d"><b>Ended</b></td>
            <td style="padding:8px;border:1px solid #30363d">{job['endedAt']}</td></tr>
      </table>
      <p style="margin-top:16px;color:#8b949e">Sent by Cortex Job Monitor &mdash; dfir-iris-cortex-v2</p>
    </body></html>
    """


# ── Notification senders ──────────────────────────────────────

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
        logger.info("Gmail alert sent — job_id=%s to=%s", job["id"], GMAIL_TO)
    except Exception as exc:
        logger.error("Gmail send error — job_id=%s error=%s", job["id"], exc)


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
        logger.info("Outlook alert sent — job_id=%s to=%s", job["id"], OUTLOOK_TO)
    except Exception as exc:
        logger.error("Outlook send error — job_id=%s error=%s", job["id"], exc)


def send_telegram(job):
    if not TELEGRAM_ENABLED or not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    try:
        ns   = normalize_status(job["status"])
        icon = "\u2705" if ns == "success" else "\U0001F6A8"
        text = (
            f"{icon} *Cortex Job {ns.upper()}*\n"
            f"Analyzer: `{job['analyzer']}`\n"
            f"Observable: `{job['observable']}`\n"
            f"Type: `{job['dataType']}`\n"
            f"Job ID: `{job['id']}`\n"
            f"Time: `{job['endedAt']}`"
        )
        resp = requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "Markdown"},
            timeout=10
        )
        if resp.status_code == 200:
            logger.info("Telegram alert sent — job_id=%s chat_id=%s", job["id"], TG_CHAT_ID)
        else:
            logger.warning("Telegram returned HTTP %s — %s", resp.status_code, resp.text)
    except Exception as exc:
        logger.error("Telegram send error — job_id=%s error=%s", job["id"], exc)


def send_alerts(job):
    send_gmail(job)
    send_outlook(job)
    send_telegram(job)


# ── REST API (consumed by frontend) ───────────────────────────

@app.route("/api/jobs", methods=["GET"])
def get_jobs():
    jobs = sorted(job_store.values(), key=lambda j: j.get("createdAt", ""), reverse=True)
    return jsonify(jobs)


@app.route("/api/stats", methods=["GET"])
def get_stats():
    statuses = [normalize_status(j["status"]) for j in job_store.values()]
    total   = len(statuses)
    success = statuses.count("success")
    failure = statuses.count("failure")
    running = statuses.count("running")
    return jsonify({
        "total":        total,
        "success":      success,
        "failure":      failure,
        "running":      running,
        "last_updated": datetime.utcnow().isoformat() + "Z"
    })


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({
        "status":                 "ok",
        "cortex_url":             CORTEX_URL,
        "failure_alert_enabled": FAILURE_ALERT_ENABLED,
        "success_alert_enabled": SUCCESS_ALERT_ENABLED,
        "poll_interval_seconds": POLL_INTERVAL,
    })


# ── Startup ───────────────────────────────────────────────────
if __name__ == "__main__":
    t = threading.Thread(target=poll_loop, daemon=True)
    t.start()
    app.run(host="0.0.0.0", port=5050, debug=False)
