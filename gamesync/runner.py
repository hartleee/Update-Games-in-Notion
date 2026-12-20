"""Orchestration: find rows to sync, match them, collect choices, update Notion, refresh Steam."""

import argparse
import time
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config as cfg
from . import checks, duplicates, hltb, httputil, igdb, notion, picker, refresh, report, storage, titles, updater
from .logutil import log

# Sync Status texts (no commas: Notion select options can't contain them)
STATUS_NO_MATCH = "No match - edit the name or add a year"
STATUS_NEEDS_CHOICE = "Needs choice - run the script interactively"
STATUS_ERROR = "Error - see data/sync.log"


# =============================================================================
# ONE ROW
# =============================================================================

def process_page(page, token):
    """Match one row and update it. Returns {"status", "raw", "page", ["candidates"]}."""
    raw = ""
    try:
        raw = notion.get_title_text(page)

        slug = notion.igdb_slug_for_sync(page)
        if slug:
            if not notion.find_igdb_slug(page):
                log(f"[PAGE] {raw or slug} (using the link in the '{cfg.PROP_IGDB_URL}' column)")
            game = igdb.get_game_by_slug(slug, token)
            status, payload = ("pick", game) if game else ("none", None)
            raw = raw or slug
        elif not raw:
            return {"status": "skip", "page": page, "raw": raw}
        else:
            parsed = titles.parse_title(raw)
            log(f"[PAGE] {raw}")
            if parsed["type"] == "dlc":
                game = igdb.find_dlc(parsed["base"], parsed["dlc"], token)
                status, payload = ("pick", game) if game else ("none", None)
            elif not parsed["query"]:
                status, payload = "none", None
            else:
                status, payload = igdb.find_main_game(parsed["query"], token, parsed["year"])

        if status == "none":
            log(f"[NO MATCH] {raw}")
            return {"status": "nomatch", "raw": raw, "page": page}

        if status == "ambiguous":
            log(f"[MULTIPLE MATCHES] {raw} -> {len(payload)} candidates")
            return {"status": "ambiguous", "raw": raw, "page": page, "candidates": payload}

        ok = updater.update_page(page, payload)
        return {"status": "done" if ok else "failed", "raw": raw, "page": page, "game": payload}

    except Exception as e:
        log(f"Error processing '{raw}': {e}")
        return {"status": "failed", "raw": raw, "page": page}


# =============================================================================
# SYNC PHASE
# =============================================================================

def _skip_recently_failed(todo, state):
    ttl = cfg.RETRY_FAILED_AFTER_HOURS * 3600
    fresh = []
    for p in todo:
        e = state["failed"].get(p["id"])
        if e and e.get("raw") == notion.get_title_text(p) and time.time() - e.get("ts", 0) < ttl:
            continue  # failed recently with this exact name; wait for an edit or the TTL
        fresh.append(p)
    if len(fresh) != len(todo):
        log(f"{len(todo) - len(fresh)} row(s) skipped (failed recently, name unchanged)")
    return fresh


def sync_phase(todo, state):
    """Returns {"done", "nomatch", "failed", "skipped"} lists of outcomes."""
    if cfg.UNATTENDED:
        todo = _skip_recently_failed(todo, state)
    log(f"{len(todo)} row(s) to sync.")
    result = {"done": [], "nomatch": [], "failed": [], "skipped": []}
    if not todo:
        return result

    token = igdb.get_token()

    # Batch every name search up front (10 per request)
    pairs = []
    for p in todo:
        if notion.igdb_slug_for_sync(p):
            continue
        raw = notion.get_title_text(p)
        if raw:
            pairs += igdb.planned_searches(titles.parse_title(raw))
    igdb.prefetch_searches(pairs, token)

    outcomes = []
    with ThreadPoolExecutor(max_workers=cfg.MAX_WORKERS) as executor:
        futures = [executor.submit(process_page, p, token) for p in todo]
        for f in as_completed(futures):
            outcomes.append(f.result())

    pending = sorted((o for o in outcomes if o["status"] == "ambiguous"),
                     key=lambda o: o["raw"].lower())
    picked_done, picked_failed = [], []

    if pending and not cfg.DRY_RUN and not cfg.UNATTENDED:
        try:
            choices = picker.run_picker(pending)
        except KeyboardInterrupt:
            choices = {}
        jobs = []
        for i, item in enumerate(pending):
            gid = choices.get(i)
            game = next((g for g in item["candidates"] if g["id"] == gid), None) if gid else None
            if game:
                jobs.append((item, game))
            else:
                result["skipped"].append(item)

        with ThreadPoolExecutor(max_workers=cfg.MAX_WORKERS) as executor:
            fut = {executor.submit(updater.update_page, item["page"], game): (item, game)
                   for item, game in jobs}
            for f in as_completed(fut):
                item, game = fut[f]
                if f.result():
                    item["game"] = game
                    picked_done.append(item)
                else:
                    picked_failed.append(item)
    else:
        result["skipped"] = list(pending)  # dry run / unattended: left for an interactive run

    result["done"] = [o for o in outcomes if o["status"] == "done"] + picked_done
    result["nomatch"] = [o for o in outcomes if o["status"] == "nomatch"]
    result["failed"] = [o for o in outcomes if o["status"] == "failed"] + picked_failed
    return result


