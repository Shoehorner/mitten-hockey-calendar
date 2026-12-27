"""Turn the published Mitten Hockey Schedule page into calendar feeds.

Reads the public page, turns each game card into an event, and writes one .ics
file per feed plus a subscribe page. It never changes the website. If the page
can't be read in full, it stops and leaves the last good feeds in place.

    python3 build_feeds.py                  read the live page, write site/
    python3 build_feeds.py --page FILE      read a saved copy instead
"""
import argparse
import html
import json
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PAGE_API = ("https://public-api.wordpress.com/wp/v2/sites/257822266/pages/368"
            "?_fields=modified,content")
SCHEDULE_URL = "https://mittenhockey.net/schedule/"
SITE_URL = "https://calendar.mittenhockey.net"      # people subscribe to this, so it must not change
EASTERN = ZoneInfo("America/Detroit")
GAME_LENGTH = timedelta(hours=2, minutes=30)
KEEP_PAST_DAYS = 30

# File name (people subscribe to these, so they must not change) -> name people see, and the exact
# names used in game titles.
TEAMS = {
    "red-wings": ("Detroit Red Wings", ["Red Wings"]),
    "clutch": ("Detroit Clutch", ["Clutch"]),
    "griffins": ("Grand Rapids Griffins", ["Griffins"]),
    "walleye": ("Toledo Walleye", ["Walleye"]),
    "michigan": ("Michigan Wolverines", ["Michigan"]),
    "michigan-state": ("Michigan State Spartans", ["Michigan State"]),
    "western-michigan": ("Western Michigan Broncos", ["Western Michigan"]),
    "michigan-tech": ("Michigan Tech Huskies", ["Michigan Tech"]),
    "northern-michigan": ("Northern Michigan Wildcats", ["Northern Michigan"]),
    "ferris-state": ("Ferris State Bulldogs", ["Ferris State"]),
    "lake-superior-state": ("Lake Superior State Lakers", ["Lake Superior State"]),
    "lumberjacks": ("Muskegon Lumberjacks", ["Lumberjacks", "Muskegon Lumberjacks"]),
    "ntdp": ("USA Hockey NTDP", ["NTDP", "NTDP U18", "NTDP U17"]),
    "firebirds": ("Flint Firebirds", ["Firebirds", "Flint Firebirds"]),
    "spirit": ("Saginaw Spirit", ["Spirit", "Saginaw Spirit"]),
}
TEAM_BY_NAME = {n: key for key, (_, names) in TEAMS.items() for n in names}

# Level badge on the page -> group feed.
GROUPS = {
    "pro": ("Pro teams", ["NHL", "PWHL", "AHL", "ECHL"]),
    "college": ("College", ["NCAA"]),
    "juniors": ("Juniors and NTDP", ["USHL", "NTDP", "OHL"]),
    "international": ("International", ["World Juniors", "Spengler Cup", "Worlds"]),
}
GROUP_BY_BADGE = {b: key for key, (_, badges) in GROUPS.items() for b in badges}

MONTHS = {m: i for i, m in enumerate(
    "Jan. Feb. March April May June July Aug. Sept. Oct. Nov. Dec.".split(), 1)}


class PageError(Exception):
    """The page didn't look the way it should, so nothing was written."""


# ---------- reading the page ----------

def text(markup):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def find(pattern, markup):
    m = re.search(pattern, markup, re.S)
    return text(m.group(1)) if m else ""


def page_day(label, near):
    """'Dec. 28' -> the date with that month and day closest to `near`."""
    m = re.search(r"([A-Z][a-z]+\.?) (\d{1,2})$", label)
    if not m or m.group(1) not in MONTHS:
        raise PageError(f"Can't read the date {label!r}")
    options = []
    for year in (near.year - 1, near.year, near.year + 1):
        try:
            options.append(date(year, MONTHS[m.group(1)], int(m.group(2))))
        except ValueError:      # Feb. 29
            pass
    return min(options, key=lambda d: abs(d - near))


