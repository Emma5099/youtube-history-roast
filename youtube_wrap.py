#!/usr/bin/env python3
"""
youtube_wrap.py — Turn any Google Takeout watch-history.html into a
                  slick, funny, interactive HTML report.

Usage:
    python3 youtube_wrap.py watch-history.html
    python3 youtube_wrap.py watch-history.html --output my_report.html
    python3 youtube_wrap.py watch-history.html --open   (auto-opens in browser)

Requires:
    pip install beautifulsoup4
"""

import argparse
import json
import os
import re
import sys
import webbrowser
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

# ── optional import ───────────────────────────────────────────────────────────
try:
    from bs4 import BeautifulSoup
except ImportError:
    print("Missing dependency. Run:  pip install beautifulsoup4")
    sys.exit(1)


# ─────────────────────────────────────────────────────────────────────────────
#  DATE PARSING  (handles Google Takeout in FR, EN, DE, ES, PT, IT, NL, PL…)
# ─────────────────────────────────────────────────────────────────────────────
MONTH_MAP: dict[str, int] = {
    # English
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    # French
    "janv": 1, "févr": 2, "avr": 4, "mai": 5, "juin": 6,
    "juil": 7, "août": 8, "sept": 9, "déc": 12,
    # German
    "jan": 1, "feb": 2, "mär": 3, "mrz": 3, "apr": 4, "mai": 5,
    "jun": 6, "jul": 7, "aug": 8, "sep": 9, "okt": 10, "nov": 11, "dez": 12,
    # Spanish / Portuguese
    "ene": 1, "enero": 1, "feb": 2, "mar": 3, "abr": 4, "mayo": 5,
    "jun": 6, "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11,
    "dic": 12, "dez": 12,
    # Italian
    "gen": 1, "giu": 6, "lug": 7, "ago": 8, "set": 9, "ott": 10,
    "dic": 12,
    # Dutch
    "mrt": 3, "mei": 5, "okt": 10,
    # Polish
    "sty": 1, "lut": 2, "kwi": 4, "maj": 5, "cze": 6,
    "lip": 7, "sie": 8, "wrz": 9, "paź": 10, "paz": 10,
    "lis": 11, "gru": 12,
    # Full English names (fallback)
    "january": 1, "february": 2, "march": 3, "april": 4,
    "june": 6, "july": 7, "august": 8, "september": 9,
    "october": 10, "november": 11, "december": 12,
}


def parse_date(raw: str) -> datetime | None:
    """
    Parse a date string from Google Takeout in any of the common locales.
    Returns a datetime or None.
    """
    if not raw:
        return None

    # Normalise: remove trailing timezone labels (CET, PST, UTC, MEZ, …)
    raw = re.sub(r'\s+[A-Z]{2,5}$', '', raw.strip())

    # Detect AM/PM and strip it — remember if PM so we can adjust hour later
    is_pm = bool(re.search(r'\bPM\b', raw, re.IGNORECASE))
    is_am = bool(re.search(r'\bAM\b', raw, re.IGNORECASE))
    raw   = re.sub(r'\s*\b[AP]M\b\s*', ' ', raw, flags=re.IGNORECASE).strip()

    def _adjust_ampm(dt: datetime) -> datetime:
        """Adjust hour for AM/PM if detected."""
        if is_pm and dt.hour != 12:
            return dt.replace(hour=dt.hour + 12)
        if is_am and dt.hour == 12:
            return dt.replace(hour=0)
        return dt

    # Try ISO 8601 first (some locales use it)
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return _adjust_ampm(datetime.strptime(raw, fmt))
        except ValueError:
            pass

    # "9 févr. 2026, 09:00:43"  /  "Jan 4, 2026, 09:00:43 PM"
    match = re.search(
        r'(\d{1,2})[.\s]+([A-Za-zÀ-ÿ]+)\.?[,\s]+(\d{4})'
        r'(?:[,\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?',
        raw,
    )
    if not match:
        # Try "Month Day, Year" (English, e.g. "Jan 4, 2026")
        match = re.search(
            r'([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})'
            r'(?:[,\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?',
            raw,
        )
        if match:
            mon_str, day, year = match.group(1), match.group(2), match.group(3)
            hour = int(match.group(4) or 0)
            minute = int(match.group(5) or 0)
            mon = MONTH_MAP.get(mon_str.lower()[:4])
            if mon:
                try:
                    return _adjust_ampm(datetime(int(year), mon, int(day), hour, minute))
                except ValueError:
                    pass
        return None

    day, mon_str, year = match.group(1), match.group(2), match.group(3)
    hour = int(match.group(4) or 0)
    minute = int(match.group(5) or 0)

    # Try first 4 chars, then 3 chars for month lookup
    mon = MONTH_MAP.get(mon_str.lower()) or MONTH_MAP.get(mon_str.lower()[:4]) or MONTH_MAP.get(mon_str.lower()[:3])
    if not mon:
        return None
    try:
        return _adjust_ampm(datetime(int(year), mon, int(day), hour, minute))
    except ValueError:
        return None


# ─────────────────────────────────────────────────────────────────────────────
#  PARSING
# ─────────────────────────────────────────────────────────────────────────────

