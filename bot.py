#!/usr/bin/env python3

import os
import json
import time
import logging
import hashlib
import requests
import re
from datetime import datetime
from bs4 import BeautifulSoup

BOT_TOKEN   = os.environ["BOT_TOKEN"]
CHANNEL_ID  = "@enlistamientos"
DATA_FILE   = "seen_projects.json"
BASE_URL    = "https://h-metrics.com/hyips/?sort=date&page=1"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
log = logging.getLogger(__name__)

STATUS_EMOJI = {
    "paying":      "🟢",
    "waiting":     "🟡",
    "problem":     "🟠",
    "not paying":  "🔴",
    "not tracked": "⚪",
}

def get_status_emoji(s):
    for key, emoji in STATUS_EMOJI.items():
        if key in s.lower():
            return emoji
    return "⚪"

def load_seen():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as f:
            return set(json.load(f))
    return set()

def save_seen(seen):
    with open(DATA_FILE, "w") as f:
        json.dump(sorted(seen), f)

def fix_url(url):
    if not url:
        return ""
    url = url.strip()
    tme = re.match(r'^(?:https?://)?t\.me[-](.+)$', url, re.IGNORECASE)
    if tme:
        return f"https://t.me/{tme.group(1)}"
    if url.startswith("http://"):
        return "https://" + url[7:]
    if not url.startswith("https://"):
        return "https://" + url
    return url

def fetch_html(url):
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=25)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as e:
            log.warning(f"Intento {attempt+1}/3 fallido: {e}")
            time.sleep(5 * (attempt + 1))
    return None

def clean_date(text, key):
    if key not in text:
        return ""
    try:
        after = text.split(key)[1].strip()
        m = re.search(
            r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+\d{4}(?:\s+\d{2}:\d{2})?',
            after[:60]
        )
        return m.group(0) if m else after[:25].strip()
    except:
        return ""

def clean_field(text, key, max_len=50):
    if key not in text:
        return ""
    try:
        after = text.split(key)[1].strip()[:max_len*2]
        for sep in ["  ", "\n"]:
            if sep in after:
                after = after.split(sep)[0]
        result = after.strip()[:max_len]
        return "" if result.lower() in ("undefined", "unknown") else result
    except:
        return ""

def clean_plans(text):
    patterns = [
        r'\d+\.?\d*\s*%\s*[-–]\s*\d+\.?\d*\s*%\s*(?:daily|weekly|hourly|after|for)[^;.\n]{0,80}',
        r'\d+\.?\d*\s*%\s*(?:daily|weekly|hourly|after|for)[^;.\n]{0,80}',
        r'from\s+\d+\.?\d*\s*%\s*daily[^;.\n]{0,60}',
    ]
    found = []
    for pattern in patterns:
        for m in re.findall(pattern, text, re.IGNORECASE):
            clean = " ".join(m.split()).strip()
            if clean and clean not in found:
                found.append(clean)
    if found:
        return " | ".join(found[:3])
    return ""

def parse_projects(html):
    soup = BeautifulSoup(html, "lxml")
    projects = []
    seen_hrefs = set()

    for a in soup.find_all("a", href=lambda h: h and "/project/" in h):
        href = a["href"]
        if href in seen_hrefs:
            continue
        seen_hrefs.add(href)

        name = a.get_text(strip=True)
        if not name or len(name) < 2:
            continue

        pid = hashlib.md5(href.encode()).hexdigest()[:12]
        hmetrics_url = f"https://h-metrics.com{href}" if href.startswith("/") else href

        real_url = ""
        domain_text = ""
        if a.parent and a.parent.parent:
            domain_a = a.parent.parent.find("a", class_=lambda c: c and "opacity4" in c)
            if domain_a:
                domain_text = domain_a.get_text(strip=True)
                real_url = fix_url(domain_a.get("href", ""))

        block_text = ""
        node = a
        for _ in range(15):
            if node is None:
                break
            t = node.get_text(" ", strip=True)
            if "Added:" in t and "Start:" in t:
                block_text = t
                break
            node = node.parent if hasattr(node, "parent") else None

        status = "Not tracked"
        for s in ["Not paying", "Not tracked", "Waiting", "Problem", "Paying"]:
            if s.lower() in block_text.lower():
                status = s
                break

        hm_index = ""
        for token in block_text.split():
            try:
                val = float(token)
                if 0 < val <= 10:
                    hm_index = str(val)
                    break
            except:
                pass

        duration = ""
        m = re.search(r'works\s+(\d+\s+\w+)', block_text, re.IGNORECASE)
        if m:
            duration = m.group(1)

        projects.append({
            "id":           pid,
            "name":         name,
            "real_url":     real_url,
            "domain_text":  domain_text,
            "hmetrics_url": hmetrics_url,
            "status":       status,
            "hm_index":     hm_index,
            "added_date":   clean_date(block_text, "Added:"),
            "start_date":   clean_date(block_text, "Start:"),
            "duration":     duration,
            "script":       clean_field(block_text, "Script:", 40),
            "plans":        clean_plans(block_text),
            "hosting":      clean_field(block_text, "Hosting:", 40),
            "ssl_info":     clean_field(block_text, "SSL:", 80),
        })

    return projects