def read_card(card, day):
    g = {
        "date": day.isoformat(),
        "when": find(r"<strong[^>]*>(.*?)</strong>", card),
        "level": find(r"<span (?:class='mh-l'|style='[^']*border:1\.5px solid[^']*')>(.*?)</span>", card),
        "title": find(r"<div (?:class='mh-t'|style='[^']*font-size:21px[^']*')>(.*?)</div>", card),
        "tv": find(r"<span (?:class='mh-tv'|style='font-size:14px;color:#333')>(.*?)</span>", card),
        "result": "", "note": "", "venue": "", "who": "", "link": "", "cta": "",
    }
    for pill in re.findall(r"<span (?:class='mh-p'|style='[^']*font-size:13px;font-weight:700;background:#fff[^']*')>(.*?)</span>", card, re.S):
        pill = text(pill)
        is_score = re.search(r"\d+[–-]\d+( \([^)]*\))?$", pill)
        g["result" if is_score and g["when"] == "Final" else "note"] = pill
    # The small lines under the title: the venue, then any Red Wings prospects.
    after_title = re.split(r"<div (?:class='mh-t'|style='[^']*font-size:21px)", card, maxsplit=1)[-1]
    for line in re.findall(r"<div (?:class='mh-[vw]'|style='font-size:[^']*')>(.*?)</div>", after_title, re.S):
        line = text(line)
        if line.startswith("Red Wings prospect"):
            g["who"] = line
        elif not g["venue"]:
            g["venue"] = line
    link = re.search(r"<a href='([^'#][^']*)' (?:class='mh-a'|style='font-size:15px[^']*')>(.*?)</a>", card, re.S)
    if link:
        g["link"], g["cta"] = html.unescape(link.group(1)), text(link.group(2)).rstrip(" ›")
    if not (g["when"] and g["title"] and g["level"]):
        raise PageError(f"A game card on {day} is missing its time, title, or level: {text(card)[:120]!r}")
    if g["when"] not in ("Final", "TBD") and not re.fullmatch(r"\d{1,2}:\d{2} [AP]M", g["when"]):
        raise PageError(f"Can't read the time {g['when']!r} for {g['title']} on {day}")
    return g


def read_page(markup, near):
    """Return (first day shown, last day shown, games)."""
    m = re.search(r"<span [^>]*>([A-Z][a-z]+\.? \d{1,2}–[^<]+)</span>", markup)
    if not m or "–" not in m.group(1):
        raise PageError("Can't find the two-week date range at the top of the page")
    first = page_day(html.unescape(m.group(1)).split("–")[0], near)
    last = first + timedelta(13)

    games = []
    for block in re.split(r"(?=<h2 )", markup)[1:]:
        heading = find(r"<h2[^>]*>(.*?)</h2>", block)
        if not re.match(r"(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, ", heading):
            continue            # the sidebar
        day = page_day(heading, near)
        if not first <= day <= last or day.strftime("%A") != heading.split(",")[0]:
            raise PageError(f"{heading!r} doesn't fit the page's dates")
        cards = re.split(r"(?=<div (?:class='mh-c'|style='display:flex;flex-wrap:wrap;align-items:center;gap:8px 24px))", block)
        said = re.search(r">(\d+) games?</span>", cards[0])
        if (int(said.group(1)) if said else 0) != len(cards) - 1:
            raise PageError(f"{heading}: the page says {said.group(1) if said else 0} games, but {len(cards) - 1} were found")
        games += [read_card(c, day) for c in cards[1:]]
    if not games:
        raise PageError("No games found on the page")
    return first, last, games


# ---------- keeping events steady between runs ----------

def teams_in(title):
    sides = re.split(r" vs\. | at ", title)
    return sorted({TEAM_BY_NAME[s] for s in sides if s in TEAM_BY_NAME})


def game_id(g, taken):
    """The same game keeps its id when its time, opponent, or TV changes."""
    slug = "-".join(teams_in(g["title"])) or re.sub(r"[^a-z0-9]+", "-", f"{g['level']} {g['title']}".lower()).strip("-")
    base = uid = f"{g['date']}-{slug}"
    n = 1
    while uid in taken:
        n += 1
        uid = f"{base}-{n}"
    return uid


def placeholder_start(g, saved, games):
    """The start time of the "opponents TBD" event that a finished game replaces.

    Needed only when a tournament game is named and finished between two runs.
    """
    showing = {(o["date"], o["venue"], o["when"]) for o in games}
    slots = [o for o in saved.values()
             if o["title"].endswith("opponents TBD") and o["start"]
             and (o["date"], o["venue"], o["level"]) == (g["date"], g["venue"], g["level"])
             and (o["date"], o["venue"], o["start"]) not in showing]
    # With two candidates, guessing could show the wrong time.
    return slots[0]["start"] if len(slots) == 1 else ""


def start_time(g, old, saved, games):
    """A finished card shows "Final" where its start time was, so remember it."""
    if g["when"] == "TBD":
        return ""
    if g["when"] != "Final":
        return g["when"]
    return (old or {}).get("start") or placeholder_start(g, saved, games)


def merge(saved, first, last, games, now):
    """Fold today's page into the saved games. Past games stay for a while."""
    cutoff = (now.astimezone(EASTERN).date() - timedelta(KEEP_PAST_DAYS)).isoformat()
    out = {uid: g for uid, g in saved.items() if cutoff <= g["date"] < first.isoformat()}
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    fresh = {}
    for g in games:
        uid = game_id(g, fresh)
        old = saved.get(uid)
        g = {**g, "start": start_time(g, old, saved, games)}
        if old and {k: v for k, v in old.items() if k not in ("changed", "sequence")} == g:
            g["changed"], g["sequence"] = old["changed"], old["sequence"]
        else:
            g["changed"], g["sequence"] = stamp, old["sequence"] + 1 if old else 0
        fresh[uid] = g
    out.update(fresh)
    return dict(sorted(out.items(), key=lambda kv: (kv[1]["date"], kv[0])))


# ---------- writing calendars ----------

