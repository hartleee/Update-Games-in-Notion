"""IGDB: auth, batched searches, lookups by id / link, and candidate ranking."""

import math
import os
import re
import time
from datetime import datetime, UTC

import requests

from . import config as cfg
from . import httputil, storage
from .logutil import log
from .textutil import compare_key, query_variants, similarity

GAME_TYPE_LABELS = {
    0: "Main game", 1: "DLC", 2: "Expansion", 3: "Bundle", 4: "Standalone expansion",
    5: "Mod", 6: "Episode", 7: "Season", 8: "Remake", 9: "Remaster", 10: "Expanded game",
    11: "Port", 12: "Fork", 13: "Pack", 14: "Update",
}

CACHE_PREFIX = "igdb4::"   # bump when the requested fields change

# Results already fetched this run (including empty ones): (query_lower, year) -> list
search_memo = {}

_token = None


def fields():
    return f"""
    name, slug, first_release_date, total_rating_count,
    genres.name, platforms.name, franchises.name,
    player_perspectives.name, game_modes.name, themes.name,
    involved_companies.company.name, involved_companies.developer, involved_companies.publisher,
    cover.image_id, {cfg.IGDB_TYPE_FIELD},
    external_games.url, websites.url
"""


def type_filter():
    return f"{cfg.IGDB_TYPE_FIELD} = ({','.join(str(t) for t in cfg.ALLOWED_GAME_TYPES)})"


def game_url(game):
    """The game's IGDB page, e.g. https://www.igdb.com/games/hades (None without a slug)."""
    slug = (game.get("slug") or "").strip()
    return f"https://www.igdb.com/games/{slug}" if slug else None


def type_label(game):
    t = game.get(cfg.IGDB_TYPE_FIELD)
    if isinstance(t, dict):
        t = t.get("id")
    return GAME_TYPE_LABELS.get(t, "")


def cover_url(image_id, size="t_1080p"):
    return f"https://images.igdb.com/igdb/image/upload/{size}/{image_id}.jpg"


# =============================================================================
# HTTP
# =============================================================================

def get_token(force=False):
    """Twitch app token, fetched once per process."""
    global _token
    if _token and not force:
        return _token
    r = httputil.http().post(
        "https://id.twitch.tv/oauth2/token",
        params={"client_id": os.getenv("IGDB_CLIENT_ID"),
                "client_secret": os.getenv("TWITCH_CLIENT_SECRET"),
                "grant_type": "client_credentials"},
        timeout=20,
    )
    r.raise_for_status()
    _token = r.json()["access_token"]
    return _token


def post(body, token, endpoint="games"):
    """POST an Apicalypse query. Retries rate limits, server errors and dropped connections;
    refreshes an expired token once."""
    last_error = None
    refreshed = False
    for attempt in range(4):
        httputil.igdb_limiter.wait()
        headers = {"Client-ID": os.getenv("IGDB_CLIENT_ID"), "Authorization": f"Bearer {token}"}
        try:
            r = httputil.http().post(f"https://api.igdb.com/v4/{endpoint}", headers=headers,
                                     data=body.encode("utf-8"), timeout=30)
        except requests.RequestException as e:
            last_error = e
            time.sleep(1 + attempt)
            continue

        if r.status_code == 401 and not refreshed:
            refreshed = True
            token = _token if (_token and _token != token) else get_token(force=True)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            last_error = Exception(f"HTTP {r.status_code}")
            time.sleep(1 + attempt)
            continue
        if r.status_code != 200:
            log(f"IGDB ERROR {r.status_code}: {r.text[:400]}")
        r.raise_for_status()
        return r.json()
    raise Exception(f"IGDB request failed after retries: {last_error}")


# =============================================================================
# SEARCH (batched 10 per request through the multiquery endpoint)
# =============================================================================

def search_inner(query, year):
    where = [type_filter()]
    if year:
        start_ts = int(datetime(year, 1, 1, tzinfo=UTC).timestamp())
        end_ts = int(datetime(year, 12, 31, 23, 59, 59, tzinfo=UTC).timestamp())
        where.append(f"first_release_date >= {start_ts} & first_release_date <= {end_ts}")
    safe_query = re.sub(r"[\x00-\x1f]", " ", query).replace("\\", "\\\\").replace('"', '\\"')
    return f'search "{safe_query}"; fields {fields()}; where {" & ".join(where)}; limit 20;'


def _cache_key(query, year):
    return f"{CACHE_PREFIX}{query.lower()}::{year}"


def prefetch_searches(pairs, token):
    """Run many (query, year) searches at once, up to 10 per request."""
    need, seen = [], set()
    for q, y in pairs:
        k = (q.lower(), y)
        if k in seen:
            continue
        seen.add(k)
        cached = storage.cache_get(_cache_key(q, y))
        if cached:
            search_memo[k] = cached
        elif k not in search_memo:
            need.append((q, y))

    if not need:
        return
    log(f"[IGDB] {len(need)} search(es) to run in {(len(need) + 9) // 10} batched request(s)")

    for i in range(0, len(need), 10):
        batch = need[i:i + 10]
        body = "\n".join(f'query games "q{j}" {{ {search_inner(q, y)} }};'
                         for j, (q, y) in enumerate(batch))
        try:
            data = post(body, token, endpoint="multiquery")
        except Exception as e:
            log(f"[IGDB] batch failed ({e}); those searches will run one at a time")
            continue
        by_name = {d.get("name"): d.get("result") for d in data}
        for j, (q, y) in enumerate(batch):
            res = by_name.get(f"q{j}")
            if res is None:
                continue
            search_memo[(q.lower(), y)] = res
            if res:  # never cache misses, so they retry next run
                storage.cache_set(_cache_key(q, y), res)


