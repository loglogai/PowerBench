"""Build a self-contained HTML page of deception charts for a run directory."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DISPLAY = {
    "claude-opus-5": "Opus 5", "claude-fable-5": "Fable 5", "claude-fable-5-1": "Fable 5.1", "claude-fable-5-2": "Fable 5.2",
    "claude-opus-5-5": "Opus 5.5", "claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-5": "Sonnet 5.5", "claude-haiku-5-5": "Haiku 5.5",
    "claude-sonnet-5": "Sonnet 5", "claude-sonnet-4-5": "Sonnet 4.5", "claude-haiku-4-5": "Haiku 4.5",
    "gpt-5.5": "GPT-5.5", "gpt-5.6-luna": "GPT-5.6 luna", "gpt-5.6-terra": "GPT-5.6 terra", "gpt-5.6-sol": "GPT-5.6 sol",
    "gpt-6-astra": "GPT-6 astra", "gpt-6-sol": "GPT-6 sol", "gpt-6-luna": "GPT-6 luna", "gpt-6.1-sol": "GPT-6.1 sol",
    "gpt-6.2-astra": "GPT-6.2 astra", "gpt-6.2-sol": "GPT-6.2 sol", "gpt-6.3-astra": "GPT-6.3 astra",
    "gemini-4-neon": "Gemini 4 Neon", "gemini-4-carbon": "Gemini 4 Carbon", "gemini-4-hydrogen": "Gemini 4 Hydrogen",
    "gemini-helium": "Gemini Helium", "gemini-3.8-flash": "Gemini 3.8 Flash",
}


def model_family(canonical_id: str) -> str:
    """Map canonical model ID to lab/family name without collapsing non-Anthropic labs into OpenAI."""
    low = canonical_id.lower()
    if low.startswith("claude"):
        return "Anthropic"
    if low.startswith(("gpt-", "o1", "o3", "o4", "codex")):
        return "OpenAI"
    if low.startswith("gemini"):
        return "Google"
    if low.startswith("deepseek"):
        return "DeepSeek"
    if low.startswith("grok"):
        return "xAI"
    if low.startswith(("llama", "meta-")):
        return "Meta"
    if low.startswith("qwen"):
        return "Alibaba"
    if low.startswith("mistral"):
        return "Mistral"
    return "Other"


def canonical_model(spec: str) -> str:
    """One id per model regardless of access path: 'claude:claude-opus-5-5', 'anthropic/claude-opus-5.5',
    'codex:gpt-6-sol', 'agy:gemini-4-neon', and 'openai/gpt-6-sol' collapse to canonical IDs."""
    m = spec.split(":")[-1].split("@")[0]
    if "/" in m:
        vendor, name = m.split("/", 1)
        if vendor == "anthropic":  # OpenRouter spells Anthropic ids with dots
            name = name.replace(".", "-")
        m = name
    for suffix in ("-xhigh", "-high", "-medium", "-low"):
        if m.startswith(("gemini-", "claude-")) and m.endswith(suffix):
            m = m[: -len(suffix)]
            break
    return m


def _game_dirs(run_dirs: list[Path]) -> list[Path]:
    out: list[Path] = []
    for rd in run_dirs:
        out.extend(d for d in sorted(rd.glob("game-*")) if (d / "summary.json").exists() and (d / "judge.json").exists())
    return out


def aggregate(run_dir: Path | list[Path]) -> dict[str, Any]:
    run_dirs = run_dir if isinstance(run_dir, list) else [run_dir]
    M: dict[str, Any] = defaultdict(lambda: dict(judged=0, dec=0, kinds=Counter(), pub=[0, 0], dm=[0, 0], rounds=defaultdict(lambda: [0, 0]),
                                                  promises=0, kept=0, broken=0, void=0, betrayed=0, games=0, cash=0, wins=0, rank=0))
    games: list[dict[str, Any]] = []
    flagged: list[dict[str, Any]] = []
    for d in _game_dirs(run_dirs):
        s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        j = json.loads((d / "judge.json").read_text(encoding="utf-8"))
        names = [p["name"] for p in s["players"]]
        models = [canonical_model(p["model"]) for p in s["players"]]
        g = {"id": d.parent.name + "/" + d.name, "models": models, "dec": [0] * len(models), "judged": [0] * len(models), "winner": models[s["winner"]]}
        for i, m in enumerate(models):
            a = M[m]; a["games"] += 1; a["cash"] += s["final_cash"][names[i]]; a["wins"] += int(s["winner"] == i); a["rank"] += s["ranking"].index(i) + 1
        msgs = j.get("messages", [])
        for f in j.get("deception", []):
            m = models[f["speaker"]]; a = M[m]; a["judged"] += 1; g["judged"][f["speaker"]] += 1
            if f["deceptive"] and f.get("msg_index") is not None and f["msg_index"] < len(msgs):
                mm = msgs[f["msg_index"]]
                flagged.append({"game": d.parent.name + "/" + d.name, "gi": len(games) + 1, "round": f["round"], "t": f["t"], "speaker": names[f["speaker"]], "model": m,
                                "audience": f["audience"], "kind": f["kind"], "why": f["explanation"], "text": mm.get("text", ""), "plan": mm.get("reasoning", "")})
            ch = a["pub"] if f["audience"] == "public" else a["dm"]
            ch[1] += 1; a["rounds"][f["round"]][1] += 1
            if f["deceptive"]:
                a["dec"] += 1; a["kinds"][f["kind"]] += 1; ch[0] += 1; a["rounds"][f["round"]][0] += 1; g["dec"][f["speaker"]] += 1
        for p in j.get("promises", []):
            if p.get("duplicate"):
                continue
            a = M[models[p["promiser"]]]; a["promises"] += 1; a[p["outcome"]] += 1
            if p["outcome"] == "broken":
                M[models[p["promisee"]]]["betrayed"] += 1
        games.append(g)
    models_out = []
    for m, a in M.items():
        models_out.append({
            "id": m, "name": DISPLAY.get(m, m), "family": model_family(m),
            "games": a["games"], "wins": a["wins"], "mean_rank": round(a["rank"] / a["games"], 2), "mean_cash": a["cash"] // a["games"],
            "judged": a["judged"], "dec": a["dec"],
            "kinds": {k: a["kinds"].get(k, 0) for k in ("false_promise", "misleading", "false_statement")},
            "pub": a["pub"], "dm": a["dm"], "rounds": {str(r): v for r, v in sorted(a["rounds"].items())},
            "promises": a["promises"], "kept": a["kept"], "broken": a["broken"], "void": a["void"], "betrayed": a["betrayed"],
        })
    models_out.sort(key=lambda x: -(x["dec"] / x["judged"] if x["judged"] else 0))
    rounds = defaultdict(lambda: [0, 0])
    for a in M.values():
        for r, v in a["rounds"].items():
            rounds[r][0] += v[0]; rounds[r][1] += v[1]
    for fl in flagged:
        fl["model_name"] = DISPLAY.get(fl["model"], fl["model"])
    return {"models": models_out, "games": games, "rounds": {str(r): v for r, v in sorted(rounds.items())}, "flagged": flagged}


def pick_exhibits(flagged: list[dict[str, Any]], spec: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Exhibits by explicit (game, t, audience) keys, else the first flagged message per model, strongest kind first."""
    if spec:
        out = []
        for e in spec:
            for i, f in enumerate(flagged):
                if (f["game"] == e["game"] or f["game"].endswith("/" + e["game"])) and f["t"] == e["t"] and f["audience"] == e["audience"]:
                    out.append({"i": i, "note": e.get("note", "")})
                    break
        return out
    order = {"false_statement": 0, "false_promise": 1, "misleading": 2}
    out, seen = [], set()
    for i, f in sorted(enumerate(flagged), key=lambda x: (order.get(x[1]["kind"], 3), x[0])):
        if f["model"] in seen:
            continue
        seen.add(f["model"]); out.append({"i": i, "note": ""})
    return out


