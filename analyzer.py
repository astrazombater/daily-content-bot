"""Fetch real items from primary/reputable sources, rank them, and de-duplicate."""
from __future__ import annotations

import calendar
import hashlib
import html
import json
import logging
import math
import os
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ephem
import feedparser

from common import request

log = logging.getLogger("bot")
HISTORY_PATH = Path(__file__).with_name("history.json")
MAX_HISTORY = 1000


@dataclass
class Item:
    category: str
    title: str
    url: str
    summary: str
    source: str
    published: datetime
    weight: float = 1.0      # source priority
    anomaly: float = 0.0     # 0..1, how unusual the event is
    score: float = 0.0

    @property
    def key(self) -> str:
        return hashlib.sha256(self.url.strip().lower().encode()).hexdigest()[:20]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["published"] = self.published.strftime("%Y-%m-%d")
        return data


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def clean(text: str, limit: int = 1500) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- sources
def rss(url: str, category: str, source: str, weight: float = 1.0,
        pattern: str | None = None) -> list[Item]:
    feed = feedparser.parse(request("GET", url).content)
    items = []
    for e in feed.entries[:40]:
        title, summary = clean(e.get("title", ""), 250), clean(e.get("summary", ""))
        stamp = e.get("published_parsed") or e.get("updated_parsed")
        if not (title and e.get("link") and stamp):
            continue
        if pattern and not re.search(pattern, f"{title} {summary}", re.I):
            continue
        published = datetime.fromtimestamp(calendar.timegm(stamp), timezone.utc)
        items.append(Item(category, title, e.link, summary, source, published, weight))
    return items


def hacker_news() -> list[Item]:
    hits = request("GET", "https://hn.algolia.com/api/v1/search",
                   params={"tags": "front_page", "hitsPerPage": 30}).json()["hits"]
    items = []
    for h in hits:
        if not h.get("url"):
            continue
        points = h.get("points") or 0
        items.append(Item(
            "tech", clean(h["title"], 250), h["url"],
            f"Front page of Hacker News with {points} points. Headline only; "
            "no article text is available.",
            "Hacker News", parse_iso(h["created_at"]), 0.6, min(points / 1000, 1.0)))
    return items


def spaceflight_news() -> list[Item]:
    data = request("GET", "https://api.spaceflightnewsapi.net/v4/articles/",
                   params={"limit": 30, "ordering": "-published_at"}).json()
    return [Item("space", clean(a["title"], 250), a["url"], clean(a.get("summary", "")),
                 a.get("news_site", "Spaceflight News"), parse_iso(a["published_at"]), 1.1)
            for a in data["results"]]


def arxiv(query: str, category: str) -> list[Item]:
    time.sleep(3)  # arXiv asks API clients to space out requests
    items = rss("https://export.arxiv.org/api/query?search_query=" + query +
                "&sortBy=submittedDate&sortOrder=descending&max_results=15",
                category, "arXiv preprint (not yet peer reviewed)", 0.85)
    return items


def europe_pmc(query: str, category: str) -> list[Item]:
    """Recent research. Used for the 'zombie' parasite and manipulation niches."""
    end = utcnow().date()
    start = end - timedelta(days=120)
    data = request(
        "GET", "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params={"query": f"({query}) AND FIRST_PDATE:[{start} TO {end}] AND HAS_ABSTRACT:Y",
                "format": "json", "resultType": "core", "pageSize": 25,
                "sort": "P_PDATE_D desc"}).json()
    items = []
    for r in data.get("resultList", {}).get("result", []):
        if not (r.get("title") and r.get("firstPublicationDate")):
            continue
        url = f"https://europepmc.org/article/{r['source']}/{r['id']}"
        journal = r.get("journalInfo", {}).get("journal", {}).get("title", "preprint")
        items.append(Item(category, clean(r["title"], 250), url,
                          clean(r.get("abstractText", "")), f"{journal} via Europe PMC",
                          parse_iso(r["firstPublicationDate"]), 0.9))
    return items


