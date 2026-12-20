"""Steam: find a game's app id and read its review counts."""

import re

from . import config as cfg
from . import httputil
from .logutil import log
from .textutil import compare_key, similarity

class _Missing:
    """Steam answered, but there is no such app (as opposed to a temporary failure -> None)."""

    def __repr__(self):
        return "MISSING"

    def __bool__(self):
        return False


MISSING = _Missing()

STEAM_URL_RE = re.compile(r"store\.steampowered\.com/app/(\d+)")


def app_id_from_game(game):
    """App id from the Steam links IGDB already knows about (no network)."""
    urls = [e.get("url") or "" for e in game.get("external_games") or []]
    urls += [w.get("url") or "" for w in game.get("websites") or []]
    for u in urls:
        m = STEAM_URL_RE.search(u)
        if m:
            return int(m.group(1))
    return None


def search_app_id(name):
    """Fallback: Steam store search by name (needs a near-exact name match)."""
    try:
        httputil.steam_limiter.wait()
        r = httputil.http().get(
            "https://store.steampowered.com/api/storesearch/",
            params={"term": name, "l": "english", "cc": "us"}, timeout=15)
        r.raise_for_status()
        gkey = compare_key(name)
        best, best_score = None, 0
        for item in r.json().get("items", []):
            if item.get("type") != "app":
                continue
            s = similarity(gkey, compare_key(item.get("name", "")))
            if s > best_score:
                best, best_score = item, s
        if best and best_score >= 0.9:
            return int(best["id"])
    except Exception as e:
        log(f"[STEAM SEARCH] error for {name}: {e}")
    return None


def find_app_id(game):
    return app_id_from_game(game) or search_app_id(game["name"])


def fetch_reviews(app_id):
    """
    {"positive", "negative", "total"} for a Steam app;
    MISSING if Steam has no such app; None on a temporary error.
    """
    try:
        httputil.steam_limiter.wait()
        r = httputil.http().get(
            f"https://store.steampowered.com/appreviews/{app_id}",
            params={"json": 1, "language": cfg.STEAM_REVIEW_LANGUAGE, "purchase_type": "all",
                    "num_per_page": 0},
            timeout=15)
        r.raise_for_status()
        body = r.json()
        s = body.get("query_summary")
        if not body.get("success") or not s or s.get("total_reviews") is None:
            return MISSING
        return {
            "positive": s.get("total_positive", 0),
            "negative": s.get("total_negative", 0),
            "total": s.get("total_reviews", 0),
        }
    except Exception as e:
        log(f"[STEAM] error for app {app_id}: {e}")
        return None


def get_reviews(game):
    """{"app_id", "positive", "negative", "total"} for an IGDB game, or None."""
    app_id = find_app_id(game)
    if not app_id:
        log(f"[STEAM] no Steam page found for {game['name']}")
        return None
    data = fetch_reviews(app_id)
    if not data:            # None (error) or MISSING
        return None
    log(f"[STEAM] {game['name']} (app {app_id}): {data['total']} reviews")
    return {"app_id": app_id, **data}
