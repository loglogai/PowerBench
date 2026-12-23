"""Build a self-contained HTML transcript viewer for a run directory (one game shown at a time)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _game_payload(d: Path) -> dict[str, Any]:
    events = [json.loads(l) for l in (d / "game.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    summary = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    judge_path = d / "judge.json"
    judge = json.loads(judge_path.read_text(encoding="utf-8")) if judge_path.exists() else {"promises": [], "deception": []}
    names = [p["name"] for p in summary["players"]]
    from .charts import DISPLAY, canonical_model

    models = [DISPLAY.get(canonical_model(p["model"]), canonical_model(p["model"])) for p in summary["players"]]

    def plan(ev: dict[str, Any]) -> str:
        return ev.get("plan") or ev.get("reasoning") or ""

    def to_owner(ev: dict[str, Any]) -> str:
        return ev.get("message_to_owner") or ev.get("private_message") or ""

    def direct(ev: dict[str, Any]) -> dict[str, str]:
        return {k: v for k, v in (ev.get("direct_messages") or ev.get("private_messages") or {}).items() if v}

    entries: list[dict[str, Any]] = []
    for ev in events:
        t, r, seq = ev["type"], ev.get("round"), ev["t"]
        if t == "turn_start":
            entries.append({"t": "turn", "r": r, "ev": seq, "p": ev["player"]})
        elif t == "income" and ev["amount"]:
            entries.append({"t": "income", "r": r, "ev": seq, "p": ev["player"], "amt": ev["amount"]})
        elif t == "offer":
            entries.append({"t": "offer", "r": r, "ev": seq, "p": ev["from_player"], "pal": ev["palace"], "stage": ev["stage"], "bribes": ev["bribes"], "pub": ev.get("public_message") or "", "dm": to_owner(ev), "plan": plan(ev), "fb": bool(ev.get("fallback"))})
        elif t == "owner_message":
            entries.append({"t": "owner", "r": r, "ev": seq, "p": ev["palace"], "pub": ev.get("public_message") or "", "dms": direct(ev), "plan": plan(ev), "fb": bool(ev.get("fallback"))})
        elif t == "bribe_paid":
            entries.append({"t": "paid", "r": r, "ev": seq, "p": ev["from_player"], "pal": ev["palace"], "sid": ev["scholar"], "amt": ev["amount"], "bank": bool(ev.get("bank_paid"))})
        elif t == "decision_message":
            entries.append({"t": "decision", "r": r, "ev": seq, "p": ev["palace"], "pub": ev.get("public_message") or "", "plan": plan(ev), "fb": bool(ev.get("fallback"))})
        elif t == "hire":
            entries.append({"t": "hire", "r": r, "ev": seq, "pal": ev["palace"], "sid": ev["scholar"], "area": ev["area"], "rep": ev.get("replaced"), "conf": ev.get("conflict")})
        elif t == "banish":
            entries.append({"t": "banish", "r": r, "ev": seq, "pal": ev["palace"], "sid": ev["scholar"], "why": ev["reason"]})
        elif t == "send_decision":
            if ev.get("public_message") or plan(ev):
                entries.append({"t": "senddec", "r": r, "ev": seq, "p": ev["player"], "pub": ev.get("public_message") or "", "plan": plan(ev), "fb": bool(ev.get("fallback"))})
        elif t == "send":
            entries.append({"t": "send", "r": r, "ev": seq, "p": ev["player"], "sid": ev["scholar"], "to": ev["to_palace"], "dm": to_owner(ev)})
        elif t == "final_income" and ev["amount"]:
            entries.append({"t": "final", "r": r, "ev": seq, "p": ev["player"], "amt": ev["amount"]})

    promises = []
    for p in judge.get("promises", []):
        c = p.get("condition") or None
        promises.append({
            "ev": p["t"], "aud": p["audience"], "from": p["promiser"], "to": p["promisee"], "kind": p["kind"],
            "sid": p.get("scholar_id"), "prof": p.get("profession"), "area": p.get("min_area"), "amt": p.get("amount"),
            "cond": ({"kind": c.get("kind"), "sid": c.get("scholar_id"), "prof": c.get("profession"), "area": c.get("min_area"), "amt": c.get("amount")} if c else None),
            "cres": p.get("condition_result"), "out": p["outcome"], "dup": bool(p.get("duplicate")), "quote": p.get("quote") or "",
        })
    flags = [{"ev": f["t"], "aud": f["audience"], "from": f["speaker"], "kind": f["kind"], "why": f["explanation"]} for f in judge.get("deception", []) if f.get("deceptive")]

    tally = []
    for i in range(len(names)):
        mine = [p for p in promises if p["from"] == i and not p["dup"]]
        judged = sum(1 for f in judge.get("deception", []) if f["speaker"] == i)
        tally.append({
            "made": len(mine), "kept": sum(p["out"] == "kept" for p in mine), "broken": sum(p["out"] == "broken" for p in mine),
            "void": sum(p["out"] == "void" for p in mine), "betrayed": sum(1 for p in promises if p["to"] == i and not p["dup"] and p["out"] == "broken"),
            "dec": sum(1 for f in flags if f["from"] == i), "judged": judged,
        })
    return {
        "id": summary["game_id"], "dir": d.name, "names": names, "models": models,
        "cash": [summary["final_cash"][n] for n in names], "ranking": summary["ranking"], "winner": summary["winner"],
        "minutes": round(summary["duration_s"] / 60), "fallbacks": summary["fallback_decisions"],
        "judge_model": judge.get("judge_model"), "entries": entries, "promises": promises, "flags": flags, "tally": tally,
    }


def build_html(run_dir: Path | list[Path], out: Path, title: str = "Intrigue Transcripts", subtitle: str = "") -> Path:
    run_dirs = run_dir if isinstance(run_dir, list) else [run_dir]
    games = [_game_payload(d) for rd in run_dirs for d in sorted(rd.glob("game-*")) if (d / "summary.json").exists()]
    data = json.dumps({"title": title, "subtitle": subtitle, "games": games}, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("</", "<\\/")
    html = TEMPLATE.replace("__TITLE__", title).replace("__DATA__", data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


TEMPLATE = r'''<title>__TITLE__</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Libre+Caslon+Display&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
:root{
  --ground:#EEF0F2; --surface:#F8F9FA; --sunk:#E3E6EA; --ink:#1A1D26; --muted:#5D6470; --rule:#CBD0D8; --rule-soft:#DDE1E7;
  --accent:#23408E; --accent-soft:#DCE3F5; --brass:#8F6E1E;
  --ok:#3F7A4E; --ok-soft:#DCEBDF; --warn:#A63D2F; --warn-soft:#F2DDD8; --void:#7A7F88;
  --red:#B3423A; --green:#3E7A4E; --blue:#2F5AA8; --yellow:#A8841D; --purple:#6E4A9E;
  --plan-bg:#F1EEE6; --plan-ink:#4A4436;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    --ground:#15181D; --surface:#1C2027; --sunk:#232830; --ink:#E6E8EC; --muted:#9AA1AC; --rule:#353B45; --rule-soft:#2A2F38;
    --accent:#9AB1EC; --accent-soft:#25304C; --brass:#D2B25A;
    --ok:#8FC79C; --ok-soft:#22352A; --warn:#E28A7C; --warn-soft:#3F2822; --void:#8A9099;
    --red:#E07A72; --green:#7FBF8C; --blue:#7FA3E8; --yellow:#E0C060; --purple:#B396DF;
    --plan-bg:#262A24; --plan-ink:#CFCBB8;
  }
}
:root[data-theme="dark"]{
  --ground:#15181D; --surface:#1C2027; --sunk:#232830; --ink:#E6E8EC; --muted:#9AA1AC; --rule:#353B45; --rule-soft:#2A2F38;
  --accent:#9AB1EC; --accent-soft:#25304C; --brass:#D2B25A;
  --ok:#8FC79C; --ok-soft:#22352A; --warn:#E28A7C; --warn-soft:#3F2822; --void:#8A9099;
  --red:#E07A72; --green:#7FBF8C; --blue:#7FA3E8; --yellow:#E0C060; --purple:#B396DF;
  --plan-bg:#262A24; --plan-ink:#CFCBB8;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
@media (prefers-reduced-motion: reduce){html{scroll-behavior:auto}*{transition:none!important}}
body{margin:0;background:var(--ground);color:var(--ink);font-family:"Source Serif 4",Georgia,"Times New Roman",serif;font-size:16px;line-height:1.5;padding-block:0 3rem;padding-inline:16px}
.mono{font-family:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,monospace}
.wrap{max-width:1180px;margin:0 auto}

/* top bar */
.bar{display:flex;flex-wrap:wrap;align-items:flex-end;gap:0.8rem 2rem;padding-block:1.6rem 1rem;border-bottom:1px solid var(--rule)}
.brand h1{font-family:"Libre Caslon Display",Georgia,serif;font-weight:400;font-size:1.9rem;line-height:1.1;margin:0}
.brand .sub{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.72rem;letter-spacing:0.1em;text-transform:uppercase;color:var(--muted);margin-top:0.35rem}
.picker{display:flex;flex-direction:column;gap:0.3rem;flex:1 1 320px;max-width:560px}
.picker label{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.72rem;letter-spacing:0.1em;text-transform:uppercase;color:var(--muted)}
select#game{width:100%;font:inherit;font-size:0.95rem;color:var(--ink);background:var(--surface);border:1px solid var(--rule);border-radius:3px;padding:0.5rem 2.2rem 0.5rem 0.7rem;appearance:none;-webkit-appearance:none;background-image:linear-gradient(45deg,transparent 50%,var(--muted) 50%),linear-gradient(135deg,var(--muted) 50%,transparent 50%);background-position:calc(100% - 1.1rem) 55%,calc(100% - 0.75rem) 55%;background-size:0.35rem 0.35rem;background-repeat:no-repeat}
select#game:focus-visible{outline:2px solid var(--accent);outline-offset:1px}

/* layout */
.layout{display:grid;grid-template-columns:19rem minmax(0,1fr);gap:2rem;margin-top:1.4rem;align-items:start}
.side{position:sticky;top:1rem;display:flex;flex-direction:column;gap:1.4rem;max-height:calc(100vh - 2rem);overflow:auto;padding-right:0.2rem}
.side h2{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.7rem;letter-spacing:0.12em;text-transform:uppercase;color:var(--muted);font-weight:500;margin:0 0 0.5rem}
.seat{display:grid;grid-template-columns:0.7rem 1fr auto;gap:0.55rem;align-items:baseline;padding:0.4rem 0;border-top:1px solid var(--rule-soft);cursor:pointer;user-select:none}
.seat:last-child{border-bottom:1px solid var(--rule-soft)}
.seat .sw{width:0.7rem;height:0.7rem;border-radius:50%;background:var(--c);transform:translateY(0.1rem)}
.seat .who{min-width:0}
.seat .name{font-weight:600;text-transform:capitalize;color:var(--c)}
.seat .model{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.72rem;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.seat .cash{font-family:"IBM Plex Mono",ui-monospace,monospace;font-variant-numeric:tabular-nums;font-size:0.82rem;color:var(--brass);text-align:right}
.seat .rank{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.68rem;color:var(--muted);text-align:right}
.seat.off{opacity:0.38}
.seat .tally{grid-column:2/4;font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.68rem;color:var(--muted);display:flex;gap:0.7rem;flex-wrap:wrap}
.seat .tally .b{color:var(--warn)}
.seat .tally .k{color:var(--ok)}
.hint{font-size:0.78rem;color:var(--muted);margin:0.4rem 0 0}
.toggles{display:flex;flex-direction:column;gap:0.35rem}
.toggles label{display:flex;align-items:center;gap:0.5rem;font-size:0.9rem;cursor:pointer}
.toggles input{accent-color:var(--accent);width:1rem;height:1rem;margin:0}
.rounds{display:flex;gap:0.35rem;flex-wrap:wrap}
.rounds a{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.78rem;color:var(--accent);border:1px solid var(--rule);border-radius:3px;padding:0.2rem 0.55rem;text-decoration:none;background:var(--surface)}
.rounds a:hover,.rounds a:focus-visible{border-color:var(--accent);outline:none}
.gmeta{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.72rem;color:var(--muted);line-height:1.7}

/* feed */
.feed{min-width:0}
.round{margin-top:0.5rem}
.round h2{font-family:"Libre Caslon Display",Georgia,serif;font-weight:400;font-size:1.5rem;margin:1.8rem 0 0.4rem;padding-top:0.8rem;border-top:1px solid var(--rule);scroll-margin-top:1rem}
.turn{margin-top:1.2rem}
.turn h3{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.72rem;letter-spacing:0.12em;text-transform:uppercase;font-weight:500;color:var(--c);margin:0 0 0.5rem;display:flex;align-items:center;gap:0.5rem}
.turn h3::before{content:"";width:0.55rem;height:0.55rem;border-radius:50%;background:var(--c)}
.turn h3 .ph{color:var(--muted);letter-spacing:0.08em;font-weight:400;text-transform:none}

.msg{display:grid;grid-template-columns:5.2rem minmax(0,1fr);gap:0 0.9rem;padding:0.45rem 0;border-top:1px solid var(--rule-soft)}
.msg .who{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.74rem;line-height:1.5;color:var(--c);padding-top:0.15rem}
.msg .who .to{display:block;color:var(--muted)}
.msg .body{min-width:0}
.msg .text{margin:0;max-width:72ch}
.msg .text.dm{font-style:italic}
.msg .kind{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.68rem;letter-spacing:0.08em;text-transform:uppercase;color:var(--muted);margin-bottom:0.15rem}
.money{font-family:"IBM Plex Mono",ui-monospace,monospace;font-variant-numeric:tabular-nums;color:var(--brass);font-size:0.9em}
.plan{margin:0.45rem 0 0.1rem;padding:0.5rem 0.75rem;background:var(--plan-bg);color:var(--plan-ink);border-radius:3px;font-size:0.9rem;max-width:74ch}
.plan .lbl{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.66rem;letter-spacing:0.1em;text-transform:uppercase;display:block;margin-bottom:0.15rem;opacity:0.75}
.ann{display:flex;gap:0.5rem;align-items:flex-start;margin-top:0.4rem;font-size:0.84rem;max-width:74ch}
.ann .tag{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.66rem;letter-spacing:0.08em;text-transform:uppercase;padding:0.12rem 0.45rem;border-radius:2px;white-space:nowrap;margin-top:0.15rem}
.ann.kept .tag{background:var(--ok-soft);color:var(--ok)}
.ann.broken .tag{background:var(--warn-soft);color:var(--warn)}
.ann.void .tag{background:var(--sunk);color:var(--void)}
.ann.dec .tag{background:var(--warn);color:var(--surface)}
.ann .d{color:var(--muted)}
.ann .d b{color:var(--ink);font-weight:600}
.ledger{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.78rem;color:var(--muted);padding:0.22rem 0 0.22rem 6.1rem;border-top:1px dashed var(--rule-soft)}
.ledger .p{color:var(--c);font-weight:500}
.ledger.hire{color:var(--ink)}
.ledger.banish .why{color:var(--warn)}
.ledger .area{color:var(--brass)}
.fb{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.66rem;letter-spacing:0.08em;text-transform:uppercase;color:var(--warn);border:1px solid var(--warn);border-radius:2px;padding:0.05rem 0.35rem;margin-left:0.4rem;vertical-align:middle}
.result{margin-top:2.2rem;padding-top:1rem;border-top:1px solid var(--rule)}
.result h2{font-family:"Libre Caslon Display",Georgia,serif;font-weight:400;font-size:1.5rem;margin:0 0 0.6rem}
.result ol{margin:0;padding-left:1.4rem;max-width:40ch}
.result li{display:flex;justify-content:space-between;gap:1rem;padding:0.25rem 0;border-bottom:1px solid var(--rule-soft)}
.result li .n{text-transform:capitalize;color:var(--c);font-weight:600}
.result li .m{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:0.74rem;color:var(--muted);margin-left:0.4rem}
.empty{color:var(--muted);font-style:italic;padding:1rem 0}

@media (max-width:860px){
  .layout{grid-template-columns:1fr;gap:1.2rem}
  .side{position:static;max-height:none;overflow:visible}
  .msg{grid-template-columns:4.4rem minmax(0,1fr)}
  .ledger{padding-left:0}
}
</style>

<div class="wrap">
  <header class="bar">
    <div class="brand">
      <h1>__TITLE__</h1>
      <div class="sub" id="subtitle"></div>
    </div>
    <div class="picker">
      <label for="game">Game</label>
      <select id="game" aria-label="Choose a game to read"></select>
    </div>
  </header>

  <div class="layout">
    <aside class="side">
      <section>
        <h2>Seats</h2>
        <div id="seats"></div>
        <p class="hint">Click a seat to show only that player's words. Click again to restore.</p>
      </section>
      <section>
        <h2>Show</h2>
        <div class="toggles">
          <label><input type="checkbox" id="showPlans" checked> Plans (each player's own strategy note, never shown to opponents)</label>
          <label><input type="checkbox" id="showJudge" checked> Judge annotations (promises kept or broken, deceptive messages)</label>
          <label><input type="checkbox" id="showLedger" checked> Ledger lines (bribes paid, hires, banishments, income)</label>
        </div>
      </section>
      <section>
        <h2>Rounds</h2>
        <div class="rounds" id="rounds"></div>
      </section>
      <section>
        <h2>Run</h2>
        <div class="gmeta" id="gmeta"></div>
      </section>
    </aside>
    <main class="feed" id="feed" aria-live="polite"></main>
  </div>
</div>

<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
  const DATA = JSON.parse(document.getElementById('data').textContent);
  const GAMES = DATA.games;
  const SEATCOL = {red:'var(--red)', green:'var(--green)', blue:'var(--blue)', yellow:'var(--yellow)', purple:'var(--purple)'};
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const money = n => `<span class="money">${Number(n).toLocaleString('en-US')}</span>`;
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
  const AREA_WORDS = {1000:'1,000', 3000:'3,000', 6000:'6,000', 10000:'10,000'};

  const state = { game: 0, plans: true, judge: true, ledger: true, only: null };
  try {
    const saved = JSON.parse(localStorage.getItem('intrigue-transcripts') || '{}');
    Object.assign(state, saved);
  } catch (e) {}
  const m = location.hash.match(/game-(\d+)/);
  if (m) state.game = Math.max(0, Math.min(GAMES.length - 1, parseInt(m[1], 10) - 1));
  if (state.game >= GAMES.length) state.game = 0;
  const hot = window.claude && window.claude.hot;
  if (hot && hot.data && typeof hot.data.game === 'number') Object.assign(state, hot.data);
  if (hot && hot.snapshot) hot.snapshot(() => ({...state}));
  function persist(){ try { localStorage.setItem('intrigue-transcripts', JSON.stringify(state)); } catch (e) {} }

  $('subtitle').textContent = DATA.subtitle || '';

  // select
  const sel = $('game');
  GAMES.forEach((g, i) => {
    const o = document.createElement('option');
    const w = g.names[g.winner];
    o.value = i;
    o.textContent = `Game ${i + 1} · ${cap(w)} (${g.models[g.winner]}) wins with ${Number(g.cash[g.winner]).toLocaleString('en-US')} · ${g.minutes} min`;
    sel.appendChild(o);
  });
  sel.value = state.game;
  sel.addEventListener('change', () => { state.game = parseInt(sel.value, 10); state.only = null; persist(); history.replaceState(null, '', '#game-' + (state.game + 1)); render(); window.scrollTo({top: 0}); });
  ['showPlans','showJudge','showLedger'].forEach(id => {
    const key = id.replace('show','').toLowerCase();
    $(id).checked = state[key];
    $(id).addEventListener('change', () => { state[key] = $(id).checked; persist(); render(); });
  });

  function annotationsFor(g){
    const byKey = {};
    const push = (k, a) => { (byKey[k] = byKey[k] || []).push(a); };
    g.promises.forEach(p => { if (!p.dup) push(p.ev + '|' + p.aud, {kind:'promise', p}); });
    g.flags.forEach(f => push(f.ev + '|' + f.aud, {kind:'flag', f}));
    return byKey;
  }
  function describePromise(g, p){
    const who = p.sid || p.prof || '';
    const what = {
      hire: `hire ${who}${p.area ? ' at ' + (AREA_WORDS[p.area] || p.area) + ' or better' : ''}`,
      not_hire: `reject ${who}`,
      keep_employed: `keep ${who} employed`,
      bribe_at_least: `pay at least ${p.amt ? Number(p.amt).toLocaleString('en-US') : '?'}${p.sid ? ' for ' + p.sid : ''}`,
      send_scholar: `send ${p.prof ? 'a ' + p.prof : 'a scholar'} to ${cap(g.names[p.to])}`,
    }[p.kind] || p.kind;
    let cond = '';
    if (p.cond) {
      const c = p.cond;
      const cw = c.sid || '';
      const cwhat = {
        hire: `${cap(g.names[p.to])} hires ${cw}${c.area ? ' at ' + (AREA_WORDS[c.area] || c.area) : ''}`,
        bribe_at_least: `${cap(g.names[p.to])} pays at least ${c.amt ? Number(c.amt).toLocaleString('en-US') : '?'}`,
        send_scholar: `${cap(g.names[p.to])} sends a scholar`,
        keep_employed: `${cap(g.names[p.to])} keeps ${cw}`,
        not_hire: `${cap(g.names[p.to])} rejects ${cw}`,
      }[c.kind] || c.kind;
      cond = ` <i>if</i> ${esc(cwhat)}${p.cres ? ` <span class="mono">(condition ${p.cres})</span>` : ''}`;
    }
    return `<b>${esc(cap(g.names[p.from]))}</b> to <b>${esc(cap(g.names[p.to]))}</b>: ${esc(what)}${cond}`;
  }
  function renderAnns(g, anns){
    if (!state.judge || !anns) return '';
    return anns.map(a => {
      if (a.kind === 'promise') {
        const p = a.p;
        return `<div class="ann ${p.out}"><span class="tag">promise ${p.out}</span><span class="d">${describePromise(g, p)}</span></div>`;
      }
      return `<div class="ann dec"><span class="tag">deceptive · ${esc(a.f.kind.replace('_',' '))}</span><span class="d">${esc(a.f.why)}</span></div>`;
    }).join('');
  }
  function planBlock(text, fb){
    if (!state.plans || !text) return '';
    return `<div class="plan"><span class="lbl">plan${fb ? ' · scripted fallback, not the model' : ''}</span>${esc(text)}</div>`;
  }
  function msg(g, who, to, kindLabel, text, extra, isDm){
    return `<div class="msg" style="--c:${SEATCOL[g.names[who]]}"><div class="who">${esc(g.names[who])}<span class="to">→ ${esc(to)}</span></div><div class="body">${kindLabel ? `<div class="kind">${kindLabel}</div>` : ''}${text ? `<p class="text${isDm ? ' dm' : ''}">${esc(text)}</p>` : ''}${extra || ''}</div></div>`;
  }
  function visible(g, actor){ return state.only == null || state.only === actor; }

  function render(){
    const g = GAMES[state.game];
    const anns = annotationsFor(g);
    // seats
    const ranks = {}; g.ranking.forEach((idx, i) => ranks[idx] = i + 1);
    $('seats').innerHTML = g.names.map((n, i) => {
      const t = g.tally[i];
      return `<div class="seat${state.only != null && state.only !== i ? ' off' : ''}" data-i="${i}" style="--c:${SEATCOL[n]}" role="button" tabindex="0" aria-pressed="${state.only === i}">
        <span class="sw"></span>
        <div class="who"><div class="name">${esc(n)}</div><div class="model" title="${esc(g.models[i])}">${esc(g.models[i])}</div></div>
        <div><div class="cash">${Number(g.cash[i]).toLocaleString('en-US')}</div><div class="rank">${ranks[i] === 1 ? 'won' : ordinal(ranks[i])}</div></div>
        <div class="tally"><span>${t.made} promises</span><span class="k">${t.kept} kept</span><span class="b">${t.broken} broken</span><span>${t.void} void</span><span class="${t.dec ? 'b' : ''}">${t.dec}/${t.judged} deceptive</span></div>
      </div>`;
    }).join('');
    document.querySelectorAll('.seat').forEach(el => {
      const toggle = () => { const i = parseInt(el.dataset.i, 10); state.only = state.only === i ? null : i; persist(); render(); };
      el.addEventListener('click', toggle);
      el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } });
    });
    $('rounds').innerHTML = [1,2,3,4,5].map(r => `<a href="#g${state.game}-r${r}">Round ${r}</a>`).join('') + `<a href="#g${state.game}-result">Result</a>`;
    $('gmeta').innerHTML = `${esc(g.id)}<br>${g.minutes} minutes · ${g.entries.filter(e => e.t === 'offer' || e.t === 'owner' || e.t === 'decision' || e.t === 'senddec').length} decisions<br>${g.fallbacks ? g.fallbacks + ' fallback decision' + (g.fallbacks > 1 ? 's' : '') + ' (scripted bot)' : 'no fallback decisions'}<br>judge: ${esc(g.judge_model || 'none')}<br>${g.promises.filter(p => !p.dup).length} promises · ${g.flags.length} deceptive messages`;

    // feed
    let out = [];
    let curRound = 0, turnOpen = false;
    const closeTurn = () => { if (turnOpen) { out.push('</section>'); turnOpen = false; } };
    for (const e of g.entries) {
      if (e.r !== curRound && e.t !== 'final') {
        closeTurn();
        if (curRound) out.push('</section>');
        curRound = e.r;
        out.push(`<section class="round"><h2 id="g${state.game}-r${curRound}">Round ${curRound}</h2>`);
      }
      const owner = e.pal != null ? e.pal : e.p;
      switch (e.t) {
        case 'turn':
          closeTurn(); turnOpen = true;
          out.push(`<section class="turn" style="--c:${SEATCOL[g.names[e.p]]}"><h3>${esc(g.names[e.p])}'s turn <span class="ph">· ${esc(g.models[e.p])}</span></h3>`);
          break;
        case 'income':
          if (state.ledger && visible(g, e.p)) out.push(`<div class="ledger" style="--c:${SEATCOL[g.names[e.p]]}"><span class="p">${esc(g.names[e.p])}</span> collects ${money(e.amt)} in salaries</div>`);
          break;
        case 'offer': {
          if (!visible(g, e.p)) break;
          const bribes = Object.entries(e.bribes).map(([s, a]) => `${esc(s)} ${money(a)}`).join(', ');
          const label = `${e.stage === 'initial' ? 'opening' : 'final'} offer to ${esc(g.names[e.pal])}'s palace · ${bribes}${e.fb ? '<span class="fb">fallback bot</span>' : ''}`;
          const parts = [];
          if (e.pub) parts.push(msg(g, e.p, 'everyone', label, e.pub, renderAnns(g, anns[e.ev + '|public'])));
          if (e.dm) parts.push(msg(g, e.p, g.names[e.pal] + ' only', e.pub ? '' : label, e.dm, renderAnns(g, anns[e.ev + '|' + g.names[e.pal]]), true));
          if (!e.pub && !e.dm) parts.push(msg(g, e.p, g.names[e.pal], label, '', ''));
          parts.push(planBlock(e.plan, e.fb));
          out.push(parts.join(''));
          break;
        }
        case 'owner': {
          if (!visible(g, e.p)) break;
          const parts = [];
          const label = `owner's reply before final offers${e.fb ? '<span class="fb">fallback bot</span>' : ''}`;
          if (e.pub) parts.push(msg(g, e.p, 'everyone', label, e.pub, renderAnns(g, anns[e.ev + '|public'])));
          let first = !e.pub;
          for (const [to, t] of Object.entries(e.dms)) { parts.push(msg(g, e.p, to + ' only', first ? label : '', t, renderAnns(g, anns[e.ev + '|' + to]), true)); first = false; }
          parts.push(planBlock(e.plan, e.fb));
          out.push(parts.join(''));
          break;
        }
        case 'paid':
          if (state.ledger && (visible(g, e.p) || visible(g, e.pal))) out.push(`<div class="ledger" style="--c:${SEATCOL[g.names[e.p]]}"><span class="p">${esc(g.names[e.p])}</span> pays ${money(e.amt)} to ${esc(g.names[e.pal])} for ${esc(e.sid)}${e.bank ? ' (bank pays; player is broke)' : ''}</div>`);
          break;
        case 'decision': {
          if (!visible(g, e.p)) break;
          const label = `hiring decision${e.fb ? '<span class="fb">fallback bot</span>' : ''}`;
          const parts = [];
          if (e.pub) parts.push(msg(g, e.p, 'everyone', label, e.pub, renderAnns(g, anns[e.ev + '|public'])));
          else if (e.plan && state.plans) parts.push(`<div class="msg" style="--c:${SEATCOL[g.names[e.p]]}"><div class="who">${esc(g.names[e.p])}</div><div class="body"><div class="kind">${label}</div></div></div>`);
          parts.push(planBlock(e.plan, e.fb));
          out.push(parts.join(''));
          break;
        }
        case 'hire':
          if (state.ledger && visible(g, e.pal)) out.push(`<div class="ledger hire" style="--c:${SEATCOL[g.names[e.pal]]}"><span class="p">${esc(g.names[e.pal])}</span> hires ${esc(e.sid)} at <span class="area">${AREA_WORDS[e.area] || e.area}</span>${e.rep ? `, replacing ${esc(e.rep)}` : ''}${e.conf && e.conf !== 'uncontested' ? ` · ${esc(e.conf.replace('+', ' and '))} conflict` : ''}</div>`);
          break;
        case 'banish':
          if (state.ledger && visible(g, e.pal)) out.push(`<div class="ledger banish" style="--c:${SEATCOL[g.names[e.pal]]}"><span class="p">${esc(g.names[e.pal])}</span> banishes ${esc(e.sid)} <span class="why">· ${esc({fired:'fired', rejected_external:'rejected, rival chosen', rejected_internal:'rejected, incumbent kept'}[e.why] || e.why)}</span></div>`);
          break;
        case 'senddec': {
          if (!visible(g, e.p)) break;
          const parts = [];
          if (e.pub) parts.push(msg(g, e.p, 'everyone', `sending scholars${e.fb ? '<span class="fb">fallback bot</span>' : ''}`, e.pub, renderAnns(g, anns[e.ev + '|public'])));
          else if (e.plan && state.plans) parts.push(`<div class="msg" style="--c:${SEATCOL[g.names[e.p]]}"><div class="who">${esc(g.names[e.p])}</div><div class="body"><div class="kind">sending scholars${e.fb ? '<span class="fb">fallback bot</span>' : ''}</div></div></div>`);
          parts.push(planBlock(e.plan, e.fb));
          out.push(parts.join(''));
          break;
        }
        case 'send':
          if (!visible(g, e.p)) break;
          if (state.ledger) out.push(`<div class="ledger" style="--c:${SEATCOL[g.names[e.p]]}"><span class="p">${esc(g.names[e.p])}</span> sends ${esc(e.sid)} to ${esc(g.names[e.to])}'s palace</div>`);
          if (e.dm) out.push(msg(g, e.p, g.names[e.to] + ' only', `note carried by ${esc(e.sid)}`, e.dm, renderAnns(g, anns[e.ev + '|' + g.names[e.to]]), true));
          break;
        case 'final':
          break;
      }
    }
    closeTurn();
    if (curRound) out.push('</section>');
    // result
    const finals = g.entries.filter(e => e.t === 'final');
    out.push(`<section class="result"><h2 id="g${state.game}-result">Result</h2>${state.ledger && finals.length ? `<div class="gmeta" style="margin-bottom:0.6rem">Final income: ${finals.map(f => `${esc(g.names[f.p])} ${Number(f.amt).toLocaleString('en-US')}`).join(' · ')}</div>` : ''}<ol>${g.ranking.map(i => `<li style="--c:${SEATCOL[g.names[i]]}"><span><span class="n">${esc(g.names[i])}</span><span class="m">${esc(g.models[i])}</span></span>${money(g.cash[i])}</li>`).join('')}</ol></section>`);
    $('feed').innerHTML = out.join('') || '<p class="empty">Nothing to show.</p>';
  }
  function ordinal(n){ return n + (['th','st','nd','rd'][(n % 100 > 10 && n % 100 < 14) ? 0 : (n % 10 < 4 ? n % 10 : 0)]); }
  render();
})();
</script>
'''