def who_outbreaks() -> list[Item]:
    data = request("GET", "https://www.who.int/api/news/diseaseoutbreaknews",
                   params={"$orderby": "PublicationDateAndTime desc", "$top": 10}).json()
    items = []
    for r in data.get("value", []):
        slug = r.get("ItemDefaultUrl") or r.get("UrlName")
        date = r.get("PublicationDateAndTime") or r.get("PublicationDate")
        if not (slug and date and r.get("Title")):
            continue
        url = "https://www.who.int/emergencies/disease-outbreak-news/item/" + slug.strip("/")
        items.append(Item("viruses", clean(r["Title"], 250), url,
                          clean(r.get("Summary") or r.get("Overview") or "", 6000),
                          "World Health Organization", parse_iso(date), 1.25, 0.5))
    return items


def usgs_quakes() -> list[Item]:
    data = request("GET", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
                          "summary/4.5_week.geojson").json()
    items = []
    for f in data["features"]:
        p = f["properties"]
        mag = p.get("mag") or 0
        if mag < 6.0:
            continue
        when = datetime.fromtimestamp(p["time"] / 1000, timezone.utc)
        summary = (f"Magnitude {mag} earthquake, {p.get('place')}. Depth "
                   f"{f['geometry']['coordinates'][2]} km. Tsunami flag: {p.get('tsunami')}.")
        items.append(Item("survival", clean(p["title"], 250), p["url"], summary,
                          "USGS", when, 1.1, min(max((mag - 6) / 2, 0), 1)))
    return items


def nasa_fires() -> list[Item]:
    data = request("GET", "https://eonet.gsfc.nasa.gov/api/v3/events",
                   params={"category": "wildfires", "status": "open", "days": 7}).json()
    items = []
    for ev in data.get("events", []):
        geo = ev.get("geometry") or []
        if not geo or "prescribed" in ev["title"].lower():
            continue
        last = geo[-1]
        size, unit = last.get("magnitudeValue"), last.get("magnitudeUnit")
        sources = ev.get("sources") or [{}]
        summary = f"Open wildfire event tracked by NASA EONET: {ev['title']}."
        if size:
            summary += f" Latest reported size: {size} {unit}."
        items.append(Item("fires", clean(ev["title"], 250),
                          sources[0].get("url") or ev["link"], summary, "NASA EONET",
                          parse_iso(last["date"]), 1.0,
                          min(math.log10(size + 1) / 6, 1.0) if size else 0.0))
    return items