def escape(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line):
    """Calendar lines may be at most 75 bytes; longer ones continue after a space."""
    parts, current = [], ""
    for ch in line:
        if len((current + ch).encode()) > 75:
            parts.append(current)
            current = " "
        current += ch
    return "\r\n".join(parts + [current])


def event(uid, g):
    day = date.fromisoformat(g["date"])
    title = g["title"]
    if g["start"]:
        clock = datetime.strptime(g["start"], "%I:%M %p").time()
        begin = datetime.combine(day, clock, EASTERN).astimezone(timezone.utc)
        times = [f"DTSTART:{begin:%Y%m%dT%H%M%SZ}", f"DTEND:{begin + GAME_LENGTH:%Y%m%dT%H%M%SZ}"]
    else:
        times = [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(1):%Y%m%d}"]
        if g["when"] == "TBD":
            title += " (time TBD)"
    notes = [
        f"Final: {g['result']}" if g["result"] else "",
        g["note"],
        g["who"],
        f"Watch: {g['tv']}" if g["tv"] else "",
        f"{g['cta']}: {g['link']}" if g["link"] else "",
        f"Full schedule: {SCHEDULE_URL}",
    ]
    lines = ["BEGIN:VEVENT", f"UID:{uid}@mittenhockey.net", f"DTSTAMP:{g['changed']}",
             f"LAST-MODIFIED:{g['changed']}", f"SEQUENCE:{g['sequence']}", *times,
             f"SUMMARY:{escape(title)}"]
    if g["venue"]:
        lines.append(f"LOCATION:{escape(g['venue'])}")
    lines += [f"DESCRIPTION:{escape(chr(10).join(n for n in notes if n))}",
              f"URL:{g['link'] or SCHEDULE_URL}", f"CATEGORIES:{escape(g['level'])}",
              # Games never mark anyone as busy.
              "TRANSP:TRANSPARENT", "X-MICROSOFT-CDO-BUSYSTATUS:FREE", "END:VEVENT"]
    return lines


def calendar(name, games):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Mitten Hockey//Schedule//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", f"X-WR-CALNAME:{escape(name)}", f"NAME:{escape(name)}",
             "REFRESH-INTERVAL;VALUE=DURATION:PT4H", "X-PUBLISHED-TTL:PT4H"]
    for uid, g in games.items():
        lines += event(uid, g)
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


def feeds(games):
    """Yield (file name, calendar name, games) for every feed."""
    yield "all", "Mitten Hockey: every game", games
    for key, (name, badges) in GROUPS.items():
        yield key, f"Mitten Hockey: {name}", {u: g for u, g in games.items() if g["level"] in badges}
    for key, (name, _) in TEAMS.items():
        yield key, f"Mitten Hockey: {name}", {u: g for u, g in games.items() if key in teams_in(g["title"])}


def subscribe_page():
    def options(items):
        return "".join(f'<option value="{key}" data-name="Mitten Hockey: {name}">{name}</option>' for key, name in items)
    choices = (options([("all", "Every game")])
               + f'<optgroup label="Groups">{options((k, v[0]) for k, v in GROUPS.items())}</optgroup>'
               + f'<optgroup label="One team">{options((k, v[0]) for k, v in TEAMS.items())}</optgroup>')
    page = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
    return page.replace("<!--OPTIONS-->", choices).replace("<!--SITE-->", SITE_URL)


# ---------- running ----------

def fetch():
    request = urllib.request.Request(PAGE_API, headers={"User-Agent": "calendar-feed/1.0"})
    for wait in (5, 30, 0):
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return json.load(reply)
        except (OSError, ValueError) as problem:
            if not wait:
                raise PageError(f"Couldn't load the Schedule page: {problem}")
            time.sleep(wait)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--page")
    ap.add_argument("--state", default="games.json")
    ap.add_argument("--out", default="site")
    args = ap.parse_args(argv)
    try:
        page = json.loads(Path(args.page).read_text()) if args.page else fetch()
        first, last, games = read_page(page["content"]["rendered"], date.fromisoformat(page["modified"][:10]))
    except PageError as problem:
        sys.exit(f"Nothing changed. {problem}")
    state = Path(args.state)
    saved = json.loads(state.read_text()) if state.exists() else {}
    merged = merge(saved, first, last, games, datetime.now(timezone.utc))
    for level in sorted({g["level"] for g in games} - set(GROUP_BY_BADGE)):
        print(f"New level {level!r}: its games are only in the every-game feed until it is added to GROUPS")
    for uid, g in merged.items():
        if g["when"] == "Final" and not g["start"]:
            print(f"No start time for {uid}: it shows as all day until its \"start\" is filled in in {state}")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, title, chosen in feeds(merged):
        (out / f"{name}.ics").write_text(calendar(title, chosen), encoding="utf-8", newline="")
    (out / "index.html").write_text(subscribe_page(), encoding="utf-8")
    state.write_text(json.dumps(merged, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(games)} games on the page, {len(merged)} in the calendar")


if __name__ == "__main__":
    main()
