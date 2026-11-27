"""Scrapes Overwatch patch notes and posts new balance updates to a Discord webhook."""
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

WEBHOOK = os.environ["DISCORD_WEBHOOK_URL"]
BASE = "https://overwatch.blizzard.com/en-us/news/patch-notes/live/{y}/{m:02d}/"
STATE_FILE = Path("state.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; OWPatchBot/1.0)"}

# Matches e.g. "Overwatch 2 Retail Patch Notes - November 25, 2025"
TITLE_RE = re.compile(
    r"Overwatch 2 Retail Patch Notes.*?[-–]\s*([A-Z][a-z]+ \d{1,2}, \d{4})"
)
# Where the hero balance section starts / ends. Tweak if Blizzard renames headings.
HERO_START = re.compile(r"^(hero (updates|changes|balance)|balance updates?)\b", re.I)
SECTION_STOP = re.compile(
    r"^(bug fixes|stadium|general|top of post|map|player|competitive|arcade|"
    r"game modes?|6v6|developer comments?: (we|going))", re.I
)


def fetch_month(year, month):
    url = BASE.format(y=year, m=month)
    r = requests.get(url, headers=HEADERS, timeout=30)
    if r.status_code == 404:
        return url, []
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    lines = [l.strip() for l in soup.get_text("\n").splitlines() if l.strip()]

    # Split page text into one chunk per patch entry
    starts = [i for i, l in enumerate(lines) if TITLE_RE.search(l)]
    entries = {}
    for n, i in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        title = lines[i]
        body = lines[i + 1:end]
        # Same title can appear twice (nav/top of page); keep the longer one
        if title not in entries or len(body) > len(entries[title]["body"]):
            entries[title] = {"title": title, "date": TITLE_RE.search(title).group(1),
                              "body": body, "url": url}
    return url, list(entries.values())


def extract_hero_section(body):
    out, capturing = [], False
    for line in body:
        if not capturing:
            if HERO_START.match(line):
                capturing = True
            continue
        if SECTION_STOP.match(line):
            break
        if out and line == out[-1]:  # hero names show up twice (image alt text)
            continue
        out.append(line)
    return out


def to_markdown(lines):
    md = []
    for l in lines:
        bullet = l.lstrip().startswith(("•", "-", "*"))
        text = l.lstrip("•-* ").strip()
        if not bullet and len(text) < 40 and not text.endswith("."):
            md.append(f"\n**{text}**")  # hero / role / ability headings
        else:
            md.append(f"• {text}")
    return "\n".join(md).strip()


def post(entry, hero_md):
    if len(hero_md) > 3800:
        hero_md = hero_md[:3800].rsplit("\n", 1)[0] + "\n\n…*(truncated, see full notes)*"
    payload = {
        "username": "OW Patch Bot",
        "embeds": [{
            "title": entry["title"][:250],
            "url": entry["url"],
            "description": hero_md,
            "color": 0xF99E1A,
            "footer": {"text": "Overwatch 2 • Hero balance changes"},
        }],
    }
    for _ in range(3):
        r = requests.post(WEBHOOK, json=payload, timeout=30)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 2)))
            continue
        r.raise_for_status()
        return
    raise RuntimeError("Discord rate limit not clearing")


def main():
    today = dt.date.today()
    prev = (today.replace(day=1) - dt.timedelta(days=1))
    entries = []
    for y, m in [(prev.year, prev.month), (today.year, today.month)]:
        entries += fetch_month(y, m)[1]
    if not entries:
        print("No entries found; page layout may have changed.")
        sys.exit(1)

    entries.sort(key=lambda e: dt.datetime.strptime(e["date"], "%B %d, %Y"))
    first_run = not STATE_FILE.exists()
    posted = set(json.loads(STATE_FILE.read_text())["posted"]) if not first_run else set()

    for e in entries:
        if e["title"] in posted:
            continue
        posted.add(e["title"])
        if first_run:
            continue  # seed only, don't spam old patches
        hero = extract_hero_section(e["body"])
        if not hero:
            print(f"Skipping (no hero changes): {e['title']}")
            continue
        post(e, to_markdown(hero))
        print(f"Posted: {e['title']}")

    STATE_FILE.write_text(json.dumps({"posted": sorted(posted)}, indent=2))


if __name__ == "__main__":
    main()
