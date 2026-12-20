"""The multiple-match picker: a local web page where you choose the right game for each entry."""

import json
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config as cfg
from . import igdb
from .logutil import log
from .textutil import year_of

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pick the right games</title>
<style>
  :root { color-scheme: light dark; --bg:#f6f6f7; --card:#fff; --fg:#1b1b1f; --muted:#666; --line:#ddd; --accent:#2563eb;
    --g-bg:#dbeafe; --g-fg:#1e40af; --p-bg:#ede9fe; --p-fg:#5b21b6; --m-bg:#dcfce7; --m-fg:#166534; --t-bg:#fef3c7; --t-fg:#92400e; --pill:#e8e8ec; }
  @media (prefers-color-scheme: dark) { :root { --bg:#161618; --card:#212125; --fg:#eee; --muted:#9a9aa3; --line:#38383f; --accent:#6ea0ff;
    --g-bg:#1e3a8a; --g-fg:#bfdbfe; --p-bg:#4c1d95; --p-fg:#ddd6fe; --m-bg:#14532d; --m-fg:#bbf7d0; --t-bg:#78350f; --t-fg:#fde68a; --pill:#34343b; } }
  body { font-family: system-ui, sans-serif; background:var(--bg); color:var(--fg); margin:0; padding:24px 16px 96px; }
  .wrap { max-width: 860px; margin: 0 auto; }
  h1 { font-size: 1.3rem; margin: 0 0 4px; }
  .sub { color: var(--muted); margin-bottom: 8px; }
  .legend { margin-bottom: 20px; display:flex; flex-wrap:wrap; gap:6px; align-items:center; color:var(--muted); font-size:.85rem; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px 16px; margin-bottom:16px; }
  .card h2 { font-size:1rem; margin:0 0 10px; }
  .card.done { opacity:.6; }
  label.opt { display:flex; gap:12px; align-items:flex-start; padding:8px; border-radius:8px; cursor:pointer; border:1px solid transparent; }
  label.opt:hover { border-color:var(--line); }
  label.opt input { flex:none; margin-top:4px; }
  label.opt img { width:56px; height:75px; object-fit:cover; border-radius:4px; background:var(--line); flex:none; }
  label.skip { align-items:center; }
  .info { min-width:0; flex:1; }
  .name { font-weight:600; }
  .pill { font-size:.72rem; font-weight:600; background:var(--pill); color:var(--muted); border-radius:999px; padding:1px 8px; margin-left:6px; vertical-align:1px; }
  .meta { color:var(--muted); font-size:.85rem; margin-top:2px; }
  .tags { display:flex; flex-wrap:wrap; gap:4px; margin-top:6px; }
  .tag { font-size:.74rem; border-radius:6px; padding:1px 7px; white-space:nowrap; }
  .tag.g { background:var(--g-bg); color:var(--g-fg); } .tag.p { background:var(--p-bg); color:var(--p-fg); }
  .tag.m { background:var(--m-bg); color:var(--m-fg); } .tag.t { background:var(--t-bg); color:var(--t-fg); }
  @media (max-width: 760px) { .tags.extra { display:none; } }
  .bar { position:fixed; left:0; right:0; bottom:0; background:var(--card); border-top:1px solid var(--line); padding:12px 16px; }
  .bar .in { max-width:860px; margin:0 auto; display:flex; justify-content:space-between; align-items:center; gap:12px; }
  button { background:var(--accent); color:#fff; border:0; border-radius:8px; padding:10px 18px; font-size:1rem; cursor:pointer; }
  button:disabled { opacity:.5; }
</style></head>
<body><div class="wrap">
  <h1>Pick the right game for each entry</h1>
  <div class="sub">Best guess first (name match, then how widely rated). Leave an entry on "Skip" to leave that row untouched. Nothing is written until you press Apply.</div>
  <div class="legend">Tags:
    <span class="tag g">Genre</span><span class="tag p">Perspective</span><span class="tag m">Game mode</span><span class="tag t">Theme</span>
    <span>(game modes and themes are hidden on narrow windows)</span></div>
  <div id="root"></div>
</div>
<div class="bar"><div class="in"><span id="count"></span><button id="apply">Apply choices</button></div></div>
<script>
const DATA = __DATA__;
const root = document.getElementById('root');
const countEl = document.getElementById('count');

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function tagRow(c, defs, extra) {
  const row = el('div', 'tags' + (extra ? ' extra' : ''));
  defs.forEach(([key, cls, label]) => (c[key] || []).forEach(v => {
    const s = el('span', 'tag ' + cls, v); s.title = label; row.appendChild(s);
  }));
  return row.children.length ? row : null;
}

DATA.forEach(item => {
  const card = el('section', 'card');
  card.appendChild(el('h2', '', item.label));
  item.candidates.forEach(c => {
    const label = el('label', 'opt');
    const input = document.createElement('input');
    input.type = 'radio'; input.name = 'g' + item.index; input.value = c.id;
    const img = document.createElement('img');
    if (c.cover) img.src = c.cover;
    const info = el('div', 'info');

    const title = el('div', 'name', c.name + (c.year ? ' (' + c.year + ')' : ''));
    if (c.type) title.appendChild(el('span', 'pill', c.type));
    if (c.ratings) title.appendChild(el('span', 'pill', c.ratings.toLocaleString() + ' ratings'));
    info.appendChild(title);

    const people = [];
    if (c.developer) people.push('Dev: ' + c.developer);
    if (c.publisher && c.publisher !== c.developer) people.push('Pub: ' + c.publisher);
    if (c.platforms) people.push(c.platforms);
    if (people.length) info.appendChild(el('div', 'meta', people.join(' · ')));

    const main = tagRow(c, [['genres', 'g', 'Genre'], ['perspectives', 'p', 'Player perspective']], false);
    const more = tagRow(c, [['modes', 'm', 'Game mode'], ['themes', 't', 'Theme']], true);
    if (main) info.appendChild(main);
    if (more) info.appendChild(more);

    label.append(input, img, info);
    card.appendChild(label);
  });
  const skip = el('label', 'opt skip');
  const sin = document.createElement('input');
  sin.type = 'radio'; sin.name = 'g' + item.index; sin.value = ''; sin.checked = true;
  skip.append(sin, el('div', 'name', 'Skip (leave this row unchanged)'));
  card.appendChild(skip);
  card.addEventListener('change', () => { card.classList.toggle('done', sin.checked); update(); });
  card.classList.add('done');
  root.appendChild(card);
});

function collect() {
  const out = {};
  DATA.forEach(item => {
    const sel = document.querySelector('input[name="g' + item.index + '"]:checked');
    out[item.index] = sel && sel.value ? Number(sel.value) : null;
  });
  return out;
}
function update() {
  const c = collect();
  const n = Object.values(c).filter(v => v !== null).length;
  countEl.textContent = n + ' of ' + DATA.length + ' chosen';
}
update();

document.getElementById('apply').addEventListener('click', async () => {
  const c = collect();
  const skipped = Object.values(c).filter(v => v === null).length;
  if (skipped && !confirm(skipped + ' entr' + (skipped === 1 ? 'y is' : 'ies are') + ' set to Skip. Apply anyway?')) return;
  const btn = document.getElementById('apply');
  btn.disabled = true;
  try {
    await fetch('/submit/__TOKEN__', { method: 'POST', body: JSON.stringify(c) });
    document.body.innerHTML = '<div class="wrap"><h1>Done</h1><div class="sub">Choices received. You can close this tab - the script is applying them now.</div></div>';
  } catch (e) {
    btn.disabled = false;
    alert('Could not reach the script: ' + e);
  }
});
</script></body></html>
"""

MAX_TAGS = 6


def _names(items, limit=MAX_TAGS):
    out = []
    for x in items or []:
        n = x.get("name")
        if n and n not in out:
            out.append(n)
    return out[:limit]


def _companies(game, role):
    out = []
    for c in game.get("involved_companies") or []:
        name = (c.get("company") or {}).get("name")
        if c.get(role) and name and name not in out:
            out.append(name)
    return out


def build_data(pending):
    """The JSON the page renders: one entry per ambiguous row, candidates best-first."""
    data = []
    for i, item in enumerate(pending):
        cands = []
        for g in item["candidates"]:
            img = (g.get("cover") or {}).get("image_id")
            label = igdb.type_label(g)
            cands.append({
                "id": g["id"],
                "name": g["name"],
                "year": year_of(g),
                "type": label if label not in ("", "Main game") else "",
                "ratings": igdb.popularity(g),
                "developer": ", ".join(_companies(g, "developer")[:2]),
                "publisher": ", ".join(_companies(g, "publisher")[:2]),
                "platforms": ", ".join(_names(g.get("platforms"), 6)),
                "genres": _names(g.get("genres")),
                "perspectives": _names(g.get("player_perspectives")),
                "modes": _names(g.get("game_modes")),
                "themes": _names(g.get("themes")),
                "cover": igdb.cover_url(img, "t_cover_small") if img else "",
            })
        data.append({"index": i, "label": item["raw"], "candidates": cands})
    return data


def render_page(data, token):
    return (PAGE.replace("__DATA__", json.dumps(data).replace("<", "\\u003c"))
                .replace("__TOKEN__", token))


def run_picker(pending):
    """Open the picker and block until the user applies. Returns {pending_index: igdb_id or None}."""
    token = secrets.token_urlsafe(16)
    page_html = render_page(build_data(pending), token)

    result = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = page_html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != f"/submit/{token}":
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", 0))
            try:
                result.update(json.loads(self.rfile.read(length) or "{}"))
            except json.JSONDecodeError:
                pass
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            done.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    log(f"\n[PICKER] {len(pending)} game(s) need a choice. Opening {url}")
    log("[PICKER] If the browser did not open, paste that address into one. "
        "Waiting for your choices (Ctrl+C skips them all)...")
    webbrowser.open(url)

    minutes = cfg.PICKER_TIMEOUT_MINUTES
    deadline = time.monotonic() + minutes * 60 if minutes else None
    try:
        while not done.wait(0.2):
            if deadline and time.monotonic() > deadline:
                log(f"[PICKER] no answer after {minutes} minute(s) - skipping all; "
                    "those rows stay marked 'Needs choice'")
                break
    except KeyboardInterrupt:
        log("[PICKER] cancelled - skipping all")
    finally:
        server.shutdown()
        server.server_close()

    return {int(k): v for k, v in result.items()}
