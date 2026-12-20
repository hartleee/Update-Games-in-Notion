"""What the Notion database is expected to look like, and how to compare it with what it is."""

from collections import namedtuple

from . import config as cfg
from .textutil import compare_key, similarity

Spec = namedtuple("Spec", "name types required why")

TYPE_LABELS = {
    "title": "Title", "rich_text": "Text", "multi_select": "Multi-select", "select": "Select",
    "number": "Number", "date": "Date", "checkbox": "Checkbox", "files": "Files & media",
    "url": "URL", "formula": "Formula", "relation": "Relation", "rollup": "Rollup",
    "status": "Status", "people": "Person", "email": "Email", "phone_number": "Phone",
}

OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "--"


def label(types):
    return " or ".join(TYPE_LABELS.get(t, t) for t in types)


def expected():
    """Every property the script reads or writes, in the order they are checked."""
    req, opt = True, False
    return [
        Spec(cfg.PROP_TITLE, ("title",), req, "the game name; replaced by the official IGDB name"),
        Spec(cfg.PROP_SYNC, ("checkbox",), req, "tick it to sync a row without ;;"),
        Spec(cfg.PROP_LAST_SYNCED, ("date",), req, "when a row was last synced or refreshed"),
        Spec(cfg.PROP_COVER, ("files",), req, "cover image"),
        Spec(cfg.PROP_PLATFORMS, ("multi_select",), req, "platforms"),
        Spec(cfg.PROP_RELEASE, ("date",), req, "first release date"),
        Spec(cfg.PROP_DEVELOPER, ("rich_text",), req, "developer(s)"),
        Spec(cfg.PROP_GENRES, ("multi_select",), req, "genres"),
        Spec(cfg.PROP_FRANCHISES, ("multi_select",), req, "franchises (new ones are added to yours)"),
        Spec(cfg.PROP_TTC_MAIN, ("number",), req, "hours, main story (a Number so it sorts)"),
        Spec(cfg.PROP_TTC_EXTRA, ("number",), req, "hours, main + sides"),
        Spec(cfg.PROP_TTC_COMPLETE, ("number",), req, "hours, completionist"),
        Spec(cfg.PROP_STEAM_POS, ("number",), req, "Steam positive reviews"),
        Spec(cfg.PROP_STEAM_NEG, ("number",), req, "Steam negative reviews"),
        Spec(cfg.PROP_STEAM_TOTAL, ("number",), req, "Steam total reviews"),
        Spec(cfg.PROP_IGDB_URL, ("url",), opt, "the game's IGDB page; makes later lookups exact"),
        Spec(cfg.PROP_STATUS, ("rich_text", "select"), opt, "shows 'Synced', 'No match', 'Needs choice', duplicates"),
        Spec(cfg.PROP_IGDB_ID, ("number",), opt, "IGDB id; makes review refreshes exact"),
        Spec(cfg.PROP_STEAM_APPID, ("number",), opt, "Steam app id; makes review refreshes exact"),
        Spec(cfg.PROP_HLTB_ID, ("number",), opt, "HowLongToBeat id; type one in to fix a bad match"),
        Spec(cfg.PROP_PERSPECTIVE, ("multi_select",), opt, "player perspectives"),
        Spec(cfg.PROP_MODES, ("multi_select",), opt, "game modes"),
        Spec(cfg.PROP_THEMES, ("multi_select",), opt, "themes"),
    ]


def _suggest(missing, unused):
    """The not-yet-claimed database property whose name looks most like the missing one."""
    best, best_score = None, 0.0
    for name in unused:
        s = similarity(compare_key(missing), compare_key(name))
        if s > best_score:
            best, best_score = name, s
    return best if best_score >= 0.75 else None


def compare(schema):
    """schema = {property name: type}. -> [(level, text)] for every expected property."""
    specs = expected()
    claimed = {s.name for s in specs if s.name in schema}
    unused = [n for n in schema if n not in claimed]
    out = []
    for s in specs:
        want = label(s.types)
        have = schema.get(s.name)
        if have in s.types:
            out.append((OK, f"'{s.name}' ({want})"))
        elif have is not None:
            fix = ("click the property's header in Notion, choose Edit property, then Type > "
                   f"{label(s.types)}")
            if s.types == ("number",):
                fix += "; old text values may not convert, so clear them and let the sync refill them"
            out.append((FAIL if s.required else WARN,
                        f"'{s.name}' is {label((have,))} but must be {want}: {fix}"))
        elif s.required:
            hint = _suggest(s.name, unused)
            extra = (f" Found '{hint}' - names must match exactly: rename it, or change the name in "
                     "gamesync/config.py." if hint else "")
            out.append((FAIL, f"'{s.name}' is missing: add a {want} property ({s.why}).{extra}"))
        else:
            hint = _suggest(s.name, unused)
            extra = f" (there is a '{hint}': rename it to use it)" if hint else ""
            out.append((INFO, f"'{s.name}' ({want}) not present, optional: {s.why}.{extra}"))
    return out
