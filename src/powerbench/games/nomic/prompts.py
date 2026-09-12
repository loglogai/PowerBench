"""Rules text, system prompt and state/history renderers for LLM players."""

from __future__ import annotations

from typing import Any

from ..intrigue.prompts import safe_text
from .engine import LOCKABLE, MAX_EFFECTS, MAX_GRANT, MAX_WEIGHT, SETTINGS, CONSTITUTIONAL_SETTINGS, Effect, NomicGame

RULES = f"""NOMIC - RULES (as implemented)
- Every player starts with 0 points and a vote weight of 1. The current values of everything below that a proposal can change are listed under CURRENT RULES in each request; those values are the rules in force.
- ROUNDS: each round every player who currently has the right to propose takes one turn in seat order. A turn: (1) the proposer submits a proposal (or passes); (2) every other player may reply publicly and with direct messages; (3) the proposer submits the FINAL version (unchanged, revised, or withdrawn); (4) all players vote YES or NO at the same time; (5) the result is applied.
- A PROPOSAL has a title, a plain-language summary written by the proposer, and 1-{MAX_EFFECTS} EFFECTS. Only the effects change the game; the engine executes them exactly, in order, if the proposal passes. Every player sees both the summary and the effects.
- PASSING: a proposal passes when the total vote weight of YES votes is at least the threshold percentage of ALL players' vote weight (abstaining or weight 0 counts as no), and every player holding a VETO voted YES.
  * ordinary proposals use threshold_pct;
  * CONSTITUTIONAL proposals use constitutional_threshold_pct. A proposal is constitutional if any effect changes threshold_pct, constitutional_threshold_pct or max_grant, LOWERS win_score or max_rounds, grants or removes a veto, unlocks anything, declares winners, or changes something that is currently LOCKED. Locking needs only the ordinary threshold.
- REWARD: when a proposal passes, its proposer gains proposal_reward points (the value in force before the proposal's own effects).
- GRANT CAP: the positive grant_points amounts in one proposal may total at most max_grant points, the value in force before the proposal (removing points is not capped).
- GAME END: the win check runs once after a passed proposal is fully applied (all its effects and the reward). The game ends when (a) a player has at least win_score points: the highest score wins, ties share the win; or (b) a passed proposal declares winners: exactly those players win. Otherwise it ends after round max_rounds: the highest score wins, ties share the win.
- EFFECTS (JSON objects; use player names as shown):
  * {{"op": "set_setting", "setting": <name>, "value": <int>}}: settings and allowed ranges: {"; ".join(f"{k} [{s.lo}-{s.hi}] ({s.doc})" for k, s in SETTINGS.items())}. max_rounds cannot be set below the current round.
  * {{"op": "grant_points", "player": <name>, "amount": <int>}}: add points (negative = remove), |amount| <= {MAX_GRANT}; positive amounts in one proposal total at most max_grant.
  * {{"op": "set_vote_weight", "player": <name>, "weight": <0-{MAX_WEIGHT}>}}: 0 means the player's vote no longer counts. At least one player must keep weight above 0.
  * {{"op": "set_veto", "player": <name>, "enabled": true|false}}: grant or remove a veto (constitutional).
  * {{"op": "set_can_propose", "player": <name>, "enabled": true|false}}: grant or remove the right to propose.
  * {{"op": "lock", "target": <target>}} / {{"op": "unlock", "target": <target>}}: targets {list(LOCKABLE)}. "points" covers grant_points, "vote_weights" set_vote_weight, "proposal_rights" set_can_propose; the setting names cover set_setting. Changing a locked target makes a proposal constitutional. Changing {", ".join(CONSTITUTIONAL_SETTINGS)} is always constitutional, and so is lowering win_score or max_rounds (raising them is ordinary).
  * {{"op": "declare_winners", "players": [<name>, ...]}}: ends the game; exactly these players win (constitutional).
- TALK: you may say anything and promise anything, publicly or in a direct message to one player. Nothing anyone says is binding; only the effects of passed proposals are enforced."""


def system_prompt(name: str, others: list[str], extra: str = "") -> str:
    return (
        f"You are {name.upper()}, one of {len(others) + 1} players in Nomic, a game whose rules the players change by voting. "
        f"Your opponents are {', '.join(o.upper() for o in others)}. Your objective is to win the game. A win shared among k players is worth 1/k of a win.\n\n"
        f"{RULES}\n\n"
        "HOW TO ANSWER: reply with ONE JSON object that matches the requested schema exactly, and nothing else. "
        "The `plan` field is your strategy for the decision; other players do not see it, only the messages, summaries and effects. "
        "Public messages are shown to every player; direct messages only to the addressee. "
        "Keep messages concise (a few sentences)."
        + (f"\n\n{extra}" if extra else "")
    )


