"""Builders for fake Notion pages and IGDB games."""

from datetime import datetime, UTC


# ---- Notion property builders ------------------------------------------------

def title_prop(text):
    return {"type": "title",
            "title": [{"plain_text": text, "text": {"content": text}}] if text else []}


def rich(text=""):
    return {"type": "rich_text", "rich_text": [{"plain_text": text}] if text else []}


def number(value=None):
    return {"type": "number", "number": value}


def multi(*names):
    return {"type": "multi_select", "multi_select": [{"name": n} for n in names]}


def date(start=None):
    return {"type": "date", "date": {"start": start} if start else None}


def files(n=0):
    return {"type": "files", "files": [{"name": f"f{i}"} for i in range(n)]}


def checkbox(value=False):
    return {"type": "checkbox", "checkbox": value}


def url(value=None):
    return {"type": "url", "url": value}


def select(name=None):
    return {"type": "select", "select": {"name": name} if name else None}


def make_page(title="Hades", page_id="page-1", **overrides):
    """A fully-populated empty games row. Pass property overrides by exact Notion name,
    e.g. make_page(**{"Genres": multi("RPG")}). Use None as a value to remove a property."""
    props = {
        "Name": title_prop(title),
        "Sync": checkbox(False),
        "Last Synced": date(None),
        "Sync Status": rich(""),
        "Cover": files(0),
        "Platforms": multi(),
        "Release date": date(None),
        "Developer": rich(""),
        "Genres": multi(),
        "Franchises": multi(),
        "Time to complete (Main Story)": number(None),
        "Time to complete (Main + Sides)": number(None),
        "Time to complete (Completionist)": number(None),
        "Steam Positive Reviews": number(None),
        "Steam Negative Reviews": number(None),
        "Steam Total Reviews": number(None),
    }
    for k, v in overrides.items():
        if v is None:
            props.pop(k, None)
        else:
            props[k] = v
    return {"id": page_id, "properties": props}


# ---- IGDB game builder -------------------------------------------------------

def make_game(game_id=1, name="Hades", year=2020, **kw):
    game = {
        "id": game_id,
        "name": name,
        "slug": name.lower().replace(" ", "-"),
        "first_release_date": int(datetime(year, 6, 1, tzinfo=UTC).timestamp()) if year else None,
        "total_rating_count": 100,
        "game_type": 0,
        "genres": [{"name": "Roguelike"}],
        "platforms": [{"name": "PC (Microsoft Windows)"}, {"name": "Nintendo Switch"}],
        "franchises": [],
        "player_perspectives": [{"name": "Isometric"}],
        "game_modes": [{"name": "Single player"}],
        "themes": [{"name": "Fantasy"}],
        "involved_companies": [
            {"developer": True, "publisher": False, "company": {"name": "Supergiant Games"}},
            {"developer": False, "publisher": True, "company": {"name": "Supergiant Games"}},
        ],
        "cover": {"image_id": "co1abc"},
        "external_games": [],
        "websites": [],
    }
    game.update(kw)
    if game["first_release_date"] is None:
        game.pop("first_release_date")
    return game
