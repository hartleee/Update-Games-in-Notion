"""Refreshing Steam review counts on rows that were synced earlier."""

import time

from . import config as cfg
from . import igdb, notion, report, steam
from .logutil import log
from .textutil import now_iso, query_variants

def steam_columns():
    return [(cfg.PROP_STEAM_POS, "positive"), (cfg.PROP_STEAM_NEG, "negative"),
            (cfg.PROP_STEAM_TOTAL, "total")]


def has_steam_props(page):
    props = page["properties"]
    return any(props.get(n, {}).get("type") == "number" for n, _ in steam_columns())


def select_candidates(pages, state, now=None):
    """Rows worth refreshing: not flagged for a normal sync, have Steam columns, and are due."""
    now = now or time.time()
    min_age = cfg.REFRESH_MIN_AGE_DAYS * 86400
    missing_age = cfg.REFRESH_RETRY_MISSING_DAYS * 86400
    out = []
    for p in pages:
        pid = p["id"]
        if not notion.get_title_text(p) or notion.should_sync(p) or not has_steam_props(p):
            continue
        if not cfg.FORCE_REFRESH:
            last = max(state["refresh"].get(pid, 0), notion.last_synced_ts(p) or 0)
            if now - last < min_age:
                continue
            if now - state["no_steam"].get(pid, 0) < missing_age:
                continue
        out.append(p)
    return out


def _number(props, name):
    p = props.get(name)
    if p and p.get("type") == "number" and p.get("number"):
        return int(p["number"])
    return None


def needs_igdb_lookup(page):
    """True when the row has no Steam App ID, IGDB ID or IGDB link to go on (so it must be searched)."""
    props = page["properties"]
    return not (_number(props, cfg.PROP_STEAM_APPID) or _number(props, cfg.PROP_IGDB_ID)
                or notion.get_igdb_column_slug(page))


def planned_searches(page):
    """Searches a refresh may need for this row (so they can be batched up front)."""
    if not needs_igdb_lookup(page):
        return []
    name = notion.get_title_text(page)
    year = notion.get_release_year(page)
    pairs = [(v, year) for v in query_variants(name)]
    if year:
        pairs += [(v, None) for v in query_variants(name)]
    return pairs


def resolve_app_id(page, token):
    """-> {"app_id", "game", "reason"}; reason is set when no app id could be found."""
    props = page["properties"]
    app_id = _number(props, cfg.PROP_STEAM_APPID)
    if app_id:
        return {"app_id": app_id, "game": None, "reason": None}

    igdb_id = _number(props, cfg.PROP_IGDB_ID)
    slug = notion.get_igdb_column_slug(page)
    if igdb_id:
        game = igdb.get_game_by_id(igdb_id, token)
    elif slug:
        game = igdb.get_game_by_slug(slug, token)
    else:
        name = notion.get_title_text(page)
        year = notion.get_release_year(page)
        status, payload = igdb.find_main_game(name, token, year)
        if status == "none" and year:
            status, payload = igdb.find_main_game(name, token, None)
        if status == "ambiguous":
            return {"app_id": None, "game": None, "reason": "ambiguous"}
        game = payload if status == "pick" else None

    if not game:
        return {"app_id": None, "game": None, "reason": "nomatch"}
    app_id = steam.find_app_id(game)
    if not app_id:
        return {"app_id": None, "game": game, "reason": "nosteam"}
    return {"app_id": app_id, "game": game, "reason": None}


def refresh_page(page, token):
    """
    Update one row's Steam counts (overwriting old values).
    -> {"status": "refreshed"|"unchanged"|"nosteam"|"nomatch"|"ambiguous"|"failed", "raw", "page"}
    """
    raw = notion.get_title_text(page)
    base = {"raw": raw, "page": page}
    try:
        res = resolve_app_id(page, token)
        if not res["app_id"]:
            return {**base, "status": res["reason"]}

        data = steam.fetch_reviews(res["app_id"])
        if data is steam.MISSING:
            return {**base, "status": "nosteam"}
        if data is None:
            return {**base, "status": "failed"}

        props = page["properties"]
        out = {}
        for name, key in steam_columns():
            p = notion.usable_prop(props, name, "number")
            if p is not None and p["number"] != data[key]:
                out[name] = {"number": data[key]}

        ip = notion.optional_prop(props, cfg.PROP_STEAM_APPID, "number")
        if ip is not None and ip["number"] is None:
            out[cfg.PROP_STEAM_APPID] = {"number": res["app_id"]}
        gp = notion.optional_prop(props, cfg.PROP_IGDB_ID, "number")
        if gp is not None and gp["number"] is None and res["game"]:
            out[cfg.PROP_IGDB_ID] = {"number": res["game"]["id"]}
        up = notion.optional_prop(props, cfg.PROP_IGDB_URL, "url")
        if up is not None and not up["url"] and res["game"] and igdb.game_url(res["game"]):
            out[cfg.PROP_IGDB_URL] = {"url": igdb.game_url(res["game"])}

        changed = any(k in out for k in (n for n, _ in steam_columns()))
        if notion.usable_prop(props, cfg.PROP_LAST_SYNCED, "date") is not None:
            out[cfg.PROP_LAST_SYNCED] = {"date": {"start": now_iso()}}

        if cfg.DRY_RUN:
            if changed:
                changes = [(n, notion.display_existing(props.get(n)), notion.display_new(v))
                           for n, v in out.items() if n != cfg.PROP_LAST_SYNCED]
                report.add_row({"kind": "change", "action": "refresh", "raw": raw,
                                "game": raw, "year": None, "changes": changes})
                log(f"[DRY RUN] would refresh Steam reviews for {raw}")
        elif out:
            notion.notion_request("PATCH", f"https://api.notion.com/v1/pages/{page['id']}",
                                  json={"properties": out})
            if changed:
                log(f"[REFRESHED] {raw}: {data['total']} reviews")

        return {**base, "status": "refreshed" if changed else "unchanged"}
    except Exception as e:
        log(f"Error refreshing '{raw}': {e}")
        return {**base, "status": "failed"}
