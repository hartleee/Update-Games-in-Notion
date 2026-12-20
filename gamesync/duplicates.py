"""
Finding rows that describe the same game.

Two rows are the same game when they share an IGDB id or IGDB link (certain), or when their names
match and nothing says otherwise (probable). Rows with different IGDB ids, different IGDB links or
different release years are never called duplicates, so "Doom (1993)" and "Doom (2016)" are fine.
"""

from . import config as cfg
from . import notion, titles
from .logutil import log
from .textutil import compare_key, year_of


# =============================================================================
# ROW SUMMARIES
# =============================================================================

def _number(props, name):
    p = props.get(name)
    if p and p.get("type") == "number" and p.get("number"):
        return int(p["number"])
    return None


def row_info(page, game=None):
    """
    What identifies a row. With `game`, the row is described by the game it was just synced to
    (its own columns may not be updated yet, e.g. in a dry run).
    """
    title = notion.get_title_text(page)
    if game is not None:
        return {"page": page, "title": game["name"], "game_id": game.get("id"),
                "slug": (game.get("slug") or "").lower() or None,
                "name_key": compare_key(game["name"]), "year": year_of(game)}

    props = page["properties"]
    parsed = titles.parse_title(title) if title else {"type": "game", "query": "", "year": None}
    if parsed["type"] == "url":
        name, typed_year = "", None
    elif parsed["type"] == "dlc":
        name, typed_year = parsed["dlc"], None
    else:
        name, typed_year = parsed["query"], parsed["year"]
    return {"page": page, "title": title,
            "game_id": _number(props, cfg.PROP_IGDB_ID),
            "slug": notion.find_igdb_slug(page) or notion.get_igdb_column_slug(page),
            "name_key": compare_key(name),
            "year": typed_year or notion.get_release_year(page)}


def _identified(r):
    return bool(r["game_id"] or r["slug"])


def _compatible(a, b):
    """Could these two rows be the same game, going by name and year alone?"""
    if not a["name_key"] or a["name_key"] != b["name_key"]:
        return False
    return not (a["year"] and b["year"] and a["year"] != b["year"])


class _UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a, b):
        self.parent[self.find(a)] = self.find(b)


# =============================================================================
# GROUPING
# =============================================================================

def find_duplicates(pages, games=None):
    """
    Groups of rows that look like the same game:
      [{"reason": "same IGDB game" | "same name", "rows": [{"id", "title", "url", "page"}]}]
    `games` maps page id -> the IGDB game that row was just synced to.
    """
    games = games or {}
    rows = [row_info(p, games.get(p["id"])) for p in pages
            if notion.get_title_text(p) or p["id"] in games]
    identified = [r for r in rows if _identified(r)]
    loose = [r for r in rows if not _identified(r)]

    # 1. rows that share an IGDB id or link
    uf = _UnionFind(len(identified))
    first_by_id, first_by_slug = {}, {}
    for i, r in enumerate(identified):
        if r["game_id"]:
            uf.union(i, first_by_id.setdefault(r["game_id"], i))
        if r["slug"]:
            uf.union(i, first_by_slug.setdefault(r["slug"], i))
    by_root = {}
    for i, r in enumerate(identified):
        by_root.setdefault(uf.find(i), []).append(r)
    clusters = [{"rows": members, "certain": len(members) >= 2} for members in by_root.values()]

    # 2. rows with no id/link join the one game they match by name, if it is unambiguous
    leftovers = []
    for r in loose:
        fits = [c for c in clusters if any(_compatible(r, m) for m in c["rows"])]
        if len(fits) == 1:
            fits[0]["rows"].append(r)
        else:
            leftovers.append(r)

    # 3. the remaining unidentified rows are grouped with each other by name
    uf = _UnionFind(len(leftovers))
    for i in range(len(leftovers)):
        for j in range(i + 1, len(leftovers)):
            if _compatible(leftovers[i], leftovers[j]):
                uf.union(i, j)
    by_root = {}
    for i, r in enumerate(leftovers):
        by_root.setdefault(uf.find(i), []).append(r)
    clusters += [{"rows": members, "certain": False} for members in by_root.values()]

    groups = []
    for c in clusters:
        if len(c["rows"]) < 2:
            continue
        members = sorted(c["rows"], key=lambda r: (r["title"] or "").lower())
        groups.append({
            "reason": "same IGDB game" if c["certain"] else "same name",
            "rows": [{"id": r["page"]["id"], "title": r["title"], "url": r["page"].get("url"),
                      "page": r["page"]} for r in members],
        })
    return sorted(groups, key=lambda g: (g["rows"][0]["title"] or "").lower())


def involving(groups, page_ids):
    """Only the groups that contain at least one of these rows."""
    return [g for g in groups if any(r["id"] in page_ids for r in g["rows"])]


# =============================================================================
# TELLING THE USER
# =============================================================================

def describe(group):
    names = " | ".join(r["title"] or "(untitled)" for r in group["rows"])
    return f"{group['reason']}: {names}"


def log_groups(groups):
    for g in groups:
        log(f"[DUPLICATE] {describe(g)}")


def status_text(group, row_id):
    others = [r["title"] or "(untitled)" for r in group["rows"] if r["id"] != row_id]
    return "Possible duplicate of " + " / ".join(f"'{o}'" for o in others[:2])


def mark(groups, page_ids):
    """Put 'Possible duplicate of ...' in the Sync Status of rows that were just synced."""
    for g in groups:
        for r in g["rows"]:
            if r["id"] in page_ids:
                notion.mark_status(r["page"], status_text(g, r["id"]))
