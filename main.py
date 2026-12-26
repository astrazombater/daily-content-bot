"""fetch -> analyze -> generate -> publish -> update history.json"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import analyzer
import generator
import publisher
from media import make_card

log = logging.getLogger("bot")


def flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes")


def selected_platforms() -> list[str]:
    raw = os.getenv("PLATFORMS") or ",".join(publisher.PUBLISHERS)
    names = [p.strip().lower() for p in raw.split(",") if p.strip()]
    unknown = set(names) - set(publisher.PUBLISHERS)
    if unknown:
        raise SystemExit(f"Unknown platform(s) in PLATFORMS: {sorted(unknown)}")
    return names


def write_preview(item, content) -> None:
    out = Path("out")
    out.mkdir(exist_ok=True)
    (out / "content.json").write_text(json.dumps(
        {"item": item.to_dict(), "content": content}, indent=2, ensure_ascii=False),
        encoding="utf-8")
    (out / "card.jpg").write_bytes(make_card(
        item.category, content["card_headline"], content["card_points"], item.source,
        (1080, 1350)))


def run() -> int:
    dry_run = flag("DRY_RUN")
    platforms = selected_platforms()
    history = analyzer.load_history()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not dry_run and not flag("FORCE") and any(
            p["date"] == today for p in history["posts"]):
        log.info("Already ran today (%s). Set FORCE=true to post again.", today)
        return 0

    log.info("STEP 1/4 fetch")
    items = analyzer.fetch_all()
    log.info("STEP 2/4 analyze")
    ranked = analyzer.rank(items, history)
    if not ranked:
        log.error("No fresh, unused items (%d fetched).", len(items))
        return 1
    for i in ranked[:5]:
        log.info("  %.3f [%s] %s", i.score, i.category, i.title)
    item = ranked[0]

    log.info("STEP 3/4 generate: %s", item.url)
    content = generator.generate(item)
    if dry_run:
        write_preview(item, content)
        log.info("DRY RUN: preview saved in out/. Nothing posted, history unchanged.")
        return 0

    log.info("STEP 4/4 publish to %s", ", ".join(platforms))
    record = {"date": today, "key": item.key, "title": item.title, "url": item.url,
              "category": item.category, "platforms": {}}
    history["posts"].append(record)
    analyzer.save_history(history)  # claim the topic first: never repeat it
    drafts, failed = [], []
    for name in platforms:
        try:
            ref = publisher.PUBLISHERS[name](item, content)
            record["platforms"][name] = f"posted: {ref}"
            log.info("%s: posted %s", name, ref)
        except publisher.Skip as why:
            record["platforms"][name] = f"draft: {why}"
            log.info("%s: draft (%s)", name, why)
            drafts.append(publisher.draft_text(name, item, content))
        except Exception as exc:  # isolate platforms from each other
            failed.append(name)
            unsure = getattr(exc, "ambiguous", False)
            record["platforms"][name] = "unknown: check account" if unsure else "failed"
            log.error("%s: %s", name, exc)
            if not unsure:
                drafts.append(publisher.draft_text(name, item, content))
        analyzer.save_history(history)

    if drafts:
        try:
            log.info("draft issue: %s", publisher.create_draft_issue(item, drafts))
        except Exception as exc:
            log.error("could not create draft issue: %s", exc)
            failed.append("drafts")
    log.info("done. failures: %s", ", ".join(failed) or "none")
    return 1 if failed else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    try:
        sys.exit(run())
    except Exception:
        log.exception("pipeline failed")
        sys.exit(1)