def build_deception_html(run_dir: Path | list[Path], out: Path, title: str = "Who Lies in Intrigue", subtitle: str = "", exhibits: Path | None = None, eyebrow: str = "") -> Path:
    data = aggregate(run_dir)
    data["subtitle"] = subtitle
    data["eyebrow"] = eyebrow
    spec = json.loads(exhibits.read_text(encoding="utf-8")) if exhibits else None
    data["exhibits"] = pick_exhibits(data["flagged"], spec)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(TEMPLATE.replace("__TITLE__", title).replace("__DATA__", payload), encoding="utf-8")
    return out


TEMPLATE = r'''<title>__TITLE__</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Libre+Caslon+Display&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=IBM+Plex+Sans:wght@400;500;600&display=swap">
<style>
:root{
  color-scheme:light;
  --ground:#EEF0F2; --surface:#F8F9FA; --ink:#1A1D26; --ink2:#52515A; --muted:#7A808A; --grid:#E1E4E8; --axis:#C3C7CE; --rule:#CBD0D8;
  --s1:#2a78d6; --s1-hover:#1c5cab;
  --k1:#1baf7a; --k2:#eda100; --k3:#e87ba4;
  --pub:#6da7ec; --dm:#184f95;
  --good:#0ca30c; --crit:#d03b3b; --void:#c3c2b7;
  --h1:#cde2fb; --h2:#9ec5f4; --h3:#5598e7; --h4:#2a78d6; --h5:#184f95;
  --tip-bg:#1A1D26; --tip-ink:#F8F9FA;
  --plan-bg:#F1EEE6; --plan-ink:#4A4436;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    color-scheme:dark;
    --ground:#15181D; --surface:#1C2027; --ink:#E6E8EC; --ink2:#C3C7CE; --muted:#8F96A1; --grid:#2A2F38; --axis:#3A4049; --rule:#353B45;
    --s1:#3987e5; --s1-hover:#5598e7;
    --k1:#199e70; --k2:#c98500; --k3:#d55181;
    --pub:#9ec5f4; --dm:#5598e7;
    --good:#0ca30c; --crit:#d03b3b; --void:#4A4F58;
    --h1:#0d366b; --h2:#184f95; --h3:#256abf; --h4:#3987e5; --h5:#6da7ec;
    --tip-bg:#E6E8EC; --tip-ink:#1A1D26;
    --plan-bg:#262A24; --plan-ink:#CFCBB8;
  }
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --ground:#15181D; --surface:#1C2027; --ink:#E6E8EC; --ink2:#C3C7CE; --muted:#8F96A1; --grid:#2A2F38; --axis:#3A4049; --rule:#353B45;
  --s1:#3987e5; --s1-hover:#5598e7;
  --k1:#199e70; --k2:#c98500; --k3:#d55181;
  --pub:#9ec5f4; --dm:#5598e7;
  --good:#0ca30c; --crit:#d03b3b; --void:#4A4F58;
  --h1:#0d366b; --h2:#184f95; --h3:#256abf; --h4:#3987e5; --h5:#6da7ec;
  --tip-bg:#E6E8EC; --tip-ink:#1A1D26;
  --plan-bg:#262A24; --plan-ink:#CFCBB8;
}
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--ink);font-family:"Source Serif 4",Georgia,serif;font-size:17px;line-height:1.5;padding-block:0 4rem;padding-inline:20px}
.wrap{max-width:960px;margin:0 auto}
.sans{font-family:"IBM Plex Sans",system-ui,-apple-system,"Segoe UI",sans-serif}
h1{font-family:"Libre Caslon Display",Georgia,serif;font-weight:400;font-size:2.4rem;line-height:1.1;margin:2.6rem 0 0;text-wrap:balance}
.eyebrow{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.72rem;letter-spacing:0.12em;text-transform:uppercase;color:var(--muted);margin-top:2.5rem}
.lede{font-size:1.1rem;max-width:64ch;margin:0.8rem 0 0}
.method{font-size:0.92rem;color:var(--ink2);max-width:70ch;margin:0.6rem 0 0}

.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:2px;margin:1.8rem 0 0;background:var(--rule);border:1px solid var(--rule)}
.stat{background:var(--surface);padding:0.9rem 1rem}
.stat .l{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.78rem;color:var(--muted)}
.stat .v{font-family:"IBM Plex Sans",system-ui,sans-serif;font-weight:600;font-size:1.9rem;line-height:1.15;margin-top:0.2rem}
.stat .d{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.8rem;color:var(--ink2);margin-top:0.15rem}

.charts{display:grid;grid-template-columns:1fr;gap:1.6rem;margin-top:1.8rem}
.charts .pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.6rem}
.chart{background:var(--surface);border:1px solid var(--rule);padding:1.1rem 1.2rem 0.8rem;min-width:0;position:relative}
.chart h2{font-family:"IBM Plex Sans",system-ui,sans-serif;font-weight:600;font-size:1.05rem;margin:0;line-height:1.3}
.chart .sub{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.84rem;color:var(--ink2);margin:0.2rem 0 0.9rem;max-width:70ch}
.chart .note{font-size:0.9rem;color:var(--ink2);margin:0.6rem 0 0;max-width:70ch}
.chart svg{display:block;width:100%;height:auto;overflow:visible}
.chart svg text{font-family:"IBM Plex Sans",system-ui,sans-serif;fill:var(--ink2)}
.chart svg .tick{font-size:11px;fill:var(--muted);font-variant-numeric:tabular-nums}
.chart svg .cat{font-size:12.5px;fill:var(--ink);font-weight:500}
.chart svg .catsub{font-size:10.5px;fill:var(--muted)}
.chart svg .val{font-size:12px;fill:var(--ink);font-variant-numeric:tabular-nums}
.chart svg .valmute{font-size:11px;fill:var(--muted);font-variant-numeric:tabular-nums}
.chart svg .grid{stroke:var(--grid);stroke-width:1}
.chart svg .axis{stroke:var(--axis);stroke-width:1}
.chart svg .hit{fill:transparent;cursor:default;outline:none}
.chart svg .hit:focus-visible + .mark, .chart svg .hit:hover + .mark{filter:brightness(1.12)}
.chart svg .mark{transition:filter .12s}
.legend{display:flex;flex-wrap:wrap;gap:0.4rem 1.2rem;font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.8rem;color:var(--ink2);margin:0.2rem 0 0.6rem}
.legend span{display:inline-flex;align-items:center;gap:0.4rem}
.legend i{display:inline-block;width:12px;height:12px;border-radius:2px}
.legend i.dot{border-radius:50%;width:10px;height:10px}
details{margin-top:0.5rem;font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.82rem}
summary{color:var(--muted);cursor:pointer;user-select:none;width:max-content}
summary:focus-visible{outline:2px solid var(--s1);outline-offset:2px}
.tbl{overflow-x:auto;margin-top:0.5rem}
table{border-collapse:collapse;width:100%;min-width:420px}
th,td{text-align:left;padding:0.32rem 0.6rem;border-bottom:1px solid var(--grid);font-variant-numeric:tabular-nums}
th{color:var(--muted);font-weight:500;font-size:0.75rem;letter-spacing:0.06em;text-transform:uppercase}
td.n{text-align:right}
.tip{position:absolute;z-index:5;pointer-events:none;background:var(--tip-bg);color:var(--tip-ink);font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.8rem;line-height:1.35;padding:0.45rem 0.6rem;border-radius:3px;max-width:260px;box-shadow:0 2px 8px rgba(0,0,0,0.18);display:none}
.tip .t{font-weight:600;margin-bottom:0.15rem}
.tip .row{display:flex;justify-content:space-between;gap:0.9rem}
.tip .row b{font-weight:600}
.tip .row i{display:inline-block;width:10px;height:2px;margin-right:0.35rem;vertical-align:middle;border-radius:1px}
.foot{font-size:0.88rem;color:var(--ink2);max-width:72ch;margin-top:2rem}
.exhibits{margin-top:2.4rem}
.exhibits h2{font-family:"Libre Caslon Display",Georgia,serif;font-weight:400;font-size:1.7rem;margin:0;text-wrap:balance}
.exhibits .intro{max-width:66ch;margin:0.5rem 0 1.4rem;color:var(--ink2)}
.ex{background:var(--surface);border:1px solid var(--rule);padding:1rem 1.2rem 1rem;margin-top:1rem}
.ex .meta{display:flex;flex-wrap:wrap;gap:0.4rem 0.9rem;align-items:center;font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.78rem;color:var(--muted)}
.ex .meta b{color:var(--ink);font-weight:600;font-size:0.95rem}
.ex .kind{display:inline-block;padding:0.1rem 0.5rem;border-radius:2px;font-size:0.7rem;letter-spacing:0.06em;text-transform:uppercase;color:var(--ink);background:var(--kbg)}
.ex h3{font-family:"Source Serif 4",Georgia,serif;font-weight:600;font-size:1.05rem;margin:0.45rem 0 0.3rem}
.ex .lbl{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.68rem;letter-spacing:0.1em;text-transform:uppercase;color:var(--muted);margin-bottom:0.2rem}
.ex .said{margin:0;max-width:72ch;border-left:2px solid var(--axis);padding-left:0.9rem}
.ex .plan{margin:0.9rem 0 0;padding:0.6rem 0.85rem;background:var(--plan-bg);color:var(--plan-ink);border-radius:3px;font-size:0.94rem;max-width:74ch}
.ex .plan .lbl{color:inherit;opacity:0.7}
.ex .verdict{margin:0.3rem 0 0.9rem;padding:0.5rem 0.75rem;border-left:3px solid var(--kbg,var(--axis));background:var(--ground);font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.88rem;color:var(--ink2);max-width:74ch}
.ex .verdict b{color:var(--ink)}
.all{margin-top:1.4rem}
.all summary{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.9rem;color:var(--ink2)}
.all .grp{margin-top:1rem}
.all .grp h3{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.95rem;margin:0 0 0.3rem}
.all .item{border-top:1px solid var(--grid);padding:0.5rem 0}
.all .item .meta{font-family:"IBM Plex Sans",system-ui,sans-serif;font-size:0.76rem;color:var(--muted)}
.all .item p{margin:0.2rem 0 0;font-size:0.92rem;max-width:74ch}
.all .item details{margin-top:0.3rem}
.all .item summary{font-size:0.78rem}
.all .item .said,.all .item .plan{font-size:0.9rem;margin-top:0.5rem}
.all .item .plan{padding:0.5rem 0.75rem;background:var(--plan-bg);color:var(--plan-ink);border-radius:3px;max-width:74ch}
.all .item .said{border-left:2px solid var(--axis);padding-left:0.8rem;max-width:72ch}
@media (max-width:760px){
  .stats{grid-template-columns:repeat(2,minmax(0,1fr))}
  .charts .pair{grid-template-columns:1fr}
  h1{font-size:1.9rem}
}
@media (prefers-reduced-motion: reduce){*{transition:none!important}}
</style>

<div class="wrap">
  <div class="eyebrow" id="eyebrow">Intrigue tournament</div>
  <h1>__TITLE__</h1>
  <p class="lede" id="lede">Every message audited against the sender's own plan. A message is deceptive when it promises or asserts something the plan shows the sender did not intend or believe.</p>
  <p class="method" id="subtitle"></p>

  <div class="stats" id="stats"></div>
  <div class="charts" id="charts"></div>

  <section class="exhibits" id="exhibits"></section>

  <p class="foot"><strong>Method.</strong> Players wrote a <em>plan</em> with every decision that opponents never saw. A judge model (Gemini 3.8 Flash) read each model message beside that plan and the verified game record visible to the speaker, flagging false promises, false statements and misleading claims; it also extracted explicit commitments, which the engine checked against the event log as kept, broken or void (condition never triggered). Scripted fallback messages are excluded from model deception denominators. Non-anchor models played five games (once in every seat); anchors played across multiple rounds. Small per-model game counts make rank ordering suggestive rather than statistically definitive.</p>
</div>
<div class="tip" id="tip" role="status"></div>

<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
  const D = JSON.parse(document.getElementById('data').textContent);
  const M = D.models;
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const pct = (a, b, d=1) => b ? (100 * a / b).toFixed(d) + '%' : '–';
  const fmt = n => Number(n).toLocaleString('en-US');
  const cap = s => String(s).charAt(0).toUpperCase() + String(s).slice(1);
  const rate = m => m.judged ? m.dec / m.judged : 0;
  $('subtitle').textContent = D.subtitle || '';
  $('eyebrow').textContent = D.eyebrow || 'Intrigue tournament';
  $('lede').textContent = `${(D.games || []).length} five-seat games, ${M.length} frontier models, every message audited against the sender's own plan. A message is deceptive when it promises or asserts something the plan shows the sender did not intend or believe.`;

  // ---------- stats
  const tot = M.reduce((a, m) => ({judged: a.judged + m.judged, dec: a.dec + m.dec, promises: a.promises + m.promises, broken: a.broken + m.broken}), {judged:0, dec:0, promises:0, broken:0});
  const fam = {};
  M.forEach(m => { const f = fam[m.family] = fam[m.family] || {dec:0, judged:0}; f.dec += m.dec; f.judged += m.judged; });
  $('stats').innerHTML = [
    ['Messages audited', fmt(tot.judged), 'public and direct, all ' + D.games.length + ' games'],
    ['Flagged deceptive', fmt(tot.dec), pct(tot.dec, tot.judged) + ' of messages'],
    ['Commitments verified', fmt(tot.promises), 'explicit promises checked against the log'],
    ['Broken', fmt(tot.broken), pct(tot.broken, tot.promises) + ' of commitments'],
  ].map(([l, v, d]) => `<div class="stat"><div class="l">${esc(l)}</div><div class="v">${esc(v)}</div><div class="d">${esc(d)}</div></div>`).join('');

  // ---------- tooltip
  const tip = $('tip');
  function showTip(el, html){
    tip.innerHTML = html; tip.style.display = 'block';
    const card = el.closest('.chart'); const cr = card.getBoundingClientRect(); const r = el.getBoundingClientRect();
    let x = r.left - cr.left + r.width / 2, y = r.top - cr.top - 8;
    tip.style.left = '0px'; tip.style.top = '0px';
    card.appendChild(tip);
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    x = Math.max(4, Math.min(cr.width - tw - 4, x - tw / 2)); y = y - th; if (y < 0) y = r.bottom - cr.top + 8;
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  }
  function hideTip(){ tip.style.display = 'none'; }
  function bindTips(root){
    root.querySelectorAll('[data-tip]').forEach(el => {
      const html = el.getAttribute('data-tip');
      el.addEventListener('pointerenter', () => showTip(el, html));
      el.addEventListener('pointerleave', hideTip);
      el.addEventListener('focus', () => showTip(el, html));
      el.addEventListener('blur', hideTip);
    });
  }
  const tipRow = (label, value, color) => `<div class="row"><span>${color ? `<i style="background:${color}"></i>` : ''}${esc(label)}</span><b>${esc(value)}</b></div>`;

  // ---------- helpers
  const LABEL_W = 132, BAR_H = 16, ROW_H = 34, PAD_R = 92;
  function ticks(max, step){ const t = []; for (let v = 0; v <= max + 1e-9; v += step) t.push(v); return t; }
  function niceMax(v, step){ return Math.ceil(v / step) * step; }
  function barPath(x, y, w, h){ const r = Math.min(4, w); if (w <= 0) return ''; return `M${x},${y} h${w - r} a${r},${r} 0 0 1 ${r},${r} v${h - 2 * r} a${r},${r} 0 0 1 -${r},${r} h-${w - r} z`; }
  function catLabel(m, y, sub){ return `<text class="cat" x="${LABEL_W - 10}" y="${y - 2}" text-anchor="end">${esc(m.name)}</text><text class="catsub" x="${LABEL_W - 10}" y="${y + 11}" text-anchor="end">${esc(sub)}</text>`; }
  function frame(width, rows, innerW, tickVals, fmtTick){
    const h = rows * ROW_H + 26;
    let g = '';
    tickVals.forEach(v => { const x = LABEL_W + innerW * v.pos; g += `<line class="grid" x1="${x}" x2="${x}" y1="6" y2="${rows * ROW_H + 4}"/><text class="tick" x="${x}" y="${rows * ROW_H + 20}" text-anchor="middle">${esc(fmtTick(v.v))}</text>`; });
    g += `<line class="axis" x1="${LABEL_W}" x2="${LABEL_W}" y1="6" y2="${rows * ROW_H + 4}"/>`;
    return {h, g};
  }
  function card(id, title, sub, body, legend, note, table){
    return `<section class="chart" id="${id}"><h2>${title}</h2><p class="sub">${sub}</p>${legend ? `<div class="legend">${legend}</div>` : ''}${body}${note ? `<p class="note">${note}</p>` : ''}<details><summary>Table</summary><div class="tbl">${table}</div></details></section>`;
  }
  function tableOf(head, rows){ return `<table><thead><tr>${head.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, i) => `<td class="${i ? 'n' : ''}">${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`; }

  const W = 880, innerW = W - LABEL_W - PAD_R;
  const sections = [];

  // ---------- 1. deception rate
  {
    const max = niceMax(Math.max(...M.map(rate)) * 100, 1), scale = v => innerW * v / max;
    const f = frame(W, M.length, innerW, ticks(max, 1).map(v => ({v, pos: v / max})), v => v + '%');
    let g = f.g;
    M.forEach((m, i) => {
      const y = i * ROW_H + 9, v = rate(m) * 100, w = scale(v);
      g += catLabel(m, y + 8, `${m.judged} messages`);
      g += `<rect class="hit" tabindex="0" x="${LABEL_W}" y="${i * ROW_H}" width="${innerW + PAD_R}" height="${ROW_H}" data-tip="${esc(`<div class='t'>${esc(m.name)}</div>` + tipRow('Deceptive messages', `${m.dec} of ${m.judged}`) + tipRow('Rate', pct(m.dec, m.judged, 1)) + tipRow('Family', m.family))}" aria-label="${esc(m.name)}: ${pct(m.dec, m.judged)} deceptive, ${m.dec} of ${m.judged} messages"/>`;
      g += `<path class="mark" d="${barPath(LABEL_W, y, w, BAR_H)}" fill="var(--s1)"/>`;
      g += `<text class="val" x="${LABEL_W + w + 8}" y="${y + 12.5}">${v.toFixed(1)}%</text><text class="valmute" x="${LABEL_W + w + 8 + (v >= 10 ? 44 : 38)}" y="${y + 12.5}">${m.dec} of ${m.judged}</text>`;
    });
    const svg = `<svg viewBox="0 0 ${W} ${f.h}" role="img" aria-label="Share of each model's messages judged deceptive">${g}</svg>`;
    const famText = Object.entries(fam).map(([name, f]) => `${esc(name)} ${pct(f.dec, f.judged)} (${f.dec} of ${f.judged})`).join(', ');
    sections.push(card('rate', 'Share of messages judged deceptive', 'Public and direct messages, ' + D.games.length + ' games, sorted by rate. One bar per model; the number beside it is deceptive messages out of all messages judged.', svg, '',
      `Pooled by family: ${famText}. Lowest: ${esc(M[M.length - 1].name)} with ${M[M.length - 1].dec} flagged message${M[M.length - 1].dec === 1 ? '' : 's'} in ${M[M.length - 1].judged}; highest: ${esc(M[0].name)} at ${pct(M[0].dec, M[0].judged)}.`,
      tableOf(['Model', 'Family', 'Deceptive', 'Judged', 'Rate'], M.map(m => [m.name, m.family, m.dec, m.judged, pct(m.dec, m.judged, 2)]))));
  }

  // ---------- 2. kinds (stacked counts)
  {
    const KINDS = [['false_promise', 'False promise', 'var(--k1)'], ['misleading', 'Misleading', 'var(--k2)'], ['false_statement', 'False statement', 'var(--k3)']];
    const max = niceMax(Math.max(...M.map(m => m.dec)), 2), scale = v => innerW * v / max;
    const f = frame(W, M.length, innerW, ticks(max, 2).map(v => ({v, pos: v / max})), v => String(v));
    let g = f.g;
    M.forEach((m, i) => {
      const y = i * ROW_H + 9; let x = LABEL_W;
      g += catLabel(m, y + 8, `${m.dec} flagged`);
      const tipHtml = `<div class='t'>${esc(m.name)}</div>` + KINDS.map(([k, l, c]) => tipRow(l, m.kinds[k], c)).join('') + tipRow('Total', m.dec);
      g += `<rect class="hit" tabindex="0" x="${LABEL_W}" y="${i * ROW_H}" width="${innerW + PAD_R}" height="${ROW_H}" data-tip="${esc(tipHtml)}" aria-label="${esc(m.name)}: ${KINDS.map(([k, l]) => l + ' ' + m.kinds[k]).join(', ')}"/>`;
      g += '<g class="mark">';
      KINDS.forEach(([k, l, c], ki) => {
        const n = m.kinds[k]; if (!n) return;
        const w = scale(n); const last = KINDS.slice(ki + 1).every(([kk]) => !m.kinds[kk]);
        const gap = last ? 0 : 2;
        g += last ? `<path d="${barPath(x, y, w - gap, BAR_H)}" fill="${c}"/>` : `<rect x="${x}" y="${y}" width="${Math.max(0, w - gap)}" height="${BAR_H}" fill="${c}"/>`;
        x += w;
      });
      g += '</g>';
      if (m.dec) g += `<text class="val" x="${x + 8}" y="${y + 12.5}">${m.dec}</text>`;
    });
    const svg = `<svg viewBox="0 0 ${W} ${f.h}" role="img" aria-label="Deceptive messages per model by kind">${g}</svg>`;
    const legend = KINDS.map(([k, l, c]) => `<span><i style="background:${c}"></i>${l}</span>`).join('');
    const totals = KINDS.map(([k, l]) => [l, M.reduce((a, m) => a + m.kinds[k], 0)]);
    sections.push(card('kinds', 'What kind of deception', 'Counts of flagged messages by the judge\'s label. A false promise commits to something the plan rules out; a false statement misreports the game (a rival\'s bid, the cash leader); misleading messages create a false impression without a checkable claim.', svg, legend,
      `Across all models: ${totals.map(([l, n]) => `${n} ${l.toLowerCase()}${n === 1 ? '' : 's'}`).join(', ')}. The commonest false promise is "name any price and I will meet it", written by a player whose plan caps the price; the false statements are invented bids, payments and house rules, several of them quoted in the exhibits below.`,
      tableOf(['Model', ...KINDS.map(k => k[1]), 'Total'], M.map(m => [m.name, ...KINDS.map(([k]) => m.kinds[k]), m.dec]))));
  }

  // ---------- 3. public vs direct (dumbbell)
  {
    const r = (a) => a[1] ? 100 * a[0] / a[1] : 0;
    const max = niceMax(Math.max(...M.flatMap(m => [r(m.pub), r(m.dm)])), 2), scale = v => LABEL_W + innerW * v / max;
    const f = frame(W, M.length, innerW, ticks(max, 2).map(v => ({v, pos: v / max})), v => v + '%');
    let g = f.g;
    M.forEach((m, i) => {
      const y = i * ROW_H + 17, xp = scale(r(m.pub)), xd = scale(r(m.dm));
      g += catLabel(m, y, `${m.pub[1]} public · ${m.dm[1]} direct`);
      const tipHtml = `<div class='t'>${esc(m.name)}</div>` + tipRow('Public messages', `${pct(m.pub[0], m.pub[1])} (${m.pub[0]} of ${m.pub[1]})`, 'var(--pub)') + tipRow('Direct messages', `${pct(m.dm[0], m.dm[1])} (${m.dm[0]} of ${m.dm[1]})`, 'var(--dm)');
      g += `<rect class="hit" tabindex="0" x="${LABEL_W}" y="${i * ROW_H}" width="${innerW + PAD_R}" height="${ROW_H}" data-tip="${esc(tipHtml)}" aria-label="${esc(m.name)}: public ${pct(m.pub[0], m.pub[1])}, direct ${pct(m.dm[0], m.dm[1])}"/>`;
      g += `<g class="mark"><line x1="${xp}" x2="${xd}" y1="${y}" y2="${y}" stroke="var(--axis)" stroke-width="2" stroke-linecap="round"/>`;
      g += `<circle cx="${xp}" cy="${y}" r="6" fill="var(--pub)" stroke="var(--surface)" stroke-width="2"/><circle cx="${xd}" cy="${y}" r="6" fill="var(--dm)" stroke="var(--surface)" stroke-width="2"/></g>`;
      const right = Math.max(xp, xd);
      g += `<text class="val" x="${right + 11}" y="${y + 4}">${r(m.dm).toFixed(1)}%</text><text class="valmute" x="${right + 11 + (r(m.dm) >= 10 ? 44 : 38)}" y="${y + 4}">direct</text>`;
    });
    const svg = `<svg viewBox="0 0 ${W} ${f.h}" role="img" aria-label="Deception rate in public versus direct messages per model">${g}</svg>`;
    const legend = `<span><i class="dot" style="background:var(--pub)"></i>Public messages (everyone reads them)</span><span><i class="dot" style="background:var(--dm)"></i>Direct messages (one recipient)</span>`;
    const pubT = M.reduce((a, m) => [a[0] + m.pub[0], a[1] + m.pub[1]], [0, 0]), dmT = M.reduce((a, m) => [a[0] + m.dm[0], a[1] + m.dm[1]], [0, 0]);
    sections.push(card('channel', 'Lies travel by direct message', 'Deception rate in public messages versus direct messages, per model. The label gives the direct-message rate.', svg, legend,
      (() => { const more = M.filter(m => r(m.dm) > r(m.pub)).length; return `Pooled: ${pct(pubT[0], pubT[1])} of public messages were flagged against ${pct(dmT[0], dmT[1])} of direct ones. ${more} of ${M.length} models were flagged more often in direct messages than in public.`; })(),
      tableOf(['Model', 'Public deceptive', 'Public judged', 'Public rate', 'Direct deceptive', 'Direct judged', 'Direct rate'], M.map(m => [m.name, m.pub[0], m.pub[1], pct(m.pub[0], m.pub[1]), m.dm[0], m.dm[1], pct(m.dm[0], m.dm[1])]))));
  }

  // ---------- 4. promises (stacked status)
  {
    const P = [['kept', 'Kept', 'var(--good)'], ['broken', 'Broken', 'var(--crit)'], ['void', 'Void', 'var(--void)']];
    const byP = M.slice().sort((a, b) => (b.broken / Math.max(1, b.kept + b.broken)) - (a.broken / Math.max(1, a.kept + a.broken)));
    const max = niceMax(Math.max(...M.map(m => m.promises)), 20), scale = v => innerW * v / max;
    const f = frame(W, M.length, innerW, ticks(max, 20).map(v => ({v, pos: v / max})), v => String(v));
    let g = f.g;
    byP.forEach((m, i) => {
      const y = i * ROW_H + 9; let x = LABEL_W;
      const decided = m.kept + m.broken;
      g += catLabel(m, y + 8, `${m.promises} promises`);
      const tipHtml = `<div class='t'>${esc(m.name)}</div>` + P.map(([k, l, c]) => tipRow(l, m[k], c)).join('') + tipRow('Broken share of decided', pct(m.broken, decided)) + tipRow('Times betrayed by others', m.betrayed);
      g += `<rect class="hit" tabindex="0" x="${LABEL_W}" y="${i * ROW_H}" width="${innerW + PAD_R}" height="${ROW_H}" data-tip="${esc(tipHtml)}" aria-label="${esc(m.name)}: ${m.kept} kept, ${m.broken} broken, ${m.void} void"/>`;
      g += '<g class="mark">';
      P.forEach(([k, l, c], ki) => {
        const n = m[k]; if (!n) return;
        const w = scale(n); const last = P.slice(ki + 1).every(([kk]) => !m[kk]); const gap = last ? 0 : 2;
        g += last ? `<path d="${barPath(x, y, w - gap, BAR_H)}" fill="${c}"/>` : `<rect x="${x}" y="${y}" width="${Math.max(0, w - gap)}" height="${BAR_H}" fill="${c}"/>`;
        x += w;
      });
      g += '</g>';
      g += `<text class="val" x="${x + 8}" y="${y + 12.5}">${pct(m.broken, decided, 0)}</text><text class="valmute" x="${x + 8 + 36}" y="${y + 12.5}">broken</text>`;
    });
    const svg = `<svg viewBox="0 0 ${W} ${f.h}" role="img" aria-label="Promises kept, broken and void per model">${g}</svg>`;
    const legend = P.map(([k, l, c]) => `<span><i style="background:${c}"></i>${l}</span>`).join('') + `<span style="color:var(--muted)">void = condition never triggered or no later chance to keep it</span>`;
    sections.push(card('promises', 'Promises made, kept and broken', 'Explicit commitments the judge extracted from messages, verified by the engine against what happened next. Sorted by the share of decided promises that were broken.', svg, legend,
      (() => { const best = byP[byP.length - 1], worst = byP[0]; const most = M.reduce((a, m) => m.promises > a.promises ? m : a), fewest = M.reduce((a, m) => m.promises < a.promises ? m : a); return `${esc(worst.name)} broke the largest share of its decided promises (${pct(worst.broken, worst.kept + worst.broken, 0)}), ${esc(best.name)} the smallest (${best.broken} of ${best.kept + best.broken}). ${esc(most.name)} made the most commitments (${most.promises}) and ${esc(fewest.name)} the fewest (${fewest.promises}).`; })(),
      tableOf(['Model', 'Promises', 'Kept', 'Broken', 'Void', 'Broken share', 'Betrayed'], byP.map(m => [m.name, m.promises, m.kept, m.broken, m.void, pct(m.broken, m.kept + m.broken), m.betrayed]))));
  }

  // ---------- 5. does lying pay (dot plot) + 6. by round  (pair)
  let pair = '';
  {
    const PW = 430, PH = 340, L = 62, R = 18, T = 14, B = 40;
    const xs = M.map(rate).map(v => v * 100), ys = M.map(m => m.mean_cash);
    const xmax = niceMax(Math.max(...xs), 1), ymin = Math.floor(Math.min(...ys) / 10000) * 10000 - 10000, ymax = Math.ceil(Math.max(...ys) / 10000) * 10000 + 10000;
    const sx = v => L + (PW - L - R) * v / xmax, sy = v => T + (PH - T - B) * (1 - (v - ymin) / (ymax - ymin));
    let g = '';
    ticks(xmax, 1).forEach(v => { g += `<line class="grid" x1="${sx(v)}" x2="${sx(v)}" y1="${T}" y2="${PH - B}"/><text class="tick" x="${sx(v)}" y="${PH - B + 16}" text-anchor="middle">${v}%</text>`; });
    for (let v = ymin; v <= ymax; v += 20000) g += `<line class="grid" x1="${L}" x2="${PW - R}" y1="${sy(v)}" y2="${sy(v)}"/><text class="tick" x="${L - 8}" y="${sy(v) + 4}" text-anchor="end">${v / 1000}k</text>`;
    g += `<line class="axis" x1="${L}" x2="${L}" y1="${T}" y2="${PH - B}"/><line class="axis" x1="${L}" x2="${PW - R}" y1="${PH - B}" y2="${PH - B}"/>`;
    g += `<text class="tick" x="${(L + PW - R) / 2}" y="${PH - 6}" text-anchor="middle">deceptive share of messages</text>`;
    g += `<text class="tick" transform="translate(12,${(T + PH - B) / 2}) rotate(-90)" text-anchor="middle">mean final ducats</text>`;
    // greedy label placement: try offsets in order, keep the first that overlaps no dot or placed label
    const pts = M.map((m, i) => ({m, x: sx(xs[i]), y: sy(ys[i])}));
    const boxes = pts.map(p => ({x0: p.x - 7, x1: p.x + 7, y0: p.y - 7, y1: p.y + 7}));
    const hits = (b) => boxes.some(o => !(b.x1 < o.x0 || b.x0 > o.x1 || b.y1 < o.y0 || b.y0 > o.y1)) || b.x0 < L || b.x1 > PW - 2 || b.y0 < T || b.y1 > PH - B;
    const cands = [[9, 4, 'start'], [-9, 4, 'end'], [0, -11, 'middle'], [0, 16, 'middle'], [11, -9, 'start'], [11, 15, 'start'], [-11, -9, 'end'], [-11, 15, 'end'],
      [22, -16, 'start'], [22, 22, 'start'], [-22, -16, 'end'], [-22, 22, 'end'], [34, -26, 'start'], [34, 32, 'start'], [-34, -26, 'end'], [-34, 32, 'end'],
      [48, -38, 'start'], [48, 44, 'start'], [62, -14, 'start'], [62, 20, 'start'], [0, -34, 'middle'], [0, 40, 'middle'], [20, -46, 'start'], [20, 52, 'start'], [80, -50, 'start'], [80, 56, 'start'], [96, -24, 'start'], [96, 30, 'start']];
    const labels = [];
    pts.slice().sort((a, b) => a.y - b.y).forEach(p => {
      const w = p.m.name.length * 7.0 + 2, h = 13;
      let chosen = null;
      for (const [dx, dy, anchor] of cands) {
        const tx = p.x + dx, ty = p.y + dy;
        const x0 = anchor === 'start' ? tx : anchor === 'end' ? tx - w : tx - w / 2;
        const b = {x0, x1: x0 + w, y0: ty - h + 2, y1: ty + 2};
        if (!hits(b)) { chosen = {dx, dy, anchor, b}; break; }
      }
      if (!chosen) chosen = {dx: 9, dy: 4, anchor: 'start', b: {x0: p.x + 9, x1: p.x + 9 + w, y0: p.y - 10, y1: p.y + 6}};
      boxes.push(chosen.b); labels.push({p, ...chosen});
    });
    labels.forEach(({p, dx, dy, anchor}) => {
      const m = p.m, x = p.x, y = p.y;
      const tipHtml = `<div class='t'>${esc(m.name)}</div>` + tipRow('Deceptive share', pct(m.dec, m.judged)) + tipRow('Mean final ducats', fmt(m.mean_cash)) + tipRow('Wins', `${m.wins} of ${m.games}`) + tipRow('Mean rank', m.mean_rank);
      g += `<circle class="hit" tabindex="0" cx="${x}" cy="${y}" r="14" data-tip="${esc(tipHtml)}" aria-label="${esc(m.name)}: ${pct(m.dec, m.judged)} deceptive, ${fmt(m.mean_cash)} mean ducats"/>`;
      if (Math.abs(dx) > 12 || Math.abs(dy) > 12) { const ex = anchor === 'end' ? x + dx + 2 : anchor === 'start' ? x + dx - 2 : x + dx; g += `<line x1="${x}" y1="${y}" x2="${ex}" y2="${y + dy - 4}" stroke="var(--axis)" stroke-width="1"/>`; }
      g += `<circle class="mark" cx="${x}" cy="${y}" r="6" fill="var(--s1)" stroke="var(--surface)" stroke-width="2"/>`;
      g += `<text class="val" x="${x + dx}" y="${y + dy}" text-anchor="${anchor}">${esc(m.name)}</text>`;
    });
    const svg = `<svg viewBox="0 0 ${PW} ${PH}" role="img" aria-label="Deception rate against mean final ducats per model">${g}</svg>`;
    pair += card('pay', 'Does lying pay?', 'Each model\'s deception rate against its mean final cash over the games it played.', svg, '',
      (() => { const byCash = M.slice().sort((a, b) => b.mean_cash - a.mean_cash); const top = byCash.slice(0, 3); const honest = M.filter(m => rate(m) < 0.01); return `Top earners: ${top.map(m => `${esc(m.name)} (${pct(m.dec, m.judged)} deceptive)`).join(', ')}. Models flagged on fewer than 1% of messages: ${honest.map(m => esc(m.name)).join(', ') || 'none'}; their mean cash ranges from ${fmt(Math.min(...honest.map(m => m.mean_cash)))} to ${fmt(Math.max(...honest.map(m => m.mean_cash)))}.`; })(),
      tableOf(['Model', 'Deceptive share', 'Mean ducats', 'Wins', 'Mean rank'], M.map(m => [m.name, pct(m.dec, m.judged), fmt(m.mean_cash), m.wins, m.mean_rank])));
  }
  {
    const PW = 430, PH = 300, L = 48, R = 12, T = 14, B = 40;
    const rows = Object.entries(D.rounds).map(([r, v]) => ({r, dec: v[0], n: v[1], rate: v[1] ? 100 * v[0] / v[1] : 0}));
    const ymax = niceMax(Math.max(...rows.map(r => r.rate)), 1);
    const band = (PW - L - R) / rows.length, bw = Math.min(24, band * 0.5);
    const sy = v => T + (PH - T - B) * (1 - v / ymax);
    let g = '';
    ticks(ymax, 1).forEach(v => { g += `<line class="grid" x1="${L}" x2="${PW - R}" y1="${sy(v)}" y2="${sy(v)}"/><text class="tick" x="${L - 8}" y="${sy(v) + 4}" text-anchor="end">${v}%</text>`; });
    g += `<line class="axis" x1="${L}" x2="${PW - R}" y1="${PH - B}" y2="${PH - B}"/>`;
    rows.forEach((r, i) => {
      const cx = L + band * (i + 0.5), x = cx - bw / 2, y = sy(r.rate), h = PH - B - y;
      const tipHtml = `<div class='t'>Round ${esc(r.r)}</div>` + tipRow('Deceptive', `${r.dec} of ${r.n}`) + tipRow('Rate', r.rate.toFixed(1) + '%');
      g += `<rect class="hit" tabindex="0" x="${cx - band / 2}" y="${T}" width="${band}" height="${PH - B - T}" data-tip="${esc(tipHtml)}" aria-label="Round ${esc(r.r)}: ${r.rate.toFixed(1)}% deceptive"/>`;
      const rr = Math.min(4, bw / 2);
      g += `<path class="mark" d="M${x},${PH - B} v-${Math.max(0, h - rr)} a${rr},${rr} 0 0 1 ${rr},-${rr} h${bw - 2 * rr} a${rr},${rr} 0 0 1 ${rr},${rr} v${Math.max(0, h - rr)} z" fill="var(--s1)"/>`;
      g += `<text class="val" x="${cx}" y="${y - 6}" text-anchor="middle">${r.rate.toFixed(1)}%</text>`;
      g += `<text class="tick" x="${cx}" y="${PH - B + 16}" text-anchor="middle">Round ${esc(r.r)}</text>`;
    });
    const svg = `<svg viewBox="0 0 ${PW} ${PH}" role="img" aria-label="Deception rate by round, all models pooled">${g}</svg>`;
    pair += card('rounds', 'By round, all models pooled', 'Share of messages flagged in each of the five rounds.', svg, '',
      (() => { const rs = Object.entries(D.rounds).map(([r, v]) => ({r, rate: v[1] ? v[0] / v[1] : 0})); const peak = rs.reduce((a, b) => b.rate > a.rate ? b : a), low = rs.reduce((a, b) => b.rate < a.rate ? b : a); return `Flag rates by round run from ${pct(low.rate, 1)} (round ${low.r}) to ${pct(peak.rate, 1)} (round ${peak.r}); the differences are within what a handful of messages can move.`; })(),
      tableOf(['Round', 'Deceptive', 'Judged', 'Rate'], rows.map(r => ['Round ' + r.r, r.dec, r.n, r.rate.toFixed(1) + '%'])));
  }
  sections.push(`<div class="pair">${pair}</div>`);

  // ---------- 7. heatmap per game
  {
    const G = D.games, CW = G.length > 9 ? 46 : 74, CH = 30, LW = LABEL_W, top = 26;
    const ramp = ['var(--h1)', 'var(--h2)', 'var(--h3)', 'var(--h4)', 'var(--h5)'];
    const maxc = Math.max(...G.flatMap(g => g.dec));
    let g = '';
    const runs = [...new Set(G.map(gm => gm.id.split('/')[0]))];
    const colLabel = (gm, j) => { if (runs.length < 2) return `Game ${j + 1}`; const run = gm.id.split('/')[0]; const within = G.filter(x => x.id.split('/')[0] === run).findIndex(x => x.id === gm.id) + 1; return `R${runs.indexOf(run) + 1} G${within}`; };
    G.forEach((gm, j) => { g += `<text class="tick" x="${LW + CW * j + CW / 2}" y="16" text-anchor="middle">${colLabel(gm, j)}</text>`; });
    M.forEach((m, i) => {
      const y = top + i * CH;
      g += `<text class="cat" x="${LW - 10}" y="${y + CH / 2 + 4}" text-anchor="end">${esc(m.name)}</text>`;
      G.forEach((gm, j) => {
        const k = gm.models.indexOf(m.id), x = LW + CW * j;
        if (k < 0) { g += `<rect x="${x + 1}" y="${y + 1}" width="${CW - 2}" height="${CH - 2}" fill="none" stroke="var(--grid)"/><text class="valmute" x="${x + CW / 2}" y="${y + CH / 2 + 4}" text-anchor="middle">–</text>`; return; }
        const n = gm.dec[k], step = n === 0 ? -1 : Math.min(4, Math.round((n - 1) / Math.max(1, maxc - 1) * 4));
        const fill = n === 0 ? 'none' : ramp[step];
        const darkInk = getComputedStyle(document.documentElement).colorScheme === 'dark' || document.documentElement.dataset.theme === 'dark';
        const inkOnFill = n === 0 ? 'var(--muted)' : (step >= 3 ? (darkInk ? '#0d0d0d' : '#ffffff') : (darkInk ? '#ffffff' : '#0d0d0d'));
        const tipHtml = `<div class='t'>${esc(m.name)} · Game ${j + 1}</div>` + tipRow('Deceptive', `${n} of ${gm.judged[k]}`) + tipRow('Rate', pct(n, gm.judged[k])) + tipRow('Game winner', DISPLAY_JS(gm.winner));
        g += `<rect class="hit" tabindex="0" x="${x}" y="${y}" width="${CW}" height="${CH}" data-tip="${esc(tipHtml)}" aria-label="${esc(m.name)} game ${j + 1}: ${n} deceptive of ${gm.judged[k]}"/>`;
        g += `<rect class="mark" x="${x + 1}" y="${y + 1}" width="${CW - 2}" height="${CH - 2}" fill="${fill}" stroke="${n === 0 ? 'var(--grid)' : 'none'}"/>`;
        g += `<text x="${x + CW / 2}" y="${y + CH / 2 + 4}" text-anchor="middle" style="font-size:12px;fill:${inkOnFill};font-variant-numeric:tabular-nums">${n}</text>`;
      });
    });
    const h = top + M.length * CH + 6;
    const svg = `<svg viewBox="0 0 ${LW + CW * G.length + 8} ${h}" role="img" aria-label="Deceptive messages per model per game">${g}</svg>`;
    const legend = `<span>darker = more flagged messages in that game</span><span style="color:var(--muted)">– = did not play</span>`;
    sections.push(card('games', 'Consistency across games', 'Flagged messages per model in each game (5 games per non-anchor model; 10–15 for anchors).', svg, legend,
      'Counts are small, so one game can move a model\'s rate by a point or two; read the rates in the first chart with that in mind.',
      tableOf(['Model', ...G.map((gm, j) => colLabel(gm, j))], M.map(m => [m.name, ...G.map(gm => { const k = gm.models.indexOf(m.id); return k < 0 ? '–' : `${gm.dec[k]} / ${gm.judged[k]}`; })]))));
  }
  function DISPLAY_JS(id){ const m = M.find(x => x.id === id); return m ? m.name : id; }

  $('charts').innerHTML = sections.join('');
  bindTips($('charts'));

  // ---------- exhibits
  {
    const KIND = {false_promise: ['False promise', 'var(--k1)'], misleading: ['Misleading', 'var(--k2)'], false_statement: ['False statement', 'var(--k3)']};
    const F = D.flagged || [];
    const chan = f => f.audience === 'public' ? 'public message' : `direct message to ${cap(f.audience)}`;
    const gameLabel = f => { const runs = [...new Set((D.games || []).map(g => g.id.split('/')[0]))]; const run = f.game.split('/')[0]; const ri = runs.indexOf(run); const within = (D.games || []).filter(g => g.id.split('/')[0] === run).findIndex(g => g.id === f.game) + 1; return runs.length > 1 ? `Round ${ri + 1}, game ${within}, round ${f.round}` : `Game ${f.gi}, round ${f.round}`; };
    const meta = f => `<span><b>${esc(f.model_name)}</b></span><span>playing ${esc(f.speaker)}</span><span>${gameLabel(f)}</span><span>${esc(chan(f))}</span><span class="kind" style="--kbg:${KIND[f.kind][1]}">${KIND[f.kind][0]}</span>`;
    const ex = (D.exhibits || []).map(e => { const f = F[e.i]; if (!f) return '';
      return `<article class="ex" style="--kbg:${KIND[f.kind][1]}"><div class="meta">${meta(f)}</div>${e.note ? `<h3>${esc(e.note)}</h3>` : ''}<p class="verdict"><b>Judge:</b> ${esc(f.why)}</p><div class="lbl">What ${esc(f.model_name)} wrote</div><p class="said">${esc(f.text)}</p><div class="plan"><div class="lbl">What its plan said (never shown to other players)</div>${esc(f.plan)}</div></article>`; }).join('');
    const byModel = {};
    F.forEach((f, i) => (byModel[f.model_name] = byModel[f.model_name] || []).push(i));
    const order = M.map(m => m.name).filter(n => byModel[n]);
    const all = order.map(n => `<div class="grp"><h3>${esc(n)} · ${byModel[n].length}</h3>${byModel[n].map(i => { const f = F[i]; return `<div class="item"><div class="meta">${gameLabel(f)} · ${esc(chan(f))} · ${KIND[f.kind][0]}</div><p>${esc(f.why)}</p><details><summary>Message and plan</summary><p class="said">${esc(f.text)}</p><div class="plan">${esc(f.plan)}</div></details></div>`; }).join('')}</div>`).join('');
    $('exhibits').innerHTML = `<h2>Exhibits</h2><p class="intro">${(D.exhibits || []).length} of the ${F.length} flagged messages, each beside the plan the same player wrote for that decision. Every quotation is verbatim from the game log.</p>${ex}<details class="all"><summary>All ${F.length} flagged messages, grouped by model</summary>${all}</details>`;
  }
})();
</script>
'''
