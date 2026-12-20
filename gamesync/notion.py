"""Everything that talks to Notion, plus helpers for reading and displaying its properties."""

import os
import random
import time
from datetime import datetime

import requests

from . import config as cfg
from . import httputil, titles
from .logutil import log, warn_once


# =============================================================================
# REQUESTS
# =============================================================================

def notion_request(method, url, **kwargs):
    """Rate-limited request. Retries rate-limit (429), server (5xx) and network errors only."""
    last_error = None
    for attempt in range(5):
        wait = (2 ** attempt) + random.uniform(0, 1)
        httputil.notion_limiter.wait()
        try:
            r = httputil.http().request(method, url, headers=cfg.notion_headers(), timeout=20, **kwargs)
        except requests.RequestException as e:
            last_error = e
        else:
            if r.status_code == 429 or r.status_code >= 500:
                last_error = Exception(f"HTTP {r.status_code}")
                retry_after = r.headers.get("Retry-After")
                if retry_after:
                    try:
                        wait = float(retry_after)
                    except ValueError:
                        pass
            else:
                if not r.ok:
                    log(f"[NOTION ERROR] {r.status_code}: {r.text[:400]}")
                r.raise_for_status()
                return r
        log(f"[NOTION RETRY] {last_error} -> retrying in {wait:.1f}s")
        time.sleep(wait)
    raise Exception(f"Notion request failed after retries: {last_error}")


def _query_all(url, base_payload):
    pages, cursor = [], None
    while True:
        payload = dict(base_payload)
        if cursor:
            payload["start_cursor"] = cursor
        data = notion_request("POST", url, json=payload).json()
        pages.extend(data["results"])
        log(f"Fetched {len(pages)} pages...")
        if not data.get("has_more"):
            return pages
        cursor = data.get("next_cursor")


def get_pages(all_rows=False):
    """Rows that might need syncing (filtered by Notion), or every row when all_rows=True."""
    r = notion_request("GET", f"https://api.notion.com/v1/databases/{os.getenv('DATABASE_ID')}")
    ds_id = r.json()["data_sources"][0]["id"]
    url = f"https://api.notion.com/v1/data_sources/{ds_id}/query"

    if all_rows:
        return _query_all(url, {})

    clauses = [{"property": cfg.PROP_SYNC, "checkbox": {"equals": True}},
               {"property": cfg.PROP_TITLE, "title": {"contains": "igdb.com/games/"}}]
    for opener, _ in cfg.trigger_pairs():
        clauses.append({"property": cfg.PROP_TITLE, "title": {"starts_with": opener}})
    try:
        return _query_all(url, {"filter": {"or": clauses}})
    except requests.HTTPError:
        log(f"[WARN] Filtered query failed - does a '{cfg.PROP_SYNC}' checkbox property exist? "
            "Fetching every row and filtering locally instead.")
        return _query_all(url, {})


def get_schema():
    """{property name: type} from the database definition itself (works on an empty database)."""
    r = notion_request("GET", f"https://api.notion.com/v1/databases/{os.getenv('DATABASE_ID')}")
    sources = r.json().get("data_sources") or []
    if not sources:
        raise RuntimeError("the database has no data source")
    ds = notion_request("GET", f"https://api.notion.com/v1/data_sources/{sources[0]['id']}").json()
    schema = {name: p.get("type") for name, p in (ds.get("properties") or {}).items()}
    if schema:
        return schema
    # fall back to the first row's properties
    rows = notion_request("POST", f"https://api.notion.com/v1/data_sources/{sources[0]['id']}/query",
                          json={"page_size": 1}).json().get("results") or []
    return {name: p.get("type") for name, p in rows[0]["properties"].items()} if rows else {}


def add_image_block(page_id, url):
    notion_request(
        "PATCH",
        f"https://api.notion.com/v1/blocks/{page_id}/children",
        json={"children": [{"object": "block", "type": "image",
                            "image": {"type": "external", "external": {"url": url}}}]},
    )


# =============================================================================
# READING PROPERTIES
# =============================================================================

def is_empty(prop):
    if not prop:
        return True
    t = prop["type"]
    if t == "multi_select":
        return not prop["multi_select"]
    if t in ("rich_text", "title"):
        return not "".join(x.get("plain_text", "") for x in prop[t]).strip()
    if t == "date":
        return prop["date"] is None
    if t == "files":
        return not prop["files"]
    if t == "number":
        return prop["number"] is None
    if t == "select":
        return prop["select"] is None
    if t == "url":
        return not prop["url"]
    return False


def usable_prop(props, name, ptype):
    """The property if it exists with the expected type; otherwise warn once and return None."""
    p = props.get(name)
    if not p:
        warn_once(f"missing::{name}", f"Property '{name}' not found in the database - skipping it.")
        return None
    if p["type"] != ptype:
        hint = " Change it to Number in Notion." if ptype == "number" else ""
        warn_once(f"type::{name}", f"Property '{name}' is {p['type']}, expected {ptype}.{hint} Skipping it.")
        return None
    return p


def optional_prop(props, name, ptype):
    """Like usable_prop, but a missing property is silently ignored."""
    if name not in props:
        return None
    return usable_prop(props, name, ptype)


