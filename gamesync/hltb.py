"""
HowLongToBeat lookups (hours to complete).

HowLongToBeat has its own titles, so a search by name returns a handful of candidates of which the
first is not always right (sequels, remasters, DLC, fan mods). Each candidate is scored against the
IGDB game and a game is only filled in when the best score reaches cfg.HLTB_MIN_SCORE.
"""

import re
import threading

from howlongtobeatpy import HowLongToBeat

from . import config as cfg
from . import httputil, storage
from .logutil import log
from .textutil import compare_key, hours, query_variants, similarity, year_of

# [(game name, reason)] for games that got no confident match this run (shown in the summary)
unmatched = []
_unmatched_lock = threading.Lock()

# IGDB game types for which a HowLongToBeat "dlc" entry is the right kind of thing
_DLC_LIKE = (1, 2, 4, 5)


# =============================================================================
# SCORING
# =============================================================================

def entry_names(entry):
    """The names an HLTB entry goes by: its title plus any aliases."""
    names = [getattr(entry, "game_name", None)]
    alias = getattr(entry, "game_alias", None)
    if alias:
        names += [a.strip() for a in re.split(r"[,;/]", alias)]
    return [n for n in names if n]


def developer_names(game):
    return [c["company"]["name"] for c in game.get("involved_companies") or []
            if c.get("developer") and (c.get("company") or {}).get("name")]


def _digits(key):
    return set(re.findall(r"\d+", key))


def score_entry(entry, game):
    """
    Higher is better. 0..1 is how alike the names are; the rest are bonuses/penalties:
      exact name +0.25          same release year +0.20 (a year off +0.05, 2 years -0.10, more -0.25)
      developer matches +0.15   different sequel number -0.25
      DLC / mod entry for a normal game -0.30 / -0.50      entry without any hours -0.20
    """
    gkey = compare_key(game["name"])
    keys = [k for k in (compare_key(n) for n in entry_names(entry)) if k]
    if not keys:
        return 0.0

    sims = [(similarity(gkey, k), k) for k in keys]
    name_sim, best_key = max(sims)
    s = name_sim
    if gkey in keys:
        s += 0.25
    if _digits(gkey) != _digits(best_key):
        s -= 0.25                                    # "Hades" vs "Hades 2", "Doom" vs "Doom 3"

    year, rel = year_of(game), getattr(entry, "release_world", None)
    if year and rel:
        diff = abs(int(rel) - year)
        s += 0.20 if diff == 0 else 0.05 if diff == 1 else -0.10 if diff == 2 else -0.25

    prof = compare_key(getattr(entry, "profile_dev", "") or "")
    if prof and any(d and (d in prof or prof in d) for d in map(compare_key, developer_names(game))):
        s += 0.15

    gtype = (getattr(entry, "game_type", "") or "").lower()
    igdb_type = game.get("game_type")
    if isinstance(igdb_type, dict):
        igdb_type = igdb_type.get("id")
    if gtype == "dlc" and igdb_type not in _DLC_LIKE:
        s -= 0.30
    elif gtype == "mod" and igdb_type != 5:
        s -= 0.50

    if not any(getattr(entry, a, 0) for a in ("main_story", "main_extra", "completionist")):
        s -= 0.20
    return s


def pick_best_match(game, results):
    """(entry, score) of the best-scoring result, or (None, None)."""
    scored = [(score_entry(e, game), e) for e in results or []]
    if not scored:
        return None, None
    score, entry = max(scored, key=lambda x: x[0])
    return entry, score


def search_terms(game):
    """What to type into HowLongToBeat: the name, then looser spellings (max 3)."""
    name = game["name"]
    terms = list(query_variants(name))
    if ":" in name:
        head = name.split(":", 1)[0].strip()
        if len(head) >= 3:
            terms.append(head)
    seen, out = set(), []
    for t in terms:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:3]


def override_for(game):
    """A pinned HowLongToBeat id from cfg.HLTB_OVERRIDES (by IGDB id or by name), or None."""
    ov = cfg.HLTB_OVERRIDES
    if game.get("id") in ov:
        return ov[game["id"]]
    gkey = compare_key(game["name"])
    for k, v in ov.items():
        if isinstance(k, str) and compare_key(k) == gkey:
            return v
    return None


# =============================================================================
# LOOKUP
# =============================================================================

def _note_unmatched(game, reason):
    with _unmatched_lock:
        unmatched.append((game["name"], reason))
    log(f"[HLTB] no confident match for {game['name']} ({reason})")


def _to_data(entry, score):
    return {
        "id": getattr(entry, "game_id", None),
        "name": getattr(entry, "game_name", None),
        "score": round(score, 2) if score is not None else None,
        "main": hours(getattr(entry, "main_story", None)),
        "main_extra": hours(getattr(entry, "main_extra", None)),
        "completionist": hours(getattr(entry, "completionist", None)),
    }


def _by_id(hltb_id):
    fn = getattr(HowLongToBeat(), "search_from_id", None)
    if fn is None:
        log("[HLTB] the installed howlongtobeatpy cannot look up an id; upgrade it "
            "(pip install -U howlongtobeatpy) to use HLTB overrides")
        return None
    return fn(int(hltb_id))


def get_data(game, hltb_id=None):
    """
    Hours for an IGDB game: {"id", "name", "score", "main", "main_extra", "completionist"} or None.
    hltb_id (from the row's 'HLTB ID' column) or cfg.HLTB_OVERRIDES pins the HowLongToBeat game.
    """
    pinned = hltb_id or override_for(game)
    gid = game.get("id")
    key = f"hltb3::{gid if gid is not None else compare_key(game['name'])}::{pinned or ''}"
    cached = storage.cache_get(key)
    if cached:
        log(f"[HLTB CACHE] {game['name']}")
        return cached

    log(f"[HLTB] {game['name']}" + (f" (pinned to id {pinned})" if pinned else ""))
    try:
        if pinned:
            httputil.hltb_limiter.wait()
            entry = _by_id(pinned)
            if entry is None:
                _note_unmatched(game, f"HLTB id {pinned} not found")
                return None
            data = _to_data(entry, None)
        else:
            best, best_score = None, None
            for term in search_terms(game):
                httputil.hltb_limiter.wait()
                entry, score = pick_best_match(game, HowLongToBeat().search(term))
                if entry is not None and (best_score is None or score > best_score):
                    best, best_score = entry, score
                if best_score is not None and best_score >= cfg.HLTB_MIN_SCORE:
                    break
            if best is None:
                _note_unmatched(game, "no results")
                return None
            if best_score < cfg.HLTB_MIN_SCORE:
                _note_unmatched(game, f"best was '{getattr(best, 'game_name', '?')}' "
                                      f"at {best_score:.2f}, needs {cfg.HLTB_MIN_SCORE}")
                return None
            data = _to_data(best, best_score)
            log(f"[HLTB] {game['name']} -> '{data['name']}' (score {data['score']}, id {data['id']})")

        storage.cache_set(key, data)
        return data
    except Exception as e:
        log(f"HLTB error for {game['name']}: {e}")
        return None