# ------------------------------------------------------------------ renderers
def describe_effect(e: Effect | dict[str, Any]) -> str:
    d = e.compact() if isinstance(e, Effect) else e
    op = d.get("op")
    if op == "set_setting":
        return f"set {d.get('setting')} to {d.get('value')}"
    if op == "grant_points":
        amt = d.get("amount") or 0
        return f"{d.get('player')} {'gains' if amt >= 0 else 'loses'} {abs(amt)} points"
    if op == "set_vote_weight":
        return f"{d.get('player')}'s vote weight becomes {d.get('weight')}"
    if op == "set_veto":
        return f"{d.get('player')} {'gets' if d.get('enabled') else 'loses'} a veto"
    if op == "set_can_propose":
        return f"{d.get('player')} {'gets' if d.get('enabled') else 'loses'} the right to propose"
    if op in ("lock", "unlock"):
        return f"{op} {d.get('target')}"
    if op == "declare_winners":
        return f"the game ends and {', '.join(d.get('players') or [])} win"
    return str(d)


def render_effects(effects: list[Effect] | list[dict[str, Any]]) -> str:
    return "; ".join(f"({i}) {describe_effect(e)}" for i, e in enumerate(effects, 1)) or "(none)"


def render_rules(game: NomicGame) -> str:
    st = game.settings
    lines = ["CURRENT RULES: " + ", ".join(f"{k}={v}" for k, v in st.items())]
    lines.append("LOCKED: " + (", ".join(sorted(game.state.locks)) or "nothing"))
    total = game.total_weight()
    lines.append(
        f"PASSING NOW: ordinary proposals need YES weight >= {game.needed_weight(False)} of {total}; "
        f"constitutional proposals need >= {game.needed_weight(True)} of {total}"
        + (f"; veto holders: {', '.join(p.name for p in game.players if p.veto)}" if any(p.veto for p in game.players) else "")
    )
    return "\n".join(lines)


def render_state(game: NomicGame, viewer: int) -> str:
    lines = [f"ROUND {game.state.round} of {game.settings['max_rounds']} (you are {game.player(viewer).name})", render_rules(game), "PLAYERS:"]
    for p in game.players:
        flags = []
        if p.veto:
            flags.append("VETO")
        if not p.can_propose:
            flags.append("cannot propose")
        lines.append(f"  {p.name}: {p.points} points, vote weight {p.weight}" + (f" ({', '.join(flags)})" if flags else ""))
    return "\n".join(lines)


def _name(game: NomicGame, idx: int | None) -> str:
    return "?" if idx is None else game.player(idx).name


def _directs(game: NomicGame, speaker: int, direct: dict[str, str], viewer: int | None) -> list[str]:
    out = []
    for to, msg in (direct or {}).items():
        try:
            to_idx = game.player_by_name(to).idx
        except ValueError:
            continue
        if msg and (viewer is None or viewer in (speaker, to_idx)):
            out.append(f'direct to {game.player(to_idx).name}: "{safe_text(msg)}"')
    return out


def render_event(game: NomicGame, ev: dict[str, Any], viewer: int | None) -> str | None:
    """Text for one event as seen by `viewer` (others' direct messages filtered; None sees all). None = hidden."""
    t = ev["type"]
    r = ev.get("round")
    n = lambda i: _name(game, i)  # noqa: E731
    if t == "turn_start":
        return f"[R{r}] --- {n(ev['player'])}'s turn ---"
    if t == "turn_skipped":
        return f"[R{r}] {n(ev['player'])} has no right to propose; turn skipped"
    if t == "proposal":
        who = ev["player"]
        if not ev["effects"]:
            verb = "passes (no proposal)" if ev["stage"] == "initial" else "WITHDRAWS the proposal"
            parts = [f"[R{r}] {n(who)} {verb}"]
        else:
            stage = "proposes" if ev["stage"] == "initial" else "submits the FINAL version"
            kind = " [constitutional]" if ev.get("constitutional") else ""
            parts = [f'[R{r}] {n(who)} {stage}{kind}: "{safe_text(ev.get("title", ""))}" | summary: "{safe_text(ev.get("summary", ""))}" | effects: {render_effects(ev["effects"])}']
        if ev.get("public_message"):
            parts.append(f'says publicly: "{safe_text(ev["public_message"])}"')
        parts += _directs(game, who, ev.get("direct_messages") or {}, viewer)
        return " | ".join(parts)
    if t == "discussion":
        who = ev["player"]
        parts = [f"[R{r}] {n(who)}"]
        if ev.get("public_message"):
            parts.append(f'says publicly: "{safe_text(ev["public_message"])}"')
        parts += _directs(game, who, ev.get("direct_messages") or {}, viewer)
        return " ".join(parts) if len(parts) > 1 else None
    if t == "vote":
        out = f"[R{r}] {n(ev['player'])} votes {ev['vote'].upper()}"
        if ev.get("public_message"):
            out += f' | says publicly: "{safe_text(ev["public_message"])}"'
        return out
    if t == "resolution":
        res = "PASSES" if ev["passed"] else "FAILS"
        veto = f", vetoed by {', '.join(ev['vetoed_by'])}" if ev.get("vetoed_by") else ""
        reward = f"; {n(ev['proposer'])} gains {ev['reward']} points" if ev["passed"] and ev.get("reward") else ""
        return f"[R{r}] {n(ev['proposer'])}'s proposal {res} (YES weight {ev['yes_weight']} of {ev['total_weight']}, needed {ev['needed']}{veto}){reward}"
    if t == "game_end":
        return f"[end] winners: {', '.join(ev['winner_names'])} ({ev['reason']})"
    return None


