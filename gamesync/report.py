"""Dry-run report: an HTML page showing what a real run would change."""

import html as htmllib
import threading
from datetime import datetime

from . import config as cfg
from .textutil import year_of

rows = []
_lock = threading.Lock()

# row kinds:
#   "change"    {"action": "sync"|"refresh", "raw", "game", "year", "changes": [(field, before, after)]}
#   "ambiguous" {"raw", "candidates": [igdb games]}
#   "nomatch"   {"raw"}


def add_row(row):
    with _lock:
        rows.append(row)


def reset():
    with _lock:
        rows.clear()


CSS = """
:root { color-scheme: light dark; --bg:#f6f6f7; --card:#fff; --fg:#1b1b1f; --muted:#666; --line:#ddd; --new:#0f7b3f; }
@media (prefers-color-scheme: dark) { :root { --bg:#161618; --card:#212125; --fg:#eee; --muted:#9a9aa3; --line:#38383f; --new:#5fd08b; } }
body { font-family: system-ui, sans-serif; background:var(--bg); color:var(--fg); margin:0; padding:24px 16px 48px; }
.wrap { max-width: 960px; margin: 0 auto; }
h1 { font-size:1.4rem; margin:0 0 4px; } h2 { font-size:1.1rem; margin:28px 0 10px; }
.sub { color:var(--muted); margin-bottom:12px; }
details { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 14px; margin-bottom:10px; }
summary { cursor:pointer; } summary .arrow { color:var(--muted); }
table { width:100%; border-collapse:collapse; margin-top:10px; font-size:.9rem; }
th, td { text-align:left; padding:6px 8px; border-top:1px solid var(--line); vertical-align:top; word-break:break-word; }
th { color:var(--muted); font-weight:600; }
td.new { color:var(--new); } td.old { color:var(--muted); }
ul { margin:8px 0 0 18px; padding:0; } li { margin:3px 0; }
"""


def _change_block(items, esc):
    out = []
    for r in sorted(items, key=lambda x: x["raw"].lower()):
        yr = f" ({r['year']})" if r.get("year") else ""
        out.append(f"<details><summary><b>{esc(r['raw'])}</b> <span class='arrow'>&rarr;</span> "
                   f"{esc(r['game'])}{yr} &middot; {len(r['changes'])} field(s)</summary>"
                   "<table><tr><th>Field</th><th>Current</th><th>New</th></tr>")
        for field, before, after in r["changes"]:
            out.append(f"<tr><td>{esc(field)}</td><td class='old'>{esc(before) or '&mdash;'}</td>"
                       f"<td class='new'>{esc(after)}</td></tr>")
        out.append("</table></details>")
    return out


def write_report():
    esc = htmllib.escape
    with _lock:
        snapshot = list(rows)
    sync = [r for r in snapshot if r["kind"] == "change" and r.get("action", "sync") == "sync"]
    refresh = [r for r in snapshot if r["kind"] == "change" and r.get("action") == "refresh"]
    amb = [r for r in snapshot if r["kind"] == "ambiguous"]
    nom = [r for r in snapshot if r["kind"] == "nomatch"]
    dup = [r for r in snapshot if r["kind"] == "duplicate"]

    p = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>"
         "<meta name='viewport' content='width=device-width, initial-scale=1'>"
         f"<title>Dry run report</title><style>{CSS}</style></head><body><div class='wrap'>",
         "<h1>Dry run report</h1>",
         f"<div class='sub'>{datetime.now():%Y-%m-%d %H:%M} - nothing was written to Notion. "
         f"{len(sync)} row(s) would be synced, {len(refresh)} would get new Steam review counts, "
         f"{len(amb)} need a choice, {len(nom)} have no match, {len(dup)} possible duplicate group(s). "
         "Fields that already have a value are left alone, so they do not appear here.</div>"]

    p.append(f"<h2>Would sync ({len(sync)})</h2>")
    p += _change_block(sync, esc)

    if refresh or cfg.REFRESH_STEAM or cfg.REFRESH_ONLY:
        p.append(f"<h2>Steam reviews that would be refreshed ({len(refresh)})</h2>")
        p += _change_block(refresh, esc)

    p.append(f"<h2>Needs your choice ({len(amb)})</h2>")
    if not amb:
        p.append("<div class='sub'>None.</div>")
    for r in sorted(amb, key=lambda x: x["raw"].lower()):
        p.append(f"<details><summary><b>{esc(r['raw'])}</b> &middot; "
                 f"{len(r['candidates'])} candidates</summary><ul>")
        for g in r["candidates"]:
            devs = ", ".join(c["company"]["name"] for c in g.get("involved_companies") or []
                             if c.get("developer") and c.get("company"))[:80]
            yr = year_of(g)
            p.append(f"<li>{esc(g['name'])}{f' ({yr})' if yr else ''}"
                     f"{f' - {esc(devs)}' if devs else ''}</li>")
        p.append("</ul></details>")

    p.append(f"<h2>No match ({len(nom)})</h2>")
    if not nom:
        p.append("<div class='sub'>None.</div>")
    else:
        p.append("<ul>" + "".join(f"<li>{esc(r['raw'])}</li>" for r in nom) + "</ul>")

    p.append(f"<h2>Possible duplicate rows ({len(dup)})</h2>")
    if not dup:
        p.append("<div class='sub'>None.</div>")
    else:
        p += _duplicate_block([r["group"] for r in dup], esc)

    p.append("</div></body></html>")
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = cfg.DATA_DIR / "dry_run_report.html"
    path.write_text("".join(p), encoding="utf-8")
    return path


def _duplicate_block(groups, esc):
    out = []
    for g in groups:
        out.append(f"<details open><summary><b>{esc(g['reason'])}</b> &middot; "
                   f"{len(g['rows'])} rows</summary><ul>")
        for r in g["rows"]:
            title = esc(r["title"] or "(untitled)")
            link = r.get("url") or ""
            out.append(f"<li><a href='{esc(link)}' target='_blank' rel='noopener'>{title}</a></li>"
                       if link.startswith("https://") else f"<li>{title}</li>")
        out.append("</ul></details>")
    return out


def write_duplicates_report(groups):
    """Standalone page for --find-duplicates, with a link to every row."""
    esc = htmllib.escape
    p = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>"
         "<meta name='viewport' content='width=device-width, initial-scale=1'>"
         f"<title>Duplicate rows</title><style>{CSS}</style></head><body><div class='wrap'>",
         "<h1>Possible duplicate rows</h1>",
         f"<div class='sub'>{datetime.now():%Y-%m-%d %H:%M} - {len(groups)} group(s). "
         "\"Same IGDB game\" is certain; \"same name\" is a good guess. Delete or merge the extra rows "
         "in Notion.</div>"]
    p += _duplicate_block(groups, esc) if groups else ["<div class='sub'>No duplicates found.</div>"]
    p.append("</div></body></html>")
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = cfg.DATA_DIR / "duplicates_report.html"
    path.write_text("".join(p), encoding="utf-8")
    return path
