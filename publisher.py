"""Official-API publishers. Platforms without usable access become GitHub Issue drafts."""
from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone

from requests_oauthlib import OAuth1

from analyzer import Item
from common import ApiError, request
from generator import shorten
from media import make_card

log = logging.getLogger("bot")


class Skip(Exception):
    """Platform is not configured or not allowed; a draft is made instead."""


def need(*names: str) -> list[str]:
    missing = [n for n in names if not os.getenv(n)]
    if missing:
        raise Skip("missing " + ", ".join(missing))
    return [os.environ[n] for n in names]


def store_secret(name: str, value: str) -> None:
    """Save a rotated token back to repo secrets (needs the optional GH_PAT)."""
    print(f"::add-mask::{value}", flush=True)  # hide the new token in Actions logs
    pat = os.getenv("GH_PAT")
    if not pat or not shutil.which("gh"):
        log.warning("%s was renewed but not saved (no GH_PAT). Renew it manually "
                    "before it expires.", name)
        return
    done = subprocess.run(
        ["gh", "secret", "set", name, "--repo", os.environ["GITHUB_REPOSITORY"]],
        input=value, text=True, env={**os.environ, "GH_TOKEN": pat}, capture_output=True)
    if done.returncode:
        log.warning("could not save %s: %s", name, done.stderr.strip()[:200])


def github_api(method: str, path: str, **kwargs):
    token, repo = need("GITHUB_TOKEN", "GITHUB_REPOSITORY")
    return request(method, f"https://api.github.com/repos/{repo}/{path}",
                   headers={"Authorization": f"Bearer {token}",
                            "Accept": "application/vnd.github+json"}, **kwargs).json()


def host_image(jpeg: bytes, name: str) -> str:
    """Commit the card to the repo and return a public URL (repo must be public)."""
    data = github_api("PUT", f"contents/media/{name}", json={
        "message": f"chore: add media {name} [skip ci]",
        "content": base64.b64encode(jpeg).decode()})
    repo = os.environ["GITHUB_REPOSITORY"]
    return f"https://raw.githubusercontent.com/{repo}/{data['commit']['sha']}/media/{name}"


def tags(content: dict, limit: int) -> str:
    return " ".join("#" + t for t in content["hashtags"][:limit])


# ---------------------------------------------------------------- Bluesky (free)
def publish_bluesky(item: Item, content: dict) -> str:
    handle, password = need("BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD")
    base = "https://bsky.social/xrpc/"
    session = request("POST", base + "com.atproto.server.createSession", safe=True,
                      json={"identifier": handle, "password": password}).json()
    auth = {"Authorization": f"Bearer {session['accessJwt']}"}
    card = make_card(item.category, content["card_headline"], content["card_points"],
                     item.source, (1080, 1350))
    blob = request("POST", base + "com.atproto.repo.uploadBlob", safe=True, data=card,
                   headers={**auth, "Content-Type": "image/jpeg"}).json()["blob"]
    label = "Source"
    text = shorten(content["short_post"], 290 - len(label)) + "\n\n" + label
    start = len(text.encode()) - len(label.encode())   # facets use byte offsets
    record = {
        "$type": "app.bsky.feed.post",
        "text": text,
        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "langs": ["en"],
        "facets": [{"index": {"byteStart": start, "byteEnd": len(text.encode())},
                    "features": [{"$type": "app.bsky.richtext.facet#link", "uri": item.url}]}],
        "embed": {"$type": "app.bsky.embed.images", "images": [{
            "image": blob, "alt": content["card_headline"] + ". " +
            " ".join(content["card_points"]),
            "aspectRatio": {"width": 1080, "height": 1350}}]},
    }
    out = request("POST", base + "com.atproto.repo.createRecord", headers=auth, json={
        "repo": session["did"], "collection": "app.bsky.feed.post", "record": record}).json()
    return out["uri"]


# ---------------------------------------------------------------- Instagram
def publish_instagram(item: Item, content: dict) -> str:
    user_id, token = need("IG_USER_ID", "IG_ACCESS_TOKEN")
    host = "https://graph.instagram.com"
    try:  # long-lived tokens last 60 days; refreshing extends them
        fresh = request("GET", host + "/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": token}).json()["access_token"]
        if fresh != token:
            token = fresh
            store_secret("IG_ACCESS_TOKEN", fresh)
    except ApiError as exc:
        log.warning("Instagram token refresh skipped: %s", exc)
    api = f"{host}/{os.getenv('IG_API_VERSION') or 'v26.0'}"

    quota = request("GET", f"{api}/{user_id}/content_publishing_limit", params={
        "fields": "quota_usage", "access_token": token}).json().get("data", [{}])
    if quota and quota[0].get("quota_usage", 0) >= 25:
        raise Skip("Instagram daily publishing quota nearly used")

    card = make_card(item.category, content["card_headline"], content["card_points"],
                     item.source, (1080, 1350))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    image_url = host_image(card, f"{stamp}-{item.key}.jpg")
    caption = (content["instagram_caption"] + f"\n\nSource: {item.source}. AI-assisted.\n\n" +
               tags(content, 5))
    creation = request("POST", f"{api}/{user_id}/media", data={
        "image_url": image_url, "caption": shorten(caption, 2200),
        "access_token": token}).json()["id"]
    for _ in range(20):
        status = request("GET", f"{api}/{creation}", params={
            "fields": "status_code", "access_token": token}).json().get("status_code")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise ApiError(f"Instagram rejected the media: {status}")
        time.sleep(6)
    else:
        raise ApiError("Instagram media processing timed out")
    return request("POST", f"{api}/{user_id}/media_publish", data={
        "creation_id": creation, "access_token": token}).json()["id"]