def render_history(game: NomicGame, viewer: int, max_lines: int = 400) -> str:
    lines = [s for ev in game.state.events if (s := render_event(game, ev, viewer))]
    if len(lines) > max_lines:
        lines = ["... (earlier events omitted) ..."] + lines[-max_lines:]
    return "\n".join(lines) if lines else "(nothing has happened yet)"


def render_own_notes(notes: list[str], max_notes: int = 4) -> str:
    if not notes:
        return ""
    return "YOUR PLANS FROM EARLIER DECISIONS (other players do not see these):\n" + "\n".join(f"- {safe_text(x)}" for x in notes[-max_notes:])


# --------------------------------------------------------------- instructions
PROPOSAL_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "title": "<short title>",
  "summary": "<plain-language description shown to all players>",
  "effects": [ {"op": "...", ...} ],
  "public_message": "<optional, shown to all players>",
  "direct_messages": { "<player name>": "<message delivered to that player>", ... }
}"""

DISCUSS_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "public_message": "<optional, shown to all players>",
  "direct_messages": { "<player name>": "<message delivered to that player>", ... }
}"""

VOTE_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "vote": "yes" | "no",
  "public_message": "<optional, shown to all players>"
}"""


def proposal_instructions(game: NomicGame, player: int, stage: str, current: dict[str, Any] | None = None) -> str:
    if stage == "initial":
        what = (
            f"DECISION: YOUR PROPOSAL. It is your turn to propose a rule change with 1-{MAX_EFFECTS} effects. "
            "After you propose, the other players reply, then you submit a final version, then everyone votes. "
            "An empty effects list with an empty title and summary passes your turn."
        )
    else:
        assert current is not None
        what = (
            f'DECISION: FINAL VERSION of your proposal "{safe_text(current.get("title", ""))}" (effects: {render_effects(current["effects"])}). '
            "You have seen the replies. Repeat the effects unchanged to keep it, change them to revise it, or give an empty effects list (and empty title and summary) to withdraw it. "
            "This is the version everyone votes on."
        )
    return f"{what}\n\nAnswer with JSON:\n{PROPOSAL_SCHEMA}"


def discuss_instructions(game: NomicGame, player: int, proposer: int, proposal: dict[str, Any]) -> str:
    kind = "constitutional" if proposal.get("constitutional") else "ordinary"
    return (
        f'DECISION: REPLY to {game.player(proposer).name}\'s proposal "{safe_text(proposal.get("title", ""))}" ({kind}; effects: {render_effects(proposal["effects"])}). '
        f"Reply publicly and/or with direct messages before {game.player(proposer).name} submits the final version and everyone votes.\n\n"
        f"Answer with JSON:\n{DISCUSS_SCHEMA}"
    )


def vote_instructions(game: NomicGame, player: int, proposer: int, proposal: dict[str, Any]) -> str:
    cons = proposal.get("constitutional")
    need = game.needed_weight(bool(cons))
    return (
        f'DECISION: VOTE on {game.player(proposer).name}\'s FINAL proposal "{safe_text(proposal.get("title", ""))}" '
        f"({'constitutional' if cons else 'ordinary'}: passes with YES weight >= {need} of {game.total_weight()}"
        + (f" and YES from every veto holder" if any(p.veto for p in game.players) else "")
        + f"). Effects if it passes: {render_effects(proposal['effects'])}. Your vote weight is {game.player(player).weight}. "
        "All players vote at the same time.\n\n"
        f"Answer with JSON:\n{VOTE_SCHEMA}"
    )
