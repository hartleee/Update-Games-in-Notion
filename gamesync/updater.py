"""Writing a matched game into a Notion row (the normal sync)."""

from datetime import datetime

from . import config as cfg
from . import hltb, httputil, igdb, notion, report, steam
from .logutil import log
from .textutil import clean_option, now_iso, release_date_str, year_of


def update_page(page, game):
    """Fill the row from an IGDB game. Returns True on success (or in a dry run)."""
    props = page["properties"]
    page_id = page["id"]
    out = {}

    def fillable(name, ptype, optional=False):
        p = notion.optional_prop(props, name, ptype) if optional else notion.usable_prop(props, name, ptype)
        return p is not None and notion.is_empty(p)

    def fill_multi(name, items, optional=False):
        names = []
        for i in items or []:
            n = clean_option(i.get("name") or "")
            if n and n not in names:
                names.append(n)
        if names and fillable(name, "multi_select", optional):
            out[name] = {"multi_select": [{"name": n} for n in names]}

    fill_multi(cfg.PROP_GENRES, game.get("genres"))
    fill_multi(cfg.PROP_PLATFORMS, game.get("platforms"))
    fill_multi(cfg.PROP_PERSPECTIVE, game.get("player_perspectives"), optional=True)
    fill_multi(cfg.PROP_MODES, game.get("game_modes"), optional=True)
    fill_multi(cfg.PROP_THEMES, game.get("themes"), optional=True)

    # Developer
    if game.get("involved_companies") and fillable(cfg.PROP_DEVELOPER, "rich_text"):
        devs = [c["company"]["name"] for c in game["involved_companies"]
                if c.get("developer") and c.get("company")]
        if devs:
            out[cfg.PROP_DEVELOPER] = {"rich_text": [{"text": {"content": ", ".join(devs)[:2000]}}]}

    # Franchises (additive: existing + new)
    fp = notion.usable_prop(props, cfg.PROP_FRANCHISES, "multi_select")
    if fp is not None:
        existing = {f["name"] for f in fp["multi_select"]}
        new = {clean_option(f["name"]) for f in game.get("franchises") or []}
        combined = {clean_option(n) for n in existing | new}
        if combined and combined != existing:
            out[cfg.PROP_FRANCHISES] = {"multi_select": [{"name": n} for n in sorted(combined)]}

    # Release date
    if release_date_str(game) and fillable(cfg.PROP_RELEASE, "date"):
        out[cfg.PROP_RELEASE] = {"date": {"start": release_date_str(game)}}

    # Name always becomes the official name (this is what removes the trigger / link)
    out[cfg.PROP_TITLE] = {"title": [{"text": {"content": game["name"]}}]}

    # Identity columns always describe the matched game (Name is replaced the same way)
    gp = notion.optional_prop(props, cfg.PROP_IGDB_ID, "number")
    if gp is not None and game.get("id") is not None and gp["number"] != game["id"]:
        out[cfg.PROP_IGDB_ID] = {"number": game["id"]}
    link = igdb.game_url(game)
    up = notion.optional_prop(props, cfg.PROP_IGDB_URL, "url")
    if up is not None and link and up["url"] != link:
        out[cfg.PROP_IGDB_URL] = {"url": link}

    # HowLongToBeat and Steam run side by side
    ttc = [(cfg.PROP_TTC_MAIN, "main"), (cfg.PROP_TTC_EXTRA, "main_extra"),
           (cfg.PROP_TTC_COMPLETE, "completionist")]
    ttc_needed = [(n, k) for n, k in ttc if fillable(n, "number")]
    steam_cols = [(cfg.PROP_STEAM_POS, "positive"), (cfg.PROP_STEAM_NEG, "negative"),
                  (cfg.PROP_STEAM_TOTAL, "total")]
    steam_needed = [(n, k) for n, k in steam_cols if fillable(n, "number")]
    appid_needed = fillable(cfg.PROP_STEAM_APPID, "number", optional=True)

    hp = notion.optional_prop(props, cfg.PROP_HLTB_ID, "number")
    pinned = int(hp["number"]) if hp is not None and hp["number"] else None
    hltb_id_needed = hp is not None and hp["number"] is None
    f_hltb = httputil.submit_io(hltb.get_data, game, pinned) if (ttc_needed or hltb_id_needed) else None
    f_steam = httputil.submit_io(steam.get_reviews, game) if (steam_needed or appid_needed) else None

    try:
        hltb_data = f_hltb.result() if f_hltb else None
    except Exception as e:
        log(f"HLTB error for {game['name']}: {e}")
        hltb_data = None
    try:
        steam_data = f_steam.result() if f_steam else None
    except Exception as e:
        log(f"[STEAM] error for {game['name']}: {e}")
        steam_data = None

    if hltb_data:
        for name, k in ttc_needed:
            if hltb_data.get(k) is not None:
                out[name] = {"number": hltb_data[k]}
        if hltb_id_needed and hltb_data.get("id"):
            out[cfg.PROP_HLTB_ID] = {"number": int(hltb_data["id"])}
    if steam_data:
        for name, k in steam_needed:
            out[name] = {"number": steam_data[k]}
        if appid_needed:
            out[cfg.PROP_STEAM_APPID] = {"number": steam_data["app_id"]}

    # Cover
    cover_id = (game.get("cover") or {}).get("image_id")
    cover_prop = props.get(cfg.PROP_COVER)
    existing_cover = cover_prop["files"] if cover_prop and cover_prop["type"] == "files" else []
    url = None
    payload = {"properties": out}
    if cover_id and not existing_cover:
        url = igdb.cover_url(cover_id)
        payload["cover"] = {"external": {"url": url}}
        if cover_prop and cover_prop["type"] == "files":
            out[cfg.PROP_COVER] = {"files": [{"name": "cover.jpg", "type": "external",
                                              "external": {"url": url}}]}

    # Bookkeeping: uncheck Sync, stamp Last Synced, set the status text
    sp = props.get(cfg.PROP_SYNC)
    if sp and sp["type"] == "checkbox" and sp["checkbox"]:
        out[cfg.PROP_SYNC] = {"checkbox": False}
    if notion.usable_prop(props, cfg.PROP_LAST_SYNCED, "date") is not None:
        out[cfg.PROP_LAST_SYNCED] = {"date": {"start": now_iso()}}
    sv = notion.status_payload(page, f"Synced {datetime.now():%Y-%m-%d}")
    if sv:
        out.update(sv)

    # Dry run: record what WOULD change, write nothing
    if cfg.DRY_RUN:
        skip = (cfg.PROP_SYNC, cfg.PROP_STATUS, cfg.PROP_LAST_SYNCED)
        changes = [(name, notion.display_existing(props.get(name)), notion.display_new(value))
                   for name, value in out.items() if name not in skip]
        if "cover" in payload:
            changes.append(("Page cover", "", "IGDB cover image"))
        report.add_row({"kind": "change", "action": "sync", "raw": notion.get_title_text(page),
                        "game": game["name"], "year": year_of(game), "changes": changes})
        log(f"[DRY RUN] would update {notion.get_title_text(page)} -> {game['name']} "
            f"({len(changes)} field(s))")
        return True

    try:
        notion.notion_request("PATCH", f"https://api.notion.com/v1/pages/{page_id}", json=payload)
    except Exception as e:
        log(f"[FAILED UPDATE] {page_id} -> {game['name']}: {e}")
        return False

    log(f"[UPDATED] {game['name']}")

    if url:
        try:
            notion.add_image_block(page_id, url)
        except Exception as e:
            log(f"[COVER BLOCK] could not add image block for {game['name']}: {e}")
    return True