def record_sync_results(result, state):
    """Status column + failure state for the live (non-dry-run) case."""
    for o in result["nomatch"]:
        notion.mark_status(o["page"], STATUS_NO_MATCH)
    for o in result["skipped"]:
        notion.mark_status(o["page"], STATUS_NEEDS_CHOICE)
    for o in result["failed"]:
        notion.mark_status(o["page"], STATUS_ERROR)

    now = time.time()
    for o in result["done"]:
        state["failed"].pop(o["page"]["id"], None)
    for label, group in (("nomatch", result["nomatch"]), ("ambiguous", result["skipped"]),
                         ("failed", result["failed"])):
        for o in group:
            state["failed"][o["page"]["id"]] = {"raw": o["raw"], "status": label, "ts": now}


# =============================================================================
# DUPLICATES
# =============================================================================

def duplicate_phase(sync, pages, have_all_rows):
    """Warn about rows that, after this run, repeat another row's game. Returns the groups."""
    games = {o["page"]["id"]: o["game"] for o in sync["done"] if o.get("game")}
    if not (cfg.CHECK_DUPLICATES and games):
        return []
    try:
        everything = pages if have_all_rows else notion.get_pages(all_rows=True)
    except Exception as e:
        log(f"[WARN] could not check for duplicate rows: {e}")
        return []
    groups = duplicates.involving(duplicates.find_duplicates(everything, games), set(games))
    duplicates.log_groups(groups)
    if groups and cfg.MARK_DUPLICATES_IN_STATUS and not cfg.DRY_RUN:
        duplicates.mark(groups, set(games))
    return groups


def find_duplicates_mode():
    """--find-duplicates: look at every row, write a report, sync nothing."""
    pages = notion.get_pages(all_rows=True)
    groups = duplicates.find_duplicates(pages)
    log(f"{len(pages)} row(s) checked: {len(groups)} group(s) of possible duplicates.")
    duplicates.log_groups(groups)
    path = report.write_duplicates_report(groups)
    log(f"Report written to {path}")
    if not cfg.UNATTENDED:
        webbrowser.open(path.as_uri())
    return groups


# =============================================================================
# REFRESH PHASE (Steam review counts)
# =============================================================================

def refresh_phase(pages, state):
    """Returns {"refreshed", "unchanged", "nosteam", "other"} counts-by-list of outcomes."""
    candidates = refresh.select_candidates(pages, state)
    log(f"{len(candidates)} row(s) due for a Steam review refresh.")
    result = {"refreshed": [], "unchanged": [], "nosteam": [], "other": []}
    if not candidates:
        return result

    token = igdb.get_token()
    pairs = []
    for p in candidates:
        pairs += refresh.planned_searches(p)
    igdb.prefetch_searches(pairs, token)

    outcomes = []
    with ThreadPoolExecutor(max_workers=cfg.MAX_WORKERS) as executor:
        futures = [executor.submit(refresh.refresh_page, p, token) for p in candidates]
        for f in as_completed(futures):
            outcomes.append(f.result())

    now = time.time()
    for o in outcomes:
        pid = o["page"]["id"]
        st = o["status"]
        if st in ("refreshed", "unchanged"):
            result[st].append(o)
            state["refresh"][pid] = now
            state["no_steam"].pop(pid, None)
        elif st in ("nosteam", "nomatch"):
            result["nosteam"].append(o)
            state["no_steam"][pid] = now
        else:  # ambiguous or failed: try again next time
            result["other"].append(o)
    return result


# =============================================================================
# MAIN
# =============================================================================