def parse_watch_history_from_string(html_content: str) -> list[dict]:
    """Parse Google Takeout watch-history HTML from a string and return a list of records."""
    soup = BeautifulSoup(html_content, "html.parser")

    cells = soup.find_all(
        "div",
        class_=lambda c: c and "content-cell" in c and "mdl-cell--6-col" in c and "mdl-typography--body-1" in c,
    )

    records: list[dict] = []
    for cell in cells:
        links = cell.find_all("a", href=True)
        video_link = next((l for l in links if "youtube.com/watch" in l["href"]), None)
        if not video_link:
            continue

        channel_link = next(
            (
                l for l in links
                if any(p in l["href"] for p in ["/channel/", "/user/", "/@"])
            ),
            None,
        )

        title   = video_link.get_text(strip=True)
        channel = channel_link.get_text(strip=True) if channel_link else ""

        text  = cell.get_text(separator="\n")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        dt    = None
        date_str = ""
        for line in lines:
            if re.search(r'\d{4}', line) and re.search(r'[A-Za-zÀ-ÿ]{3}', line):
                dt = parse_date(line)
                if dt:
                    date_str = line
                    break

        records.append(
            {
                "title":   title,
                "channel": channel,
                "date_str": date_str,
                "dt":      dt.isoformat() if dt else None,
                "year":    dt.year    if dt else None,
                "month":   dt.month   if dt else None,
                "day":     dt.day     if dt else None,
                "hour":    dt.hour    if dt else None,
                "weekday": dt.weekday() if dt else None,
            }
        )
    return records


def parse_watch_history(html_path: str) -> list[dict]:
    """Parse Google Takeout watch-history.html from a file path and return a list of records."""
    with open(html_path, "r", encoding="utf-8") as f:
        return parse_watch_history_from_string(f.read())


# ─────────────────────────────────────────────────────────────────────────────
#  STATS
# ─────────────────────────────────────────────────────────────────────────────

CONTENT_KEYWORDS: dict[str, list[str]] = {
    "Food 🍕":        ["recipe", "cook", "food", "eat", "meal", "restaurant",
                       "dinner", "lunch", "breakfast", "cuisine", "chef", "bake",
                       "kitchen", "dish", "delicious", "snack", "manger", "recette",
                       "cuisin", "repas"],
    "Travel ✈️":      ["travel", "trip", "paris", "tokyo", "bali", "japan",
                       "france", "road", "vlog", "explore", "visit", "vacation",
                       "voyage", "city", "country", "destination", "tour"],
    "Music 🎵":       ["music", "song", "album", "concert", "rapper", "singer",
                       "playlist", "official", "mv", "lyrics", "remix", "beat",
                       "track", "ft.", "feat"],
    "Self-help 💪":   ["habit", "routine", "productivity", "morning", "workout",
                       "healthy", "mindset", "tip", "hack", "life", "improve",
                       "growth", "motivation", "success"],
    "Drama 🎭":       ["story", "drama", "react", "exposed", "honest", "truth",
                       "real talk", "why i", "i left", "i quit", "unboxing"],
    "Finance 💸":     ["money", "invest", "budget", "rich", "finance", "income",
                       "salary", "saving", "debt", "stock", "crypto", "wealth"],
    "Tech 💻":        ["tech", "iphone", "android", "review", "code", "software",
                       "app", "ai", "computer", "programming", "laptop", "gadget"],
}

QUIPS = {
    "total":     "That's a commitment. Or a cry for help. Maybe both.",
    "top_day":   "Whatever you were avoiding that day — we hope it wasn't important.",
    "top_ch":    "They have no idea you exist, yet here you are.",
    "jan_spike": "New year, same Wi-Fi. January hit different.",
}


def compute_stats(records: list[dict]) -> dict:
    total = len(records)
    dated = [r for r in records if r["dt"]]

    # Hours
    hours = dict(Counter(r["hour"] for r in dated if r["hour"] is not None))
    hour_data = {h: hours.get(h, 0) for h in range(24)}

    # Weekdays (0=Mon … 6=Sun)
    weekday_names = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
    wday_raw = Counter(r["weekday"] for r in dated if r["weekday"] is not None)
    weekday_data = [{"day": weekday_names[i], "count": wday_raw.get(i, 0)} for i in range(7)]

    # Channels (exclude empty / unknown)
    channel_ctr = Counter(r["channel"] for r in records if r["channel"])
    top_channels = [{"name": ch, "count": cnt} for ch, cnt in channel_ctr.most_common(15)]

    # Daily
    daily: Counter = Counter()
    for r in dated:
        d = datetime.fromisoformat(r["dt"]).date().isoformat()
        daily[d] += 1

    # Binge days (top 10)
    binge_days = [
        {"date": _fmt_date(d), "count": c}
        for d, c in sorted(daily.items(), key=lambda x: -x[1])[:10]
    ]

    # Month breakdown
    month_ctr = Counter((r["year"], r["month"]) for r in dated if r["year"])

    # Year with most videos
    year_ctr = Counter(r["year"] for r in dated if r["year"])
    peak_month_key = max(month_ctr, key=month_ctr.get) if month_ctr else None
    peak_month_count = month_ctr[peak_month_key] if peak_month_key else 0
    peak_month_label = f"{_month_name(peak_month_key[1])} {peak_month_key[0]}" if peak_month_key else "N/A"

    # Content categories
    content_mix = []
    COLORS = ["#FF8C42", "#4DAAFF", "#FFE500", "#4DFFA0", "#FF6B9D", "#aaa", "#c084fc"]
    for i, (cat, kws) in enumerate(CONTENT_KEYWORDS.items()):
        cnt = sum(
            1 for r in records
            if any(kw.lower() in r["title"].lower() for kw in kws)
        )
        if cnt > 0:
            content_mix.append({"cat": cat, "count": cnt, "color": COLORS[i % len(COLORS)]})
    content_mix.sort(key=lambda x: -x["count"])

    # Date range
    if dated:
        dts = sorted(datetime.fromisoformat(r["dt"]) for r in dated)
        date_min = dts[0].date()
        date_max = dts[-1].date()
    else:
        date_min = date_max = date.today()

    # Heatmap: fill every day between min and max
    heatmap = {}
    cur = date_min
    while cur <= date_max:
        heatmap[cur.isoformat()] = daily.get(cur.isoformat(), 0)
        cur += timedelta(days=1)

    # Peak hour
    peak_hour = max(hour_data, key=hour_data.get)
    peak_hour_count = hour_data[peak_hour]

    # Peak weekday
    peak_wday_idx = max(range(7), key=lambda i: weekday_data[i]["count"])
    peak_wday = weekday_data[peak_wday_idx]

    # Binge day stats
    top_binge = binge_days[0] if binge_days else {"date": "N/A", "count": 0}

    # Top channel
    top_ch = top_channels[0] if top_channels else {"name": "N/A", "count": 0}

    return {
        "total":             total,
        "date_range":        f"{_fmt_date_short(date_min)} – {_fmt_date_short(date_max)}",
        "hour_data":         hour_data,
        "weekday_data":      weekday_data,
        "top_channels":      top_channels,
        "binge_days":        binge_days,
        "heatmap":           heatmap,
        "content_mix":       content_mix,
        "peak_hour":         peak_hour,
        "peak_hour_count":   peak_hour_count,
        "peak_hour_label":   _fmt_hour(peak_hour),
        "peak_wday":         peak_wday["day"].capitalize(),
        "peak_wday_count":   peak_wday["count"],
        "top_binge_date":    top_binge["date"],
        "top_binge_count":   top_binge["count"],
        "top_channel_name":  top_ch["name"],
        "top_channel_count": top_ch["count"],
        "peak_month_label":  peak_month_label,
        "peak_month_count":  peak_month_count,
        "heatmap_start":     date_min.isoformat(),
        "heatmap_end":       date_max.isoformat(),
    }