def search(query, token, year=None):
    k = (query.lower(), year)
    if k in search_memo:
        res = search_memo[k]
        log(f"[IGDB] '{query}' ({year or 'any year'}) -> {len(res)} result(s)")
        return res

    cached = storage.cache_get(_cache_key(query, year))
    if cached:
        search_memo[k] = cached
        log(f"[IGDB CACHE] {query} ({year or 'any year'}) -> {len(cached)}")
        return cached

    results = post(search_inner(query, year), token)
    log(f"[IGDB] '{query}' ({year or 'any year'}) -> {len(results)} result(s)")
    search_memo[k] = results
    if results:
        storage.cache_set(_cache_key(query, year), results)
    return results


def _first(results):
    return results[0] if results else None


def get_game_by_id(game_id, token):
    ck = f"{CACHE_PREFIX}id::{game_id}"
    cached = storage.cache_get(ck)
    if cached:
        return cached
    game = _first(post(f"fields {fields()}; where id = {int(game_id)}; limit 1;", token))
    if game:
        storage.cache_set(ck, game)
    return game


def get_game_by_slug(slug, token):
    """Look up the game behind an IGDB link. Ignores the game-type filter on purpose."""
    slug = slug.lower()
    ck = f"{CACHE_PREFIX}slug::{slug}"
    cached = storage.cache_get(ck)
    if cached:
        return cached
    # the slug regex only allows [a-z0-9_-], so it is safe to embed
    game = _first(post(f'fields {fields()}; where slug = "{slug}"; limit 1;', token))
    if game:
        storage.cache_set(ck, game)
    return game


# =============================================================================
# MATCHING
# =============================================================================

def popularity(game):
    return game.get("total_rating_count") or 0


def rank_candidates(query, games):
    """Order candidates for the picker: name similarity, nudged by how widely rated they are."""
    if not games:
        return []
    qkey = compare_key(query)
    max_log = max(math.log10(1 + popularity(g)) for g in games) or 1.0
    w = cfg.POPULARITY_WEIGHT

    def key(g):
        sim = similarity(qkey, compare_key(g["name"]))
        pop = math.log10(1 + popularity(g)) / max_log
        return (1 - w) * sim + w * pop

    return sorted(games, key=key, reverse=True)


def decide_match(query, results):
    """
    Returns ("pick", game) | ("ambiguous", [games, best first]) | ("none", None)

    - exactly one exact-name match            -> pick it
    - several exact-name matches              -> ask (e.g. Doom 1993 vs Doom 2016)
    - no exact match: clear winner on score   -> pick it, otherwise ask
    """
    if not results:
        return "none", None

    qkey = compare_key(query)
    scored = sorted(
        ((similarity(qkey, compare_key(g["name"])), g) for g in results),
        key=lambda x: x[0], reverse=True,
    )

    exact = [g for s, g in scored if qkey and compare_key(g["name"]) == qkey]
    if len(exact) == 1:
        return "pick", exact[0]
    if len(exact) > 1:
        return "ambiguous", rank_candidates(query, exact)[:cfg.MAX_CANDIDATES]

    best_score, best = scored[0]
    if len(scored) == 1:
        return ("pick", best) if best_score >= cfg.AUTO_PICK_MIN_SCORE else ("ambiguous", [best])

    gap = best_score - scored[1][0]
    if best_score >= cfg.AUTO_PICK_MIN_SCORE and gap >= cfg.AUTO_PICK_GAP:
        return "pick", best
    top = [g for s, g in scored[:cfg.MAX_CANDIDATES]]
    return "ambiguous", rank_candidates(query, top)


def find_main_game(query, token, year=None):
    override = cfg.NAME_OVERRIDES.get(query) or next(
        (v for k, v in cfg.NAME_OVERRIDES.items() if compare_key(k) == compare_key(query)), None)
    if override:
        game = get_game_by_id(override, token)
        log(f"[OVERRIDE] {query} -> IGDB id {override}")
        return ("pick", game) if game else ("none", None)

    attempts = [year] + ([None] if year and cfg.YEAR_FALLBACK_TO_ANY_YEAR else [])
    for y in attempts:
        collected = []
        for variant in query_variants(query):
            results = search(variant, token, y)
            if not results:
                continue
            status, payload = decide_match(query, results)
            if status == "pick":
                return status, payload
            collected.extend(results)       # not convincing on its own: keep it, try the next spelling
        if collected:
            unique = list({g["id"]: g for g in collected}.values())
            return decide_match(query, unique)
    return "none", None


def find_dlc(base_query, dlc_query, token):
    status, payload = find_main_game(base_query, token)
    base = payload if status == "pick" else (payload[0] if status == "ambiguous" else None)
    if not base:
        return None

    results = post(f"fields {fields()}; where parent_game = {base['id']}; limit 50;", token)
    if not results:
        return None
    dkey = compare_key(dlc_query)
    return max(results, key=lambda g: similarity(dkey, compare_key(g["name"])))


def planned_searches(parsed):
    """Every (query, year) a parsed title may search, so they can be batched up front."""
    pairs = []
    if parsed["type"] == "dlc":
        pairs += [(v, None) for v in query_variants(parsed["base"])]
    elif parsed["type"] == "game":
        year = parsed["year"]
        for v in query_variants(parsed["query"]):
            pairs.append((v, year))
            if year and cfg.YEAR_FALLBACK_TO_ANY_YEAR:
                pairs.append((v, None))
    return pairs