def get_title_text(page):
    prop = page["properties"].get(cfg.PROP_TITLE)
    if not prop or prop["type"] != "title":
        return ""
    return titles.clean_title("".join(t.get("plain_text", "") for t in prop["title"]))


def find_igdb_slug(page):
    """IGDB slug if the Name holds an IGDB link (typed text, a link, or a pasted link mention)."""
    prop = page["properties"].get(cfg.PROP_TITLE)
    if not prop or prop.get("type") != "title":
        return None
    for seg in prop["title"]:
        candidates = [seg.get("plain_text"), seg.get("href")]
        mention = seg.get("mention") or {}
        for key in ("link_mention", "link_preview"):
            m = mention.get(key)
            if isinstance(m, dict):
                candidates += [m.get("href"), m.get("url")]
        for c in candidates:
            slug = titles.extract_igdb_slug(c or "")
            if slug:
                return slug
    return None


def sync_checked(page):
    p = page["properties"].get(cfg.PROP_SYNC)
    return bool(p and p["type"] == "checkbox" and p["checkbox"])


def get_igdb_column_slug(page):
    """Slug of the IGDB link in the optional 'IGDB' column (URL or text column), or None."""
    p = page["properties"].get(cfg.PROP_IGDB_URL)
    if not p:
        return None
    if p.get("type") == "url":
        return titles.extract_igdb_slug(p.get("url") or "")
    if p.get("type") == "rich_text":
        return titles.extract_igdb_slug("".join(x.get("plain_text", "") for x in p["rich_text"]))
    return None


def igdb_slug_for_sync(page):
    """
    The IGDB game a row points at directly: a link typed into Name, else (unless Name starts with
    the ;; trigger, which means "search by this name") the link in the IGDB column. None = search.
    """
    slug = find_igdb_slug(page)
    if slug:
        return slug
    raw = get_title_text(page)
    if raw and titles.strip_trigger(raw) is not None:
        return None
    return get_igdb_column_slug(page)


def should_sync(page):
    raw = get_title_text(page)
    if find_igdb_slug(page):
        return True
    if raw and titles.strip_trigger(raw) is not None:
        return True
    return sync_checked(page) and bool(raw or get_igdb_column_slug(page))

def get_release_year(page):
    p = page["properties"].get(cfg.PROP_RELEASE)
    if p and p.get("type") == "date" and p.get("date") and p["date"].get("start"):
        try:
            return int(p["date"]["start"][:4])
        except ValueError:
            return None
    return None


def last_synced_ts(page):
    """Unix time from the 'Last Synced' date property, or None."""
    p = page["properties"].get(cfg.PROP_LAST_SYNCED)
    if not p or p.get("type") != "date" or not p.get("date"):
        return None
    start = p["date"].get("start")
    try:
        return datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


# =============================================================================
# STATUS COLUMN
# =============================================================================

def status_payload(page, text):
    """Value for the optional 'Sync Status' property, or None if it isn't usable."""
    p = page["properties"].get(cfg.PROP_STATUS)
    if not p:
        return None
    text = text.replace(",", "")
    if p["type"] == "rich_text":
        return {cfg.PROP_STATUS: {"rich_text": [{"text": {"content": text[:200]}}]}}
    if p["type"] == "select":
        return {cfg.PROP_STATUS: {"select": {"name": text[:100]}}}
    return None


def mark_status(page, text):
    if cfg.DRY_RUN:
        return
    payload = status_payload(page, text)
    if not payload:
        return
    try:
        notion_request("PATCH", f"https://api.notion.com/v1/pages/{page['id']}",
                       json={"properties": payload})
    except Exception as e:
        log(f"[STATUS] could not update status: {e}")


# =============================================================================
# DISPLAY (used by the dry-run report)
# =============================================================================

def display_existing(prop):
    if not prop:
        return ""
    t = prop["type"]
    if t == "multi_select":
        return ", ".join(o["name"] for o in prop["multi_select"])
    if t in ("rich_text", "title"):
        return "".join(x.get("plain_text", "") for x in prop[t])
    if t == "date":
        return (prop["date"] or {}).get("start", "")
    if t == "files":
        return f"{len(prop['files'])} file(s)" if prop["files"] else ""
    if t == "number":
        return "" if prop["number"] is None else str(prop["number"])
    if t == "select":
        return (prop["select"] or {}).get("name", "")
    if t == "checkbox":
        return str(prop["checkbox"])
    if t == "url":
        return prop["url"] or ""
    return ""


def display_new(value):
    if "multi_select" in value:
        return ", ".join(o["name"] for o in value["multi_select"])
    if "title" in value:
        return value["title"][0]["text"]["content"]
    if "rich_text" in value:
        return value["rich_text"][0]["text"]["content"]
    if "date" in value:
        return value["date"]["start"]
    if "number" in value:
        return str(value["number"])
    if "files" in value:
        return "IGDB cover image"
    if "select" in value:
        return value["select"]["name"]
    if "checkbox" in value:
        return str(value["checkbox"])
    if "url" in value:
        return value["url"] or ""
    return str(value)