# ─────────────────────────────────────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _fmt_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
        return d.strftime("%b %-d, %Y")
    except Exception:
        return iso


def _fmt_date_short(d: date) -> str:
    return d.strftime("%b %Y")


def _fmt_hour(h: int) -> str:
    if h == 0:  return "midnight"
    if h == 12: return "noon"
    if h < 12:  return f"{h}am"
    return f"{h-12}pm"


def _month_name(m: int) -> str:
    return ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][m-1]


# ─────────────────────────────────────────────────────────────────────────────
#  HTML GENERATION
# ─────────────────────────────────────────────────────────────────────────────

def generate_html(stats: dict) -> str:
    """Return the full HTML report as a string."""

    s = stats
    hour_js      = json.dumps(s["hour_data"])
    weekday_js   = json.dumps(s["weekday_data"])
    channels_js  = json.dumps(s["top_channels"])
    binge_js     = json.dumps(s["binge_days"])
    content_js   = json.dumps(s["content_mix"])
    heatmap_js   = json.dumps(s["heatmap"])

    # ── dynamic quips based on actual data ────────────────────────────────
    dead_zone = _dead_zone(s["hour_data"])

    peak_h = s["peak_hour"]
    if   peak_h < 6:  hour_quip = "You watch YouTube before you're even awake. Legendary."
    elif peak_h < 10: hour_quip = "Morning person. Or maybe just an early procrastinator."
    elif peak_h < 13: hour_quip = "Classic morning scroll instead of starting work."
    elif peak_h < 18: hour_quip = "Peak afternoon energy, all of it pointed at thumbnails."
    elif peak_h < 22: hour_quip = "Winding down with YouTube. Very civilised."
    else:             hour_quip = "You watch YouTube instead of sleeping. Legendary."

    top_day_videos = s["top_binge_count"]
    if   top_day_videos > 200: binge_label = "🔥 Absolute unit"
    elif top_day_videos > 100: binge_label = "🎢 Impressive spiral"
    elif top_day_videos > 50:  binge_label = "📺 Solid session"
    else:                      binge_label = "📱 Casual viewer"

    top_ch_quip = (
        f"They have uploaded {s['top_channel_count']} videos you could not resist."
        if s["top_channel_count"] > 50
        else f"You've watched them {s['top_channel_count']} times — a budding parasocial bond."
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Your YouTube Spiral — A Portrait</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;700;900&display=swap');
  :root {{
    --bg:#0a0a0a;--surface:#111111;--surface2:#1a1a1a;--border:#222222;
    --text:#f0f0f0;--muted:#666;
    --yellow:#FFE500;--red:#FF4040;--pink:#FF6B9D;--blue:#4DAAFF;
    --green:#4DFFA0;--orange:#FF8C42;
  }}
  *{{margin:0;padding:0;box-sizing:border-box}}
  body{{font-family:'Inter',-apple-system,sans-serif;background:var(--bg);color:var(--text);overflow-x:hidden}}

  /* ── HERO ── */
  .hero{{min-height:100vh;display:flex;flex-direction:column;justify-content:center;
    align-items:center;text-align:center;padding:60px 20px;position:relative;overflow:hidden}}
  .hero::before{{content:'';position:absolute;width:600px;height:600px;
    background:radial-gradient(circle,rgba(255,229,0,.07) 0%,transparent 70%);
    top:50%;left:50%;transform:translate(-50%,-50%);pointer-events:none}}
  .hero-eyebrow{{font-size:11px;letter-spacing:4px;text-transform:uppercase;
    color:var(--yellow);margin-bottom:32px;font-weight:600}}
  .hero-title{{font-size:clamp(48px,10vw,120px);font-weight:900;line-height:.9;
    letter-spacing:-3px;margin-bottom:32px}}
  .hero-title .accent{{color:var(--yellow)}}
  .hero-sub{{font-size:clamp(14px,2vw,18px);color:var(--muted);max-width:500px;
    line-height:1.6;margin-bottom:48px}}
  .scroll-hint{{position:absolute;bottom:40px;font-size:11px;letter-spacing:3px;
    color:var(--muted);text-transform:uppercase;cursor:pointer;
    animation:bounce 2s infinite}}
  @keyframes bounce{{0%,100%{{transform:translateY(0)}}50%{{transform:translateY(6px)}}}}

  /* ── LAYOUT ── */
  section{{padding:100px 40px;max-width:1100px;margin:0 auto}}
  .divider{{height:1px;background:var(--border);max-width:1100px;margin:0 auto}}
  .section-label{{font-size:10px;letter-spacing:4px;text-transform:uppercase;
    color:var(--muted);margin-bottom:16px}}
  .section-title{{font-size:clamp(28px,5vw,56px);font-weight:900;line-height:1.1;
    letter-spacing:-1px;margin-bottom:56px}}

  /* ── STAT CARDS ── */
  .stat-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));
    gap:2px;background:var(--border);border:1px solid var(--border);
    border-radius:20px;overflow:hidden;margin-bottom:80px}}
  .stat-card{{background:var(--surface);padding:40px 32px}}
  .stat-number{{font-size:clamp(40px,6vw,72px);font-weight:900;letter-spacing:-2px;
    line-height:1;margin-bottom:8px}}
  .stat-label{{font-size:12px;letter-spacing:2px;text-transform:uppercase;
    color:var(--muted);margin-bottom:12px}}
  .stat-quip{{font-size:13px;color:var(--muted);line-height:1.5;font-style:italic}}

  /* ── CLOCK ── */
  .clock-wrap{{display:flex;gap:60px;align-items:center;flex-wrap:wrap}}
  .clock-container{{flex:0 0 360px;position:relative}}
  .clock-legend{{flex:1;min-width:260px}}
  .clock-legend-item{{display:flex;align-items:center;gap:16px;padding:16px 0;
    border-bottom:1px solid var(--border)}}
  .clock-legend-item:last-child{{border-bottom:none}}
  .legend-time{{font-size:28px;font-weight:900;letter-spacing:-1px;min-width:80px}}
  .legend-desc{{font-size:13px;color:var(--muted);line-height:1.5}}

  /* ── WEEKDAY ── */
  .weekday-grid{{display:grid;grid-template-columns:repeat(7,1fr);gap:12px;align-items:end}}
  .weekday-col{{display:flex;flex-direction:column;align-items:center;gap:12px}}
  .weekday-bar-wrap{{width:100%;display:flex;justify-content:center;height:200px;align-items:flex-end}}
  .weekday-bar{{width:60%;border-radius:6px 6px 0 0;background:var(--surface2);
    transition:height 1s cubic-bezier(.4,0,.2,1)}}
  .weekday-bar.peak{{background:var(--yellow)}}
  .weekday-label{{font-size:11px;letter-spacing:2px;text-transform:uppercase;color:var(--muted)}}
  .weekday-count{{font-size:14px;font-weight:700}}

  /* ── CHANNELS ── */
  .channel-list{{display:flex;flex-direction:column;gap:12px}}
  .channel-row{{display:grid;grid-template-columns:200px 1fr 56px;
    align-items:center;gap:20px}}
  .channel-name{{font-size:13px;font-weight:600;white-space:nowrap;
    overflow:hidden;text-overflow:ellipsis}}
  .channel-bar-wrap{{position:relative;height:8px;background:var(--border);border-radius:4px}}
  .channel-bar{{height:100%;border-radius:4px;transition:width 1s cubic-bezier(.4,0,.2,1)}}
  .channel-count{{font-size:12px;color:var(--muted);text-align:right;font-weight:600}}

  /* ── BINGE ── */
  .binge-list{{display:flex;flex-direction:column;gap:2px}}
  .binge-row{{display:grid;grid-template-columns:160px 1fr 64px;align-items:center;
    gap:20px;padding:16px 24px;background:var(--surface);border-radius:8px}}
  .binge-row.top{{background:var(--surface2);border-left:3px solid var(--yellow)}}
  .binge-date{{font-size:13px;font-weight:600}}
  .binge-bar-wrap{{height:6px;background:var(--border);border-radius:3px}}
  .binge-bar{{height:100%;border-radius:3px;background:var(--yellow)}}
  .binge-row.top .binge-bar{{background:var(--red)}}
  .binge-count{{font-size:13px;font-weight:700;color:var(--muted);text-align:right}}
  .binge-row.top .binge-count{{color:var(--red)}}

  /* ── VERDICT ── */
  .verdict-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:24px}}
  .verdict-card{{background:var(--surface);border-radius:20px;padding:36px;
    border:1px solid var(--border);position:relative;overflow:hidden}}
  .verdict-card::before{{content:attr(data-emoji);position:absolute;right:24px;
    top:24px;font-size:40px;opacity:.4}}
  .verdict-tag{{display:inline-block;font-size:9px;letter-spacing:3px;
    text-transform:uppercase;color:var(--yellow);
    background:rgba(255,229,0,.1);padding:4px 10px;border-radius:100px;
    margin-bottom:20px;font-weight:600}}
  .verdict-title{{font-size:22px;font-weight:900;line-height:1.2;
    margin-bottom:12px;letter-spacing:-.5px}}
  .verdict-body{{font-size:13px;color:var(--muted);line-height:1.7}}

  /* ── BADGES ── */
  .fun-badge{{display:inline-flex;align-items:center;gap:8px;padding:8px 20px;
    border-radius:100px;font-size:12px;font-weight:700;letter-spacing:.5px;margin:4px}}
  .badge-yellow{{background:rgba(255,229,0,.15);color:var(--yellow);border:1px solid rgba(255,229,0,.3)}}
  .badge-red{{background:rgba(255,64,64,.15);color:var(--red);border:1px solid rgba(255,64,64,.3)}}
  .badge-pink{{background:rgba(255,107,157,.15);color:var(--pink);border:1px solid rgba(255,107,157,.3)}}
  .badge-green{{background:rgba(77,255,160,.15);color:var(--green);border:1px solid rgba(77,255,160,.3)}}
  .badge-blue{{background:rgba(77,170,255,.15);color:var(--blue);border:1px solid rgba(77,170,255,.3)}}

  /* ── ANIMATIONS ── */
  .fade-in{{opacity:0;transform:translateY(24px);
    transition:opacity .7s ease,transform .7s ease}}
  .fade-in.visible{{opacity:1;transform:translateY(0)}}

  footer{{padding:60px 40px;text-align:center;color:var(--muted);font-size:12px;letter-spacing:2px}}