def build_message(p):
    emoji = get_status_emoji(p.get("status", ""))
    domain = p.get("domain_text") or p.get("real_url", "").replace("https://", "")

    lines = [
        "🆕 <b>NUEVO ENLISTAMIENTO</b>",
        "━━━━━━━━━━━━━━━━━━━━━━",
        f"🏦 <b>{p['name']}</b>",
    ]
    if p.get("real_url"):
        lines.append(f"🌐 <a href=\"{p['real_url']}\">{domain}</a>")
    lines.append("")
    lines.append(f"{emoji} <b>Estado:</b> {p['status']}")
    if p.get("hm_index"):
        lines.append(f"📊 <b>HM Index:</b> {p['hm_index']} / 10")
    if p.get("added_date"):
        lines.append(f"📅 <b>Añadido:</b> {p['added_date']}")
    if p.get("start_date"):
        lines.append(f"🚀 <b>Inicio:</b> {p['start_date']}")
    if p.get("duration"):
        lines.append(f"⏳ <b>Lleva activo:</b> {p['duration']}")
    if p.get("script"):
        lines.append(f"💻 <b>Script:</b> {p['script']}")
    if p.get("plans"):
        lines.append(f"💰 <b>Planes:</b> {p['plans']}")
    if p.get("hosting"):
        lines.append(f"🖥 <b>Hosting:</b> {p['hosting']}")
    if p.get("ssl_info"):
        lines.append(f"🔒 <b>SSL:</b> {p['ssl_info']}")
    lines.append("")
    lines.append("━━━━━━━━━━━━━━━━━━━━━━")
    lines.append(f"🔍 <a href=\"{p['hmetrics_url']}\">Ver ficha en H-Metrics</a>")
    lines.append(f"⏰ {datetime.utcnow().strftime('%d %b %Y • %H:%M UTC')}")
    return "\n".join(lines)

def send_to_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHANNEL_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    for attempt in range(3):
        try:
            resp = requests.post(url, json=payload, timeout=15)
            data = resp.json()
            if data.get("ok"):
                log.info("✅ Mensaje enviado.")
                return True
            else:
                log.error(f"Error Telegram: {data.get('description')}")
                return False
        except requests.RequestException as e:
            log.warning(f"Error envío intento {attempt+1}: {e}")
            time.sleep(3)
    return False

def main():
    seen = load_seen()
    first = len(seen) == 0
    CHECKS = 5

    for i in range(CHECKS):
        html = fetch_html(BASE_URL)
        if html:
            projects = parse_projects(html)
            log.info(f"Revisión {i+1}/{CHECKS}: {len(projects)} proyectos")

            if first:
                if projects:
                    for p in projects:
                        seen.add(p["id"])
                    save_seen(seen)
                    first = False
                    log.info("Primera ejecución: proyectos registrados.")
            else:
                for p in projects:
                    if p["id"] not in seen:
                        log.info(f"Nuevo: {p['name']} | {p['real_url']}")
                        if send_to_telegram(build_message(p)):
                            seen.add(p["id"])
                            save_seen(seen)
                        time.sleep(2)
        else:
            log.error("No se pudo descargar la página.")

        if i < CHECKS - 1:
            time.sleep(60)

if __name__ == "__main__":
    main()