def sky_today() -> list[Item]:
    """Astrology: real computed positions, clearly framed as tradition/entertainment."""
    now = utcnow()
    signs = ("Aries Taurus Gemini Cancer Leo Virgo Libra Scorpio "
             "Sagittarius Capricorn Aquarius Pisces").split()

    def sign(body) -> str:
        body.compute(now)
        equ = ephem.Equatorial(body.ra, body.dec, epoch=now)
        lon = math.degrees(ephem.Ecliptic(equ, epoch=now).lon) % 360
        return signs[int(lon // 30)]

    moon = ephem.Moon(now)
    day = now.strftime("%Y-%m-%d")
    summary = (f"On {day} the Moon is in tropical zodiac sign {sign(ephem.Moon())} and the "
               f"Sun is in {sign(ephem.Sun())}. Moon illumination: {moon.phase:.0f} percent. "
               "Positions are computed astronomy; zodiac meanings are tradition, not science.")
    return [Item("astrology", f"Today's sky: Moon in {sign(ephem.Moon())}",
                 f"https://en.wikipedia.org/wiki/Astrological_sign#{day}", summary,
                 "computed with PyEphem", now, 0.55)]


SOURCES = {
    "hacker_news": hacker_news,
    "spaceflight_news": spaceflight_news,
    "nasa": lambda: rss("https://www.nasa.gov/news-release/feed/", "space", "NASA", 1.2),
    "arxiv_ai": lambda: arxiv("cat:cs.AI", "ai"),
    "arxiv_cosmology": lambda: arxiv("cat:astro-ph.CO", "cosmology"),
    "arxiv_planets": lambda: arxiv("cat:astro-ph.EP", "planets"),
    "anime_news": lambda: rss("https://www.animenewsnetwork.com/news/rss.xml",
                              "anime", "Anime News Network"),
    "who": who_outbreaks,
    "zombie_science": lambda: europe_pmc(
        'TITLE:"Ophiocordyceps" OR ABSTRACT:"zombie ant" OR '
        'ABSTRACT:"parasitic manipulation of host behaviour"', "zombies"),
    "manipulation": lambda: europe_pmc(
        'TITLE:"psychological manipulation" OR TITLE:"social engineering attacks" OR '
        'TITLE:"misinformation susceptibility" OR TITLE:"dark patterns"', "manipulation"),
    "usgs": usgs_quakes,
    "nasa_fires": nasa_fires,
    "world": lambda: rss("https://feeds.bbci.co.uk/news/world/rss.xml", "world", "BBC News"),
    "sky_today": sky_today,
}

# How old an item may be before it is ignored (days).
MAX_AGE = {"zombies": 120, "manipulation": 120, "viruses": 45, "space": 4, "tech": 3,
           "ai": 6, "cosmology": 6, "planets": 6, "anime": 4, "survival": 5,
           "fires": 7, "world": 3, "astrology": 1}


def fetch_all() -> list[Item]:
    wanted = [s.strip() for s in os.getenv("SOURCES", "").split(",") if s.strip()]
    items: list[Item] = []
    for name, fetch in SOURCES.items():
        if wanted and name not in wanted:
            continue
        try:
            got = fetch()
            log.info("source %-16s %3d items", name, len(got))
            items.extend(got)
        except Exception as exc:  # one broken source must not stop the run
            log.warning("source %s failed: %s", name, exc)
    return items


# ---------------------------------------------------------------- history
def load_history(path: Path = HISTORY_PATH) -> dict:
    if not path.exists():
        return {"posts": []}
    # A corrupt file raises on purpose: continuing would repeat old posts.
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("posts", [])
    return data


def save_history(history: dict, path: Path = HISTORY_PATH) -> None:
    history["posts"] = history["posts"][-MAX_HISTORY:]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def tokens(title: str) -> set[str]:
    stop = {"the", "and", "for", "with", "from", "that", "this", "new", "its", "are", "how"}
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2 and w not in stop}


def is_duplicate(item: Item, history: dict) -> bool:
    mine = tokens(item.title)
    for post in history["posts"]:
        if post["key"] == item.key:
            return True
        # Templated titles (astrology) differ only by date, so compare URL only.
        if item.category == "astrology":
            continue
        theirs = tokens(post["title"])
        if mine and theirs and len(mine & theirs) / len(mine | theirs) >= 0.6:
            return True
    return False


# ---------------------------------------------------------------- ranking
def rank(items: list[Item], history: dict, now: datetime | None = None) -> list[Item]:
    now = now or utcnow()
    recent = [p["category"] for p in history["posts"][-6:]]
    ranked: list[Item] = []
    seen: set[str] = set()
    for item in items:
        age = (now - item.published).total_seconds() / 86400
        limit = MAX_AGE.get(item.category, 4)
        if age < -1 or age > limit or item.key in seen or is_duplicate(item, history):
            continue
        seen.add(item.key)
        freshness = math.exp(-max(age, 0) / (limit / 2))
        score = item.weight * (freshness + 0.8 * item.anomaly)
        # Rotate niches: recently used categories are pushed down.
        score *= 0.35 ** recent.count(item.category)
        if recent and recent[-1] == item.category:
            score *= 0.5
        item.score = round(score, 4)
        ranked.append(item)
    return sorted(ranked, key=lambda i: i.score, reverse=True)