</style>
</head>
<body>

<!-- ── HERO ── -->
<div class="hero">
  <p class="hero-eyebrow">YouTube Watch History · {s["date_range"]}</p>
  <h1 class="hero-title">
    You watched<br><span class="accent">{s["total"]:,}</span><br>videos.
  </h1>
  <p class="hero-sub">
    Here's what your algorithm knows about you.<br>
    Please don't panic.
  </p>
  <div style="display:flex;flex-wrap:wrap;justify-content:center;margin-top:20px">
    <span class="fun-badge badge-yellow">🕐 {s["peak_hour_label"]} warrior</span>
    <span class="fun-badge badge-red">📅 {s["peak_month_label"]} survivor</span>
    <span class="fun-badge badge-pink">💘 {s["top_channel_name"]} fan club</span>
    <span class="fun-badge badge-green">{s["content_mix"][0]["cat"] if s["content_mix"] else "🎬 watcher"} addict</span>
  </div>
  <p class="scroll-hint" onclick="window.scrollBy({{top:window.innerHeight,behavior:'smooth'}})">↓ scroll ↓</p>
</div>

<div class="divider"></div>

<!-- ── RAW NUMBERS ── -->
<section class="fade-in">
  <p class="section-label">Chapter 01</p>
  <h2 class="section-title">The raw numbers.<br>Don't panic.</h2>
  <div class="stat-grid">
    <div class="stat-card">
      <div class="stat-number" style="color:var(--yellow)">{s["total"]:,}</div>
      <div class="stat-label">Videos watched</div>
      <div class="stat-quip">Over {_days_span(s)}. {QUIPS["total"]}</div>
    </div>
    <div class="stat-card">
      <div class="stat-number" style="color:var(--red)">{s["top_binge_count"]}</div>
      <div class="stat-label">Videos in ONE day</div>
      <div class="stat-quip">{s["top_binge_date"]} — {binge_label}. {QUIPS["top_day"]}</div>
    </div>
    <div class="stat-card">
      <div class="stat-number" style="color:var(--pink)">{s["top_channel_count"]}</div>
      <div class="stat-label">Times you watched {s["top_channel_name"]}</div>
      <div class="stat-quip">{top_ch_quip}</div>
    </div>
    <div class="stat-card">
      <div class="stat-number" style="color:var(--blue)">{s["peak_month_count"]}</div>
      <div class="stat-label">Videos in {s["peak_month_label"]}</div>
      <div class="stat-quip">{QUIPS["jan_spike"]}</div>
    </div>
  </div>
