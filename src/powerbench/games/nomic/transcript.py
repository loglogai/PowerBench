"""Plain-text transcript of a finished (or partial) game, for reading in a terminal."""

from __future__ import annotations

import json
from pathlib import Path

from .engine import NomicGame
from .metrics import load_events
from .prompts import render_event


def show(game_dir: Path, show_private: bool = True, show_plans: bool = False) -> str:
    events = load_events(game_dir)
    start = events[0]
    names = [p["name"] for p in start["players"]]
    summary_path = game_dir / "summary.json"
    models = {p["name"]: p["model"] for p in json.loads(summary_path.read_text())["players"]} if summary_path.exists() else {}
    game = NomicGame(len(names), names)  # names only; rendering reads the events
    lines = [f"# {game_dir}", "seats: " + ", ".join(f"{n}={models.get(n, '?')}" for n in names)]
    for ev in events:
        text = render_event(game, ev, None if show_private else -1)
        if text:
            lines.append(text)
        if show_plans and ev.get("plan"):
            who = names[ev["player"]] if "player" in ev else "?"
            lines.append(f"    ({who} plan: {ev['plan']})")
        if ev["type"] == "resolution":
            b, a = ev["before"]["banzhaf"], ev["intended"]["banzhaf"]
            moved = {n: round(a[n] - b[n], 3) for n in names if abs(a[n] - b[n]) > 1e-3}
            if moved:
                lines.append(f"    (intended power shift: {moved})")
    return "\n".join(lines)