# ---------------------------------------------------------------- Pinterest
def pinterest_token(api: str) -> str:
    refresh = os.getenv("PINTEREST_REFRESH_TOKEN")
    if not refresh:
        return need("PINTEREST_ACCESS_TOKEN")[0]
    app_id, secret = need("PINTEREST_APP_ID", "PINTEREST_APP_SECRET")
    data = request("POST", f"{api}/oauth/token", safe=True, auth=(app_id, secret),
                   data={"grant_type": "refresh_token", "refresh_token": refresh}).json()
    if data.get("refresh_token") and data["refresh_token"] != refresh:
        store_secret("PINTEREST_REFRESH_TOKEN", data["refresh_token"])
    return data["access_token"]


def publish_pinterest(item: Item, content: dict) -> str:
    board = need("PINTEREST_BOARD_ID")[0]
    api = os.getenv("PINTEREST_API_BASE") or "https://api.pinterest.com/v5"
    token = pinterest_token(api)
    card = make_card(item.category, content["card_headline"], content["card_points"],
                     item.source, (1000, 1500))
    out = request("POST", f"{api}/pins", headers={"Authorization": f"Bearer {token}"}, json={
        "board_id": board,
        "title": content["pinterest_title"],
        "description": shorten(content["pinterest_description"] + " (AI-assisted) " +
                               tags(content, 4), 800),
        "link": item.url,
        "alt_text": shorten(" ".join(content["card_points"]), 500),
        "media_source": {"source_type": "image_base64", "content_type": "image/jpeg",
                         "data": base64.b64encode(card).decode()},
    }).json()
    return out["id"]


# ---------------------------------------------------------------- Reddit
def publish_reddit(item: Item, content: dict) -> str:
    cid, secret, user, password = need("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET",
                                       "REDDIT_USERNAME", "REDDIT_PASSWORD")
    agent = {"User-Agent": f"script:daily-content-bot:1.0 (by /u/{user})"}
    token = request("POST", "https://www.reddit.com/api/v1/access_token", safe=True,
                    auth=(cid, secret), headers=agent,
                    data={"grant_type": "password", "username": user,
                          "password": password}).json().get("access_token")
    if not token:
        raise ApiError("Reddit login failed (check credentials; 2FA blocks password login)")
    body = (content["reddit_body"] + f"\n\nSource: [{item.source}]({item.url})"
            "\n\n^(Automated, AI-assisted post.)")
    out = request("POST", "https://oauth.reddit.com/api/submit",
                  headers={**agent, "Authorization": f"Bearer {token}"},
                  data={"api_type": "json", "kind": "self",
                        "sr": os.getenv("REDDIT_SUBREDDIT") or f"u_{user}",
                        "title": content["reddit_title"], "text": body}).json()
    errors = out.get("json", {}).get("errors")
    if errors:
        raise ApiError(f"Reddit rejected the post: {errors}")
    return out["json"]["data"]["url"]


# ---------------------------------------------------------------- X (paid)
def publish_twitter(item: Item, content: dict) -> str:
    if os.getenv("X_ALLOW_PAID", "").lower() != "true":
        raise Skip("X API is pay-per-use; set variable X_ALLOW_PAID=true to opt in")
    key, secret, token, token_secret = need("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN",
                                            "X_ACCESS_TOKEN_SECRET")
    # Posts containing links cost far more, so dotted names are de-linked.
    text = re.sub(r"(?<=[A-Za-z])\.(?=(com|org|net|gov|io|ai|co)\b)", " dot ",
                  content["short_post"])
    out = request("POST", "https://api.x.com/2/tweets", json={"text": shorten(text, 275)},
                  auth=OAuth1(key, secret, token, token_secret)).json()
    return out["data"]["id"]


# ---------------------------------------------------------------- Drafts
def draft_text(platform: str, item: Item, content: dict) -> str:
    if platform == "quora":
        body = f"**Question:** {content['quora_question']}\n\n{content['quora_answer']}"
    elif platform == "reddit":
        body = f"**Title:** {content['reddit_title']}\n\n{content['reddit_body']}"
    elif platform == "instagram":
        body = content["instagram_caption"] + "\n\n" + tags(content, 5)
    elif platform == "pinterest":
        body = (f"**Title:** {content['pinterest_title']}\n\n"
                f"{content['pinterest_description']}")
    else:
        body = content["short_post"]
    return f"## {platform}\n\n{body}\n\nSource: {item.source} - {item.url}\n"


def create_draft_issue(item: Item, drafts: list[str]) -> str:
    out = github_api("POST", "issues", json={
        "title": shorten(f"Drafts to post: {item.title}", 200),
        "body": "Check the facts against the source, then paste.\n\n" + "\n---\n".join(drafts)})
    return out["html_url"]


def publish_quora(item: Item, content: dict) -> str:
    raise Skip("Quora has no public posting API")


PUBLISHERS = {
    "bluesky": publish_bluesky,
    "instagram": publish_instagram,
    "pinterest": publish_pinterest,
    "reddit": publish_reddit,
    "twitter": publish_twitter,
    "quora": publish_quora,
}