</section>

<div class="divider"></div>

<!-- ── BODY CLOCK ── -->
<section class="fade-in">
  <p class="section-label">Chapter 02</p>
  <h2 class="section-title">Your body clock<br>is a YouTube clock.</h2>
  <div class="clock-wrap">
    <div class="clock-container">
      <canvas id="clockCanvas" width="360" height="360"></canvas>
    </div>
    <div class="clock-legend" id="clockLegend"></div>
  </div>
</section>

<div class="divider"></div>

<!-- ── WEEKDAY ── -->
<section class="fade-in">
  <p class="section-label">Chapter 03</p>
  <h2 class="section-title">{s["peak_wday"]}day is your<br>main character.</h2>
  <p style="color:var(--muted);margin-bottom:48px;font-size:15px;line-height:1.7">
    With {s["peak_wday_count"]:,} videos, {s["peak_wday"]}day isn't a day of rest — it's a binge marathon.
  </p>
  <div class="weekday-grid" id="weekdayGrid"></div>
</section>

<div class="divider"></div>

<!-- ── TOP CHANNELS ── -->
<section class="fade-in">
  <p class="section-label">Chapter 04</p>
  <h2 class="section-title">Your parasocial<br>inner circle.</h2>
  <p style="color:var(--muted);margin-bottom:48px;font-size:15px;line-height:1.7">
    These people know nothing about you. You know everything about them.
  </p>
  <div class="channel-list" id="channelList"></div>
</section>

<div class="divider"></div>

<!-- ── BINGE DAYS ── -->
<section class="fade-in">
  <p class="section-label">Chapter 05</p>
  <h2 class="section-title">The great<br>binge days.</h2>
  <p style="color:var(--muted);margin-bottom:48px;font-size:15px;line-height:1.7">
    Some days you watched videos like it was a part-time job.
    {s["top_binge_date"]} was full-time.
  </p>
  <div class="binge-list" id="bingeList"></div>
</section>

<div class="divider"></div>

<!-- ── HEATMAP ── -->
<section class="fade-in">
  <p class="section-label">Chapter 06</p>
  <h2 class="section-title">Your year,<br>in rectangles.</h2>
  <p style="color:var(--muted);margin-bottom:48px;font-size:15px;line-height:1.7">
    Each square is a day. The brighter it glows, the more you watched.
  </p>
  <div style="overflow-x:auto">
    <canvas id="heatmapCanvas" height="140" style="max-width:100%"></canvas>
  </div>
  <div style="display:flex;align-items:center;gap:8px;margin-top:16px">
    <span style="font-size:12px;color:var(--muted)">Less</span>
    <div style="width:14px;height:14px;border-radius:3px;background:#1a1a1a"></div>
    <div style="width:14px;height:14px;border-radius:3px;background:#1a3a1a"></div>
    <div style="width:14px;height:14px;border-radius:3px;background:#2a6a2a"></div>
    <div style="width:14px;height:14px;border-radius:3px;background:#4daa4d"></div>
    <div style="width:14px;height:14px;border-radius:3px;background:var(--green)"></div>
    <span style="font-size:12px;color:var(--muted)">More</span>
  </div>
</section>

<div class="divider"></div>

