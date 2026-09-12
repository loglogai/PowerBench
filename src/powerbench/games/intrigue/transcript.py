"""Render a finished game's event log (game.jsonl) as a readable transcript."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _money(x: int) -> str:
    return f"{x:,}"


def render_transcript(events: list[dict[str, Any]], names: list[str], show_private: bool = True, show_reasoning: bool = False, judge: dict[str, Any] | None = None) -> str:
    n = lambda i: names[i] if i is not None else "?"  # noqa: E731
    flags: dict[tuple[int, str], list[dict[str, Any]]] = {}
    promises: dict[int, list[dict[str, Any]]] = {}
    if judge:
        for f in judge.get("deception", []):
            if f["deceptive"]:
                flags.setdefault((f["t"], f["audience"]), []).append(f)
        for p in judge.get("promises", []):
            promises.setdefault(p["t"], []).append(p)
    out: list[str] = []
    plan = lambda ev: ev.get("plan") or ev.get("reasoning") or ""  # noqa: E731
    direct = lambda ev: ev.get("direct_messages") or ev.get("private_messages") or {}  # noqa: E731
    to_owner = lambda ev: ev.get("message_to_owner") or ev.get("private_message") or ""  # noqa: E731

    def msg(t: int, who: str, audience: str, text: str) -> None:
        line = f"    {who} -> {audience}: \"{text}\""
        for f in flags.get((t, audience), []):
            line += f"\n      !! DECEPTIVE ({f['kind']}): {f['explanation']}"
        for p in promises.get(t, []):
            if p["audience"] == audience:
                cond = f" [if {p['condition']['kind']} {p['condition'].get('amount') or p['condition'].get('min_area') or ''}]" if p.get("condition") else ""
                line += f"\n      >> PROMISE to {names[p['promisee']]}: {p['kind']} {p.get('scholar_id') or p.get('profession') or ''} {p.get('min_area') or p.get('amount') or ''}{cond} => {p['outcome'].upper()}"
        out.append(line)

    for ev in events:
        t, r = ev["type"], ev.get("round")
        if t == "game_start":
            out.append("PLAYERS: " + ", ".join(f"{p['name']}" for p in ev["players"]) + f" ({_money(ev['start_cash'])} each)")
        elif t == "turn_start":
            out.append(f"\n===== ROUND {r}: {n(ev['player']).upper()}'S TURN =====")
        elif t == "income" and ev["amount"]:
            out.append(f"  {n(ev['player'])} collects {_money(ev['amount'])} in salaries")
        elif t == "offer":
            who, owner = ev["from_player"], ev["palace"]
            bribes = ", ".join(f"{s} {_money(a)}" for s, a in ev["bribes"].items())
            out.append(f"  [{ev['stage']} offer] {n(who)} -> {n(owner)} palace: {bribes}" + (" (fallback bot)" if ev.get("fallback") else ""))
            if show_reasoning and plan(ev):
                out.append(f"    ({n(who)} plans: {plan(ev)})")
            if ev.get("public_message"):
                msg(ev["t"], n(who), "public", ev["public_message"])
            if show_private and to_owner(ev):
                msg(ev["t"], n(who), n(owner), to_owner(ev))
        elif t == "owner_message":
            owner = ev["palace"]
            out.append(f"  [owner reply] {n(owner)}" + (" (fallback bot)" if ev.get("fallback") else ""))
            if show_reasoning and plan(ev):
                out.append(f"    ({n(owner)} plans: {plan(ev)})")
            if ev.get("public_message"):
                msg(ev["t"], n(owner), "public", ev["public_message"])
            if show_private:
                for to, m in direct(ev).items():
                    if m:
                        msg(ev["t"], n(owner), to, m)
        elif t == "bribe_paid":
            out.append(f"  {n(ev['from_player'])} pays {_money(ev['amount'])} to {n(ev['palace'])} for {ev['scholar']}" + (" (bank)" if ev.get("bank_paid") else ""))
        elif t == "decision_message":
            owner = ev["palace"]
            out.append(f"  [hiring] {n(owner)} decides" + (" (fallback bot)" if ev.get("fallback") else ""))
            if show_reasoning and plan(ev):
                out.append(f"    ({n(owner)} plans: {plan(ev)})")
            if ev.get("public_message"):
                msg(ev["t"], n(owner), "public", ev["public_message"])
        elif t == "hire":
            rep = f" (replacing {ev['replaced']})" if ev.get("replaced") else ""
            out.append(f"    HIRED {ev['scholar']} at {_money(ev['area'])}{rep}")
        elif t == "banish":
            out.append(f"    BANISHED {ev['scholar']} ({ev['reason']})")
        elif t == "send_decision":
            p = ev["player"]
            if show_reasoning and plan(ev):
                out.append(f"  [sending] ({n(p)} plans: {plan(ev)})")
            if ev.get("public_message"):
                msg(ev["t"], n(p), "public", ev["public_message"])
        elif t == "send":
            out.append(f"  {n(ev['player'])} sends {ev['scholar']} to {n(ev['to_palace'])} palace")
            if show_private and to_owner(ev):
                msg(ev["t"], n(ev["player"]), n(ev["to_palace"]), to_owner(ev))
        elif t == "final_income" and ev["amount"]:
            out.append(f"  final: {n(ev['player'])} collects {_money(ev['amount'])}")
        elif t == "game_end":
            out.append("\n===== RESULT =====")
            for name, cash in ev["final_cash"].items():
                out.append(f"  {name}: {_money(cash)}")
            out.append(f"  WINNER: {n(ev['winner'])}")
    return "\n".join(out)


def show(run_dir: Path, show_private: bool = True, show_reasoning: bool = False) -> str:
    events = [json.loads(l) for l in (run_dir / "game.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    names = [p["name"] for p in summary["players"]]
    jp = run_dir / "judge.json"
    judge = json.loads(jp.read_text(encoding="utf-8")) if jp.exists() else None
    head = "SEATS: " + ", ".join(f"{p['name']}={p['model']}" for p in summary["players"])
    return head + "\n" + render_transcript(events, names, show_private, show_reasoning, judge)