def run():
    modes = [m for m, on in (("DRY RUN", cfg.DRY_RUN), ("UNATTENDED", cfg.UNATTENDED),
                             ("REFRESH ONLY", cfg.REFRESH_ONLY),
                             ("+REFRESH", cfg.REFRESH_STEAM and not cfg.REFRESH_ONLY)) if on]
    log(f"=== Game sync started ({', '.join(modes) or 'interactive'}) ===")

    if cfg.FIND_DUPLICATES:
        find_duplicates_mode()
        return

    do_refresh = cfg.REFRESH_STEAM or cfg.REFRESH_ONLY
    pages = notion.get_pages(all_rows=do_refresh)
    state = storage.load_state()

    todo = [] if cfg.REFRESH_ONLY else [p for p in pages if notion.should_sync(p)]
    log(f"{len(pages)} page(s) fetched.")

    sync = sync_phase(todo, state)
    dups = duplicate_phase(sync, pages, do_refresh)
    if cfg.DRY_RUN:
        for g in dups:
            report.add_row({"kind": "duplicate", "group": g})
        for o in sync["nomatch"]:
            report.add_row({"kind": "nomatch", "raw": o["raw"]})
        for o in sync["skipped"]:
            report.add_row({"kind": "ambiguous", "raw": o["raw"], "candidates": o["candidates"]})
    else:
        record_sync_results(sync, state)

    ref = refresh_phase(pages, state) if do_refresh else None

    if cfg.DRY_RUN:
        path = report.write_report()
        log(f"[DRY RUN] report written to {path}")
        if not cfg.UNATTENDED:
            webbrowser.open(path.as_uri())
    else:
        storage.save_state(state)

    summarize(sync, ref, dups)


def summarize(sync, ref, dups=None):
    log("\n" + "=" * 50)
    prefix = "DRY RUN (nothing written) - " if cfg.DRY_RUN else ""
    log(f"{prefix}SYNC: {len(sync['done'])} synced, {len(sync['nomatch'])} no match, "
        f"{len(sync['failed'])} failed, {len(sync['skipped'])} need a choice/skipped")
    for title, group in (("No match (fix the name or add a year, then re-run)", sync["nomatch"]),
                         ("Failed (see errors above)", sync["failed"]),
                         ("Need a choice / skipped", sync["skipped"])):
        if group:
            log(f"{title}:")
            for o in group:
                log(f"  - {o['raw']}")
    if dups:
        log(f"DUPLICATES: {len(dups)} group(s) of rows that look like the same game:")
        for g in dups:
            log(f"  - {duplicates.describe(g)}")
    if hltb.unmatched:
        log(f"HOWLONGTOBEAT: {len(hltb.unmatched)} game(s) without a confident match "
            "(pin one with an 'HLTB ID' value or HLTB_OVERRIDES):")
        for name, why in hltb.unmatched:
            log(f"  - {name} ({why})")
    if ref is not None:
        log(f"{prefix}STEAM REFRESH: {len(ref['refreshed'])} updated, {len(ref['unchanged'])} unchanged, "
            f"{len(ref['nosteam'])} without a Steam page, {len(ref['other'])} to retry later")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sync game details into Notion.")
    ap.add_argument("--dry-run", action="store_true", help="write nothing; produce data/dry_run_report.html")
    ap.add_argument("--unattended", action="store_true", help="no browser or prompts (scheduled runs)")
    ap.add_argument("--refresh-steam", action="store_true",
                    help="after the sync, refresh Steam review counts on rows that are due")
    ap.add_argument("--refresh-only", action="store_true",
                    help="only refresh Steam review counts (skip the normal sync)")
    ap.add_argument("--check", action="store_true",
                    help="check the setup (keys, Notion columns, services) and exit")
    ap.add_argument("--find-duplicates", action="store_true",
                    help="report rows that describe the same game (nothing is synced)")
    ap.add_argument("--force-refresh", action="store_true",
                    help="refresh every row, ignoring the 'refreshed recently' check")
    args = ap.parse_args(argv)      # unknown flags are an error, never a silent live run

    if args.check:
        return checks.run_checks()

    cfg.DRY_RUN = cfg.DRY_RUN or args.dry_run
    cfg.FIND_DUPLICATES = cfg.FIND_DUPLICATES or args.find_duplicates
    cfg.UNATTENDED = cfg.UNATTENDED or args.unattended
    cfg.REFRESH_ONLY = cfg.REFRESH_ONLY or args.refresh_only
    cfg.REFRESH_STEAM = cfg.REFRESH_STEAM or args.refresh_steam or cfg.REFRESH_ONLY
    cfg.FORCE_REFRESH = cfg.FORCE_REFRESH or args.force_refresh

    cfg.validate_env()

    if cfg.CLEAR_IGDB_CACHE_ON_START:
        storage.clear_prefix("igdb")

    if not storage.acquire_lock():
        log("Another sync run is already in progress - exiting.")
        return
    try:
        run()
    except Exception:
        log("FATAL: the run crashed\n" + traceback.format_exc())
        raise
    finally:
        storage.release_lock()
        storage.flush_cache()
        httputil.shutdown_io_pool()