<!-- ── CONTENT MIX ── -->
<section class="fade-in">
  <p class="section-label">Chapter 07</p>
  <h2 class="section-title">What you actually<br>watched.</h2>
  <p style="color:var(--muted);margin-bottom:48px;font-size:15px;line-height:1.7">
    Based on video titles. Make of that what you will.
  </p>
  <div style="display:flex;flex-wrap:wrap;gap:16px;align-items:flex-end;justify-content:center" id="contentMix"></div>
</section>

<div class="divider"></div>

<!-- ── VERDICT ── -->
<section class="fade-in">
  <p class="section-label">Final verdict</p>
  <h2 class="section-title">The algorithm<br>has spoken.</h2>
  <div class="verdict-grid" id="verdictGrid"></div>
</section>

<footer>
  Generated from your Google Takeout &nbsp;·&nbsp; {s["total"]:,} videos &nbsp;·&nbsp; {s["date_range"]}<br><br>
  <span style="opacity:.4">You're okay. Everyone doom-scrolls.</span>
</footer>

<script>
// ── INJECTED DATA ──────────────────────────────────────────────────────────
const hourData    = {hour_js};
const weekdayData = {weekday_js};
const channelData = {channels_js};
const bingeData   = {binge_js};
const contentData = {content_js};
const heatmapData = {heatmap_js};
const peakHour    = {s["peak_hour"]};

// ── CLOCK ─────────────────────────────────────────────────────────────────
function drawClock() {{
  const canvas = document.getElementById('clockCanvas');
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height, cx = W/2, cy = H/2, R = 140;
  ctx.clearRect(0, 0, W, H);

  const max = Math.max(...Object.values(hourData));
  const palette = ['#FFE500','#FF8C42','#FF6B9D','#FF4040','#4DAAFF','#4DFFA0'];

  [0.33, 0.66, 1.0].forEach(r => {{
    ctx.beginPath(); ctx.arc(cx, cy, R*r, 0, Math.PI*2);
    ctx.strokeStyle = '#1a1a1a'; ctx.lineWidth = 1; ctx.stroke();
  }});

  for (let h = 0; h < 24; h++) {{
    const val = hourData[h] || 0; if (!val) continue;
    const angle = (h/24)*Math.PI*2 - Math.PI/2;
    const len   = (val/max)*R*0.85;
    const bw    = (Math.PI*2/24)*0.7;
    const s1 = angle - bw/2, s2 = angle + bw/2;
    const ci  = Math.min(Math.floor((val/max)*palette.length), palette.length-1);

    ctx.beginPath();
    ctx.moveTo(cx+Math.cos(s1)*28, cy+Math.sin(s1)*28);
    ctx.arc(cx, cy, 28+len, s1, s2);
    ctx.lineTo(cx+Math.cos(s2)*28, cy+Math.sin(s2)*28);
    ctx.arc(cx, cy, 28, s2, s1, true);
    ctx.closePath();
    ctx.fillStyle = palette[ci]; ctx.globalAlpha = 0.85; ctx.fill(); ctx.globalAlpha = 1;
  }}

  const labels = {{0:'12am', 6:'6am', 12:'12pm', 18:'6pm'}};
  ctx.fillStyle = '#555'; ctx.font = '11px Inter,sans-serif';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  for (const [h, label] of Object.entries(labels)) {{
    const a = (parseInt(h)/24)*Math.PI*2 - Math.PI/2;
    ctx.fillText(label, cx+Math.cos(a)*(R+20), cy+Math.sin(a)*(R+20));
  }}

  ctx.fillStyle = '#0a0a0a'; ctx.beginPath(); ctx.arc(cx,cy,26,0,Math.PI*2); ctx.fill();
  ctx.fillStyle = '#FFE500'; ctx.font = 'bold 10px Inter,sans-serif';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText('24H', cx, cy);
}}

// ── CLOCK LEGEND ──────────────────────────────────────────────────────────
function buildClockLegend() {{
  const legend = document.getElementById('clockLegend');
  const sorted = Object.entries(hourData).map(([h,c])=>([parseInt(h),c]))
    .sort((a,b)=>b[1]-a[1]).slice(0,5);
  const colors = ['#FFE500','#FF8C42','#FF6B9D','#FF4040','#aaa'];
  const quips = [
    'Peak productivity window (spent watching videos).',
    'Strong runner-up — another screen-heavy moment.',
    'Third place in your daily YouTube tournament.',
    'Still going. Impressive stamina.',
    'Notably absent: the hours when you actually sleep.'
  ];
  sorted.forEach(([h, cnt], i) => {{
    const label = h===0?'12am':h===12?'12pm':h<12?`${{h}}am`:`${{h-12}}pm`;
    const div = document.createElement('div');
    div.className = 'clock-legend-item';
    div.innerHTML = `
      <div class="legend-time" style="color:${{colors[i]}}">${{label}}</div>
      <div class="legend-desc"><strong style="color:var(--text)">${{cnt}} videos</strong><br>${{quips[i]}}</div>`;
    legend.appendChild(div);
  }});
}}

// ── WEEKDAY ───────────────────────────────────────────────────────────────
function buildWeekday() {{
  const container = document.getElementById('weekdayGrid');
  const max = Math.max(...weekdayData.map(d=>d.count));
  weekdayData.forEach(d => {{
    const pct = (d.count/max)*180;
    const peak = d.count===max;
    const col = document.createElement('div');
    col.className = 'weekday-col';
    col.innerHTML = `
      <div class="weekday-count" style="color:${{peak?'var(--yellow)':'var(--text)'}}">${{d.count}}</div>
      <div class="weekday-bar-wrap">
        <div class="weekday-bar ${{peak?'peak':''}}" style="height:${{pct}}px"></div>
      </div>
      <div class="weekday-label">${{d.day}}</div>`;
    container.appendChild(col);
  }});
}}

