#!/usr/bin/env python3
"""Keep data/hours.json in step with the Rec's posted open hours.

Source: https://mizzourec.missouri.edu/hours/, a plain WordPress page. Only the
main building's block is read (everything above the first accordion); the pools,
climbing wall and so on keep their own hours and are ignored.

The file holds:
  week        the regular hours, Mon..Sun
  dates       one-off days that beat `week` (holidays, closures, dated weeks).
              Past ones are kept, because they explain days with no counts.
  unparsed    closure rows this script could not turn into a date and hours,
              passed on word for word so a reader can still show them
  checked_at  last time the page was read successfully

A day is {"open": "05:30", "close": "23:00"}, or {"closed": true}. A close of
midnight or later runs past 24:00 ("25:00" is 1 a.m.) so it always sorts after
the open.

If the page is down or its layout changes, nothing is written. The last good
copy stays and its checked_at stops moving, which is how readers know it is old.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

URL = "https://mizzourec.missouri.edu/hours/"
TZ = ZoneInfo("America/Chicago")
DATA = Path(__file__).parent / "data"
OUT = DATA / "hours.json"
# Local only (gitignored). Spaces out requests when run every ten minutes.
ATTEMPT = DATA / ".hours_attempt"

EVERY_HOURS = 3      # how often to look at the page
REWRITE_HOURS = 20   # with no change, how often to commit a fresh checked_at

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DASH = r"\s*(?:-|to|through)\s*"


class LayoutError(Exception):
    """The page loaded but does not look the way this parser expects."""


def clean(fragment: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    text = re.sub("[‐-―−]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_time(text: str, default: str | None = None) -> tuple[int, str | None] | None:
    """Minutes after midnight, plus the a/p it was written with."""
    text = text.strip().lower()
    if text == "noon":
        return 720, "p"
    if text == "midnight":
        return 0, "a"
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(?:([ap])\.?\s*m\.?)?", text)
    if not m or not 1 <= int(m[1]) <= 12 or int(m[2] or 0) > 59:
        return None
    half = m[3] or default
    if not half:
        return None
    return (int(m[1]) % 12 + (12 if half == "p" else 0)) * 60 + int(m[2] or 0), half


def parse_hours(cells: list[str]) -> dict | None:
    """Turn the cells after a day name into one open/close pair, or closed."""
    spans = []
    for cell in cells:
        cell = re.sub(r"\([^)]*\)", "", cell).strip()
        if not cell:
            continue
        if re.fullmatch(r"closed( all day)?\.?", cell, re.I):
            return {"closed": True}
        parts = re.split(DASH, cell, flags=re.I)
        if len(parts) != 2:
            return None
        end = parse_time(parts[1])
        if not end:
            return None
        start = parse_time(parts[0])
        if not start:
            # "4-10 p.m." shares its p.m.; "11-1 p.m." does not.
            start = parse_time(parts[0], end[1])
            if start and start[0] >= end[0]:
                start = parse_time(parts[0], "a" if end[1] == "p" else "p")
        if not start:
            return None
        close = end[0]
        if close <= start[0]:
            if close > 4 * 60:  # a close after 4 a.m. is a misread, not a late night
                return None
            close += 24 * 60
        spans.append((start[0], close))
    if not spans:
        return None
    fmt = lambda m: f"{m // 60:02d}:{m % 60:02d}"  # noqa: E731
    return {"open": fmt(min(s[0] for s in spans)), "close": fmt(max(s[1] for s in spans))}


def near(month: int, day: int, today: date) -> date | None:
    """The page never prints a year, so take whichever one lands closest to today."""
    options = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            options.append(date(year, month, day))
        except ValueError:
            pass
    return min(options, key=lambda d: abs((d - today).days)) if options else None


def parse_dates(text: str, today: date) -> list[date] | None:
    """ "Dec. 13", "Thursday, Nov. 26", "Dec. 24-26", "Dec. 24-Jan. 3", "Nov. 26 and 27"."""
    t = text.lower()
    t = re.sub(r"\b(mon|tues?|wed(nes)?|thu(rs)?|fri|sat(ur)?|sun)(day)?\b\.?,?", " ", t)
    t = re.sub(r",?\s*\b20\d\d\b", " ", t)
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    out: list[date] = []
    month = None
    for piece in re.split(r",|&|\band\b", t):
        piece = piece.strip(" .:")
        if not piece:
            continue
        m = re.fullmatch(rf"(?:{MONTH}\s*)?(\d{{1,2}})(?:{DASH}(?:{MONTH}\s*)?(\d{{1,2}}))?", piece)
        if not m:
            return None
        month = MONTHS.index(m[1]) + 1 if m[1] else month
        if not month:
            return None
        start = near(month, int(m[2]), today)
        if not start:
            return None
        end = start
        if m[4]:
            month = MONTHS.index(m[3]) + 1 if m[3] else month
            end = near(month, int(m[4]), start)
        if not end or not 0 <= (end - start).days <= 45:
            return None
        out += [start + timedelta(days=i) for i in range((end - start).days + 1)]
    return out or None


def parse_page(page: str, today: date) -> dict:
    start = re.search(r"<h2[^>]*>\s*MizzouRec\s*</h2>", page)
    if not start:
        raise LayoutError("no MizzouRec heading")
    block = page[start.end():]
    stop = re.search(r"<section[^>]*accordion", block)
    if not stop:
        raise LayoutError("no accordion after the MizzouRec block")
    block = block[: stop.start()]

    week: dict[str, dict] = {}
    dates: dict[str, dict] = {}
    closures: dict[str, dict] = {}
    unparsed: list[str] = []
    heading = ""
    # Text before a table names it: "Hours for the Week", "Week of Dec. 14-20",
    # "Holidays and Closures", "Events".
    for before, table in re.findall(r"(.*?)<table[^>]*>(.*?)</table>", block, re.S):
        heading = clean(before).lower() or heading
        rows = [
            # A <br> inside a cell separates two spans ("6-9 a.m.<br>11 a.m.-1 p.m.").
            [clean(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>",
                                          re.sub(r"<br\s*/?>", "</td><td>", r), re.S)]
            for r in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S)
        ]
        rows = [r for r in rows if any(r)]
        if rows and all(r[0][:3].title() in DAYS and r[0].lower().endswith("day") for r in rows):
            parsed = {r[0][:3].title(): parse_hours(r[1:]) for r in rows}
            if set(parsed) != set(DAYS) or None in parsed.values():
                raise LayoutError(f"could not read the weekly hours: {rows}")
            dated = re.search(r"week of (.+)$", heading)
            days = parse_dates(dated[1], today) if dated else None
            if dated and not days:
                raise LayoutError(f"could not read the dates in: {heading}")
            for d in days or []:
                dates[d.isoformat()] = parsed[DAYS[d.weekday()]]
            if not days or today in days or not week:
                week = parsed
        elif "holidays and closures" in heading and "events" not in heading:
            for r in rows:
                if re.match(r"(there are )?no (holidays|closures)", r[0], re.I):
                    continue
                days, hours = parse_dates(r[0], today), parse_hours(r[1:])
                if days and hours:
                    for d in days:
                        closures[d.isoformat()] = hours
                else:
                    unparsed.append(": ".join(c for c in r if c))
    if not week:
        raise LayoutError("no weekly hours table")
    if "holidays and closures" not in clean(block).lower():
        raise LayoutError("no Holidays and Closures section")
    return {"week": week, "dates": {**dates, **closures}, "unparsed": unparsed}


def fetch() -> str:
    req = urllib.request.Request(URL, headers={"User-Agent": "mizzou-rec-log"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace")


def update(old: dict, parsed: dict, now: datetime) -> dict | None:
    """The file to write, or None when the current one is still right and recent."""
    today = now.astimezone(TZ).date().isoformat()
    past = {d: h for d, h in old.get("dates", {}).items() if d < today}
    new = {**parsed, "dates": {**past, **parsed["dates"]}}
    same = all(old.get(k) == new[k] for k in new)
    if same:
        age = now - datetime.fromisoformat(old["checked_at"])
        if age < timedelta(hours=REWRITE_HOURS):
            return None
    stamp = now.isoformat(timespec="seconds")
    return {"source": URL, "checked_at": stamp,
            "changed_at": old["changed_at"] if same else stamp, **new}


def main() -> int:
    if "--force" not in sys.argv and ATTEMPT.exists():
        if time.time() - ATTEMPT.stat().st_mtime < EVERY_HOURS * 3600:
            return 0
    DATA.mkdir(exist_ok=True)
    ATTEMPT.touch()

    now = datetime.now(timezone.utc)
    try:
        parsed = parse_page(fetch(), now.astimezone(TZ).date())
    except Exception as exc:  # noqa: BLE001 - keep the last good copy, never fail the collector
        print(f"hours: kept the last good copy, {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0

    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    new = update(old, parsed, now)
    if new is None:
        return 0
    OUT.write_text(json.dumps(new, indent=1, sort_keys=True) + "\n")
    print("hours: " + ("rechecked, no change" if new["changed_at"] != new["checked_at"] else "updated"))
    for row in new["unparsed"]:
        print(f"hours: could not read this closure row: {row}", file=sys.stderr)
    if step_out := os.environ.get("GITHUB_OUTPUT"):
        with open(step_out, "a") as fh:
            fh.write("changed=true\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