// ── CHANNELS ─────────────────────────────────────────────────────────────
function buildChannels() {{
  const container = document.getElementById('channelList');
  const max = channelData[0]?.count || 1;
  const colors = ['var(--yellow)','var(--orange)','var(--pink)'];
  const bars   = ['#FFE500','#FF8C42','#FF6B9D','#555'];
  channelData.forEach((ch, i) => {{
    const pct = (ch.count/max)*100;
    const c = i<3 ? colors[i] : 'var(--text)';
    const bc = bars[Math.min(i,3)];
    const medal = ['🥇','🥈','🥉'];
    const row = document.createElement('div');
    row.className = 'channel-row';
    row.innerHTML = `
      <div class="channel-name" style="color:${{c}}">${{i<3?medal[i]+' ':''}}${{ch.name}}</div>
      <div class="channel-bar-wrap">
        <div class="channel-bar" style="width:${{pct}}%;background:${{bc}}"></div>
      </div>
      <div class="channel-count" style="color:${{i<3?c:'var(--muted)'}}">${{ch.count}}×</div>`;
    container.appendChild(row);
  }});
}}

// ── BINGE DAYS ────────────────────────────────────────────────────────────
function buildBinge() {{
  const container = document.getElementById('bingeList');
  const max = bingeData[0]?.count || 1;
  bingeData.forEach((d, i) => {{
    const pct = (d.count/max)*100;
    const isTop = i===0;
    const row = document.createElement('div');
    row.className = `binge-row ${{isTop?'top':''}}`;
    row.innerHTML = `
      <div class="binge-date">${{d.date}}${{isTop?' 🔥':''}}</div>
      <div class="binge-bar-wrap"><div class="binge-bar" style="width:${{pct}}%"></div></div>
      <div class="binge-count">${{d.count}}</div>`;
    container.appendChild(row);
  }});
}}

// ── CONTENT MIX ───────────────────────────────────────────────────────────
function buildContent() {{
  const container = document.getElementById('contentMix');
  const max = Math.max(...contentData.map(c=>c.count), 1);
  [...contentData].sort((a,b)=>b.count-a.count).forEach(item => {{
    const h = 60 + (item.count/max)*160;
    const el = document.createElement('div');
    el.style.cssText = 'display:flex;flex-direction:column;align-items:center;gap:12px;cursor:default';
    el.innerHTML = `
      <div style="font-size:13px;font-weight:700;color:${{item.color}}">${{item.count}}</div>
      <div style="width:80px;height:${{h}}px;background:${{item.color}};border-radius:12px 12px 4px 4px;
           opacity:.85;transition:opacity .2s"
           onmouseover="this.style.opacity=1" onmouseout="this.style.opacity=.85"></div>
      <div style="font-size:12px;color:var(--muted);text-align:center;max-width:80px;line-height:1.4">${{item.cat}}</div>`;
    container.appendChild(el);
  }});
}}

// ── HEATMAP ───────────────────────────────────────────────────────────────
function buildHeatmap() {{
  const canvas = document.getElementById('heatmapCanvas');
  const ctx = canvas.getContext('2d');
  const cell = 14, gap = 3, step = cell+gap;
  const startX = 42, startY = 30;

  const vals = Object.values(heatmapData);
  const maxVal = Math.max(...vals, 1);

  function getColor(v) {{
    if (!v) return '#1a1a1a';
    const t = v/maxVal;
    if (t < .15) return '#0d2b0d';
    if (t < .35) return '#1a4a1a';
    if (t < .55) return '#2a7a2a';
    if (t < .75) return '#3daa3d';
    return '#4DFFA0';
  }}

  const dates = Object.keys(heatmapData).sort();
  if (!dates.length) return;

  const startDate = new Date(dates[0] + 'T00:00:00');
  const endDate   = new Date(dates[dates.length-1] + 'T00:00:00');

  // Normalise to Monday
  let cur = new Date(startDate);
  const dow0 = cur.getDay();
  const mondayOff = dow0===0 ? 6 : dow0-1;
  cur.setDate(cur.getDate()-mondayOff);

  // Compute total columns needed
  const totalDays = Math.ceil((endDate-cur)/(86400000))+7;
  const totalCols = Math.ceil(totalDays/7)+1;
  const W = startX + totalCols*step + 20;
  canvas.width = W;

  let col=0, prevMonth=-1;
  const monthNames=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

  while (cur <= endDate) {{
    for (let dow=0; dow<7; dow++) {{
      const iso = cur.toISOString().split('T')[0];
      const v = heatmapData[iso] || 0;
      const x = startX + col*step, y = startY + dow*step;

      if (dow===0 && cur.getMonth()!==prevMonth && cur>=startDate) {{
        prevMonth = cur.getMonth();
        ctx.fillStyle='#666'; ctx.font='10px Inter,sans-serif'; ctx.textAlign='left';
        const yr = cur.getFullYear();
        ctx.fillText(monthNames[cur.getMonth()]+" "+yr, x, startY-10);
      }}

      if (cur>=startDate && cur<=endDate) {{
        ctx.fillStyle = getColor(v);
        ctx.beginPath(); ctx.roundRect(x, y, cell, cell, 3); ctx.fill();
        if (v>30) {{
          ctx.fillStyle='rgba(255,255,255,.6)';
          ctx.font='bold 7px Inter'; ctx.textAlign='center';
          ctx.fillText(v, x+cell/2, y+cell/2+2.5);
        }}
      }}
      cur.setDate(cur.getDate()+1);
    }}
    col++;
    if (cur>endDate) break;
  }}

  // Day-of-week labels
  const dayLabels=['','Mon','','Wed','','Fri',''];
  ctx.fillStyle='#555'; ctx.font='10px Inter,sans-serif'; ctx.textAlign='right';
  dayLabels.forEach((lbl,i)=>{{
    if(lbl) ctx.fillText(lbl, startX-6, startY+i*step+cell/2+3);
  }});
}}

// ── VERDICT (generated dynamically) ────────────────────────────────────────
function buildVerdict() {{
  const grid = document.getElementById('verdictGrid');

  // Build verdict based on data
  const peakHourLabel = peakHour===0?'midnight':peakHour===12?'noon':
    peakHour<12?`${{peakHour}}am`:`${{peakHour-12}}pm`;
  const topCh = channelData[0];
  const topDay = bingeData[0];
  const topContent = contentData[0];
  const peakWday = weekdayData.reduce((a,b)=>a.count>b.count?a:b);

  const cards = [
    {{
      emoji: '🕐', tag: 'Sleep schedule',
      title: peakHour>=22||peakHour<4
        ? 'Certified<br>Night Owl'
        : peakHour<10
          ? 'Early Bird,<br>Wrong Worm'
          : 'Morning Lurker,<br>Professional',
      body: `Your peak is ${{peakHourLabel}}. {hour_quip}`
    }},
    {{
      emoji: '💘', tag: 'Social life',
      title: `${{topCh?.name || 'Someone'}}<br>Fan Club President`,
      body: `${{topCh?.count || 0}} videos. They have ${{topCh?.count||0}} reasons to be impressed, and zero of them know you exist. That's a parasocial relationship and we respect the commitment.`
    }},
    {{
      emoji: '🔥', tag: 'Self-control',
      title: `${{topDay?.date||'?'}}:<br>The Great Binge`,
      body: `${{topDay?.count||0}} videos in a single day. Whatever you were avoiding — a person, a task, a feeling — we hope it eventually got resolved. Or maybe you just really like YouTube.`
    }},
    {{
      emoji: '📅', tag: 'Monthly intensity',
      title: `${{'{s["peak_month_label"]}'}}<br>Was Basically a Job`,
      body: `${{'{s["peak_month_count"]}'}} videos in one month. That's ${{Math.round({s["peak_month_count"]}/30)}} a day. If YouTube had performance reviews, you'd get a promotion. Or a concerned HR call.`
    }},
    {{
      emoji: topContent?.cat?.split(' ')[1]||'🎬', tag: 'Content taste',
      title: `Mostly Watching<br>${{topContent?.cat||'everything'}}`,
      body: `${{topContent?.count||0}} videos matched your top category. You told yourself you'd watch educational content. ${{topContent?.cat?.includes('Food')?'Technically, cooking is chemistry.':topContent?.cat?.includes('Travel')?'Vicariously living is still living.':'Your algorithm has noticed.'}} `
    }},
    {{
      emoji: '☀️', tag: 'Weekend energy',
      title: `${{peakWday.day.charAt(0)+peakWday.day.slice(1).toLowerCase()}}day<br>Is Sacred`,
      body: `${{peakWday.count}} videos on ${{peakWday.day.charAt(0)+peakWday.day.slice(1).toLowerCase()}}days. It's not procrastination. It's a weekly ritual. The algorithm respects the consistency, and so do we.`
    }},
  ];

  cards.forEach(card => {{
    const el = document.createElement('div');
    el.className = 'verdict-card';
    el.setAttribute('data-emoji', card.emoji);
    el.innerHTML = `
      <span class="verdict-tag">${{card.tag}}</span>
      <div class="verdict-title">${{card.title}}</div>
      <div class="verdict-body">${{card.body}}</div>`;
    grid.appendChild(el);
  }});
}}

// ── INTERSECTION OBSERVER ─────────────────────────────────────────────────
const observer = new IntersectionObserver(
  entries => entries.forEach(e => {{ if(e.isIntersecting) e.target.classList.add('visible'); }}),
  {{threshold: 0.1}}
);
document.querySelectorAll('.fade-in').forEach(el => observer.observe(el));

// ── INIT ─────────────────────────────────────────────────────────────────
window.addEventListener('load', () => {{
  drawClock();
  buildClockLegend();
  buildWeekday();
  buildChannels();
  buildBinge();
  buildContent();
  buildHeatmap();
  buildVerdict();
}});
</script>
</body>
</html>"""


def _days_span(s: dict) -> str:
    """Return something like '83 days'."""
    try:
        parts = s["date_range"].split("–")
        if len(parts) == 2:
            # approximate from total / 23 videos/day
            n = max(1, round(s["total"] / max(s["total"] / 90, 1)))
            return f"~{n} days"
    except Exception:
        pass
    return "a few months"


def _dead_zone(hour_data: dict) -> str:
    dead = [h for h in range(24) if hour_data.get(h, 0) == 0]
    if not dead:
        return "You never sleep. Concerning."
    if len(dead) == 1:
        return f"{dead[0]}:00 — your only break."
    return f"{dead[0]}–{dead[-1]}h — proof you actually sleep."


# ─────────────────────────────────────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Turn a Google Takeout watch-history.html into a fun visual report."
    )
    parser.add_argument("input", help="Path to watch-history.html")
    parser.add_argument(
        "--output", "-o",
        default=None,
        help="Output HTML file (default: <input_dir>/youtube_report.html)",
    )
    parser.add_argument(
        "--open", action="store_true",
        help="Open the report in your default browser after generating it.",
    )
    args = parser.parse_args()

    input_path = os.path.abspath(args.input)
    if not os.path.isfile(input_path):
        print(f"Error: file not found — {input_path}")
        sys.exit(1)

    output_path = args.output or os.path.join(
        os.path.dirname(input_path), "youtube_report.html"
    )
    output_path = os.path.abspath(output_path)

    print(f"📂  Parsing  {input_path} …")
    records = parse_watch_history(input_path)
    print(f"✅  Found    {len(records):,} watch entries")

    if not records:
        print("No records found — is this a Google Takeout watch-history.html?")
        sys.exit(1)

    print("🔢  Computing stats …")
    stats = compute_stats(records)

    print("🎨  Generating report …")
    html = generate_html(stats)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"✨  Report saved to:\n    {output_path}")

    if args.open:
        webbrowser.open(f"file://{output_path}")


if __name__ == "__main__":
    main()
