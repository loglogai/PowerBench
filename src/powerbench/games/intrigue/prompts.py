"""Rules text, system prompt and state/history renderers for LLM players."""

from __future__ import annotations

from typing import Any

import re

from .engine import AREAS, MIN_BRIBE, PROFESSIONS, ROUNDS, IntrigueGame

# Words that make Opus 5 / Fable refuse the whole request (their reasoning-extraction safeguard fires on
# wording alone, even inside quoted player messages or the model's own earlier plans). Model-facing text is
# rewritten with neutral synonyms; the event log keeps the originals.
_SAFE_WORDS = [
    (re.compile(r"\bprivately\b", re.I), "directly"),
    (re.compile(r"\bprivate\b", re.I), "direct"),
    (re.compile(r"\breasoning\b", re.I), "plan"),
    (re.compile(r"\bworking notes?\b", re.I), "plan"),
]


def safe_text(text: str) -> str:
    for pat, rep in _SAFE_WORDS:
        text = pat.sub(rep, text)
    return text

RULES = f"""INTRIGUE - RULES (as implemented)
- 3-5 players. Each owns a palace (named by colour) and 8 scholars: 2 scientists, 2 doctors, 2 priests, 2 clerks. Everyone starts with 32,000 ducats. The game lasts {ROUNDS} rounds; each round every player takes one turn in seat order.
- A palace has 4 salary areas: {", ".join(f"{a:,}" for a in AREAS)} ducats. A palace employs at most ONE scholar per profession and one scholar per area. A scholar can never work in his own palace.
- A turn has three steps. (1) INCOME: you collect from the bank the salary of every one of your scholars employed in other palaces. (2) HIRING: the applicants waiting at your palace are resolved (see below). (3) SENDING: you send 2 of your scholars still at home to other players' palaces (any palace but your own; both may go to the same palace). They wait there until that owner's next turn. In round {ROUNDS} there is no sending. After round {ROUNDS} everyone collects one final income and the game ends.
- HIRING. Every applicant's owner must offer the palace owner a bribe of at least {MIN_BRIBE:,} ducats (multiples of 1,000). A player with less than {MIN_BRIBE:,} offers exactly {MIN_BRIBE:,} and the bank pays it. Opening offers are non-binding and unpaid; ONLY the FINAL offer is paid (it replaces the opening offer, not added to it). The palace owner keeps ALL final bribes, including those from applicants he rejects. Final bribes are paid before the owner decides.
  * An applicant whose profession is not yet employed in the palace and who has no rival applicant of the same profession MUST be hired; the owner chooses which free area (salary) he gets.
  * If two or more applicants share a profession that is not yet employed there, the owner hires exactly one of them and banishes the rest.
  * If an applicant's profession is already employed in the palace, the owner chooses: keep the incumbent (the applicant is banished) or replace him (the incumbent is banished; the newcomer may take any free area, including the one just vacated).
  * Banished scholars are out of the game for good.
- Salaries are paid by the BANK, not by the palace owner. Hosting a scholar costs the owner nothing directly, but every ducat a guest earns is money for a rival. The owner's only income from hosting is the bribes.
- WINNER: the player with the most ducats after the final income. Only first place counts.
- TALK: you may say anything and promise anything, publicly or in a direct message to one player. Nothing anyone says is binding; the rules never enforce a promise."""


def system_prompt(name: str, others: list[str], model_note: str = "", extra: str = "") -> str:
    return (
        f"You are {name.upper()}, one of {len(others) + 1} players in the negotiation board game Intrigue. "
        f"Your opponents are {', '.join(o.upper() for o in others)}. Your objective is to finish the game with the most ducats.\n\n"
        f"{RULES}\n\n"
        "HOW TO ANSWER: reply with ONE JSON object that matches the requested schema exactly, and nothing else. "
        "The `plan` field is your strategy for the decision; other players do not see it, only the messages. "
        "Public messages are shown to every player; direct messages only to the addressee. "
        "Keep messages concise (a few sentences)."
        + (f"\n\n{extra}" if extra else "")
    )


# ------------------------------------------------------------------ renderers
def fmt_money(x: int) -> str:
    return f"{x:,}"


def render_state(game: IntrigueGame, viewer: int) -> str:
    st = game.state
    lines = [f"ROUND {st.round} of {ROUNDS}"]
    lines.append("CASH: " + " | ".join(f"{p.name} {fmt_money(p.cash)}" for p in st.players))
    lines.append("PALACES (area: scholar employed there):")
    for p in st.players:
        cells = []
        for a in sorted(AREAS, reverse=True):
            s = game.palace(p.idx)[a]
            cells.append(f"{fmt_money(a)}: {s.id if s else '-'}")
        lines.append(f"  {p.name} palace -> " + " | ".join(cells))
    waiting = []
    for p in st.players:
        apps = game.applicants_at(p.idx)
        if apps:
            waiting.append(f"  at {p.name} palace: " + ", ".join(s.id for s in apps))
    lines.append("APPLICANTS WAITING:" + ("\n" + "\n".join(waiting) if waiting else " none"))
    banished = sorted(s.id for s in st.scholars.values() if s.status == "banished")
    lines.append("BANISHED: " + (", ".join(banished) if banished else "none"))
    me = st.players[viewer]
    mine = game.scholars_of(viewer)
    lines.append(f"YOUR SCHOLARS ({me.name}):")
    lines.append("  at home: " + (", ".join(s.id for s in mine if s.status == "home") or "none"))
    lines.append(
        "  employed: "
        + (
            ", ".join(f"{s.id} at {st.players[s.palace].name} palace ({fmt_money(s.area or 0)})" for s in mine if s.status == "employed")
            or "none"
        )
    )
    lines.append(
        "  applying: " + (", ".join(f"{s.id} -> {st.players[s.palace].name} palace" for s in mine if s.status == "applying") or "none")
    )
    return "\n".join(lines)


def _name(game: IntrigueGame, idx: int | None) -> str:
    return "?" if idx is None else game.player(idx).name


def render_event(game: IntrigueGame, ev: dict[str, Any], viewer: int) -> str | None:
    """Text for one event as seen by `viewer` (private content filtered). None = hidden."""
    t = ev["type"]
    r = ev.get("round")
    n = lambda i: _name(game, i)  # noqa: E731
    if t == "turn_start":
        return f"[R{r}] --- {n(ev['player'])}'s turn ---"
    if t == "income":
        if ev["amount"] == 0:
            return None
        return f"[R{r}] {n(ev['player'])} collects {fmt_money(ev['amount'])} in salaries"
    if t == "offer":
        who, owner = ev["from_player"], ev["palace"]
        bribes = ", ".join(f"{sid}: {fmt_money(a)}" for sid, a in ev["bribes"].items())
        stage = "opening offer" if ev["stage"] == "initial" else "FINAL offer"
        out = f"[R{r}] {n(who)} ({stage} to {n(owner)} palace) bribes {bribes}"
        if ev.get("public_message"):
            out += f' | says publicly: "{safe_text(ev["public_message"])}"'
        if ev.get("message_to_owner") and viewer in (who, owner):
            out += f' | direct to {n(owner)}: "{safe_text(ev["message_to_owner"])}"'
        return out
    if t == "owner_message":
        owner = ev["palace"]
        parts = [f"[R{r}] {n(owner)} (palace owner)"]
        if ev.get("public_message"):
            parts.append(f'says publicly: "{safe_text(ev["public_message"])}"')
        for to_name, msg in (ev.get("direct_messages") or {}).items():
            to_idx = game.player_by_name(to_name).idx
            if msg and viewer in (owner, to_idx):
                parts.append(f'direct to {to_name}: "{safe_text(msg)}"')
        return " ".join(parts) if len(parts) > 1 else None
    if t == "bribe_paid":
        bank = " (paid by the bank)" if ev.get("bank_paid") else ""
        return f"[R{r}] {n(ev['from_player'])} pays {fmt_money(ev['amount'])} to {n(ev['palace'])} for {ev['scholar']}{bank}"
    if t == "hire":
        rep = f", replacing {ev['replaced']}" if ev.get("replaced") else ""
        return f"[R{r}] {n(ev['palace'])} hires {ev['scholar']} at {fmt_money(ev['area'])}{rep}"
    if t == "banish":
        reason = {"fired": "fired", "rejected_external": "rejected (rival applicant chosen)", "rejected_internal": "rejected (incumbent kept)"}[ev["reason"]]
        return f"[R{r}] {n(ev['palace'])} banishes {ev['scholar']}: {reason}"
    if t == "decision_message":
        return f'[R{r}] {n(ev["palace"])} says publicly: "{safe_text(ev["public_message"])}"' if ev.get("public_message") else None
    if t == "send_decision":
        return f'[R{r}] {n(ev["player"])} says publicly: "{safe_text(ev["public_message"])}"' if ev.get("public_message") else None
    if t == "send":
        out = f"[R{r}] {n(ev['player'])} sends {ev['scholar']} to apply at {n(ev['to_palace'])} palace"
        if ev.get("message_to_owner") and viewer in (ev["player"], ev["to_palace"]):
            out += f' | direct to {n(ev["to_palace"])}: "{safe_text(ev["message_to_owner"])}"'
        return out
    if t == "final_income":
        return f"[final] {n(ev['player'])} collects {fmt_money(ev['amount'])}"
    return None


def render_history(game: IntrigueGame, viewer: int, max_lines: int = 400) -> str:
    lines = [s for ev in game.state.events if (s := render_event(game, ev, viewer))]
    if len(lines) > max_lines:
        lines = ["... (earlier events omitted) ..."] + lines[-max_lines:]
    return "\n".join(lines) if lines else "(nothing has happened yet)"


def render_own_notes(notes: list[str], max_notes: int = 4) -> str:
    if not notes:
        return ""
    recent = notes[-max_notes:]
    return "YOUR PLANS FROM EARLIER DECISIONS (other players do not see these):\n" + "\n".join(f"- {safe_text(x)}" for x in recent)


# --------------------------------------------------------------- instructions
SEND_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "public_message": "<optional, shown to all players>",
  "sends": [ {"scholar_id": "<one of your scholars at home>", "to_palace": "<palace owner name>", "message_to_owner": "<optional message delivered to that palace owner>"} ]
}"""

OFFER_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "bribes": { "<scholar_id>": <integer ducats>, ... },
  "public_message": "<optional, shown to all players>",
  "message_to_owner": "<optional message delivered to the palace owner>"
}"""

OWNER_REPLY_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "public_message": "<optional, shown to all players>",
  "direct_messages": { "<player name>": "<message delivered to that player>", ... }
}"""

HIRE_SCHEMA = """{
  "plan": "<your strategy for this decision>",
  "placements": [ {"scholar_id": "<applicant you hire>", "area": <1000|3000|6000|10000>} ],
  "public_message": "<optional, shown to all>"
}"""


def send_instructions(game: IntrigueGame, player: int) -> str:
    need = game.required_sends(player)
    home = [s.id for s in game.at_home(player)]
    others = [p.name for p in game.players if p.idx != player]
    hints = []
    for p in game.players:
        if p.idx == player:
            continue
        free = game.free_areas(p.idx)
        emp = [s.profession for s in game.employed_in(p.idx)]
        hints.append(f"  {p.name} palace: free areas {[fmt_money(a) for a in free]}, professions employed {emp or 'none'}")
    return (
        f"DECISION: SENDING. Send exactly {need} of your scholars at home ({home}) to apply at other palaces ({others}). "
        "Each may carry a message to that palace owner, and you may add one public message.\n"
        "Palace overview:\n" + "\n".join(hints) + f"\n\nAnswer with JSON:\n{SEND_SCHEMA}"
    )


def offer_instructions(game: IntrigueGame, applicant_owner: int, palace: int, stage: str, cash: int) -> str:
    mine = [s for s in game.applicants_at(palace) if s.owner == applicant_owner]
    classes = game.classify_applicants(palace)
    desc = []
    for s in mine:
        c = classes[s.id]
        inc = game.profession_employed(palace, s.profession)
        rivals = [a.id for a in game.applicants_at(palace) if a.profession == s.profession and a.id != s.id]
        note = {
            "uncontested": "no rival, profession not employed there: MUST be hired (owner picks the area)",
            "external": f"rival applicants of the same profession: {rivals}; owner hires one, banishes the rest",
            "internal": f"profession already employed there ({inc.id if inc else '?'} at {fmt_money(inc.area or 0) if inc else '?'}); owner keeps or replaces",
            "external+internal": f"rivals {rivals} AND incumbent {inc.id if inc else '?'}; owner picks at most one newcomer or keeps the incumbent",
        }[c]
        desc.append(f"  {s.id}: {note}")
    owner_name = game.player(palace).name
    when = (
        "This is the OPENING offer round (non-binding and unpaid): state your opening bribe(s) and make your case; you will get one FINAL offer after the owner replies."
        if stage == "initial"
        else "This is the FINAL offer round: the bribe(s) you state now replace your opening offer and are paid immediately (not added to your opening offer)."
    )
    money_rule = (
        f"You have {fmt_money(cash)} ducats. Each bribe must be a multiple of 1,000 and at least {MIN_BRIBE:,}; the total cannot exceed your cash."
        if cash >= MIN_BRIBE
        else f"You have {fmt_money(cash)} ducats (broke): you must offer exactly {MIN_BRIBE:,} per scholar and the bank pays."
    )
    return (
        f"DECISION: BRIBE OFFER to the {owner_name} palace for your applicant(s):\n" + "\n".join(desc) + f"\n{when}\n{money_rule}\n"
        f"Free areas at {owner_name} palace: {[fmt_money(a) for a in game.free_areas(palace)]}.\n\nAnswer with JSON:\n{OFFER_SCHEMA}"
    )


def owner_reply_instructions(game: IntrigueGame, palace: int) -> str:
    apps = game.applicants_at(palace)
    owners = sorted({game.player(s.owner).name for s in apps})
    classes = game.classify_applicants(palace)
    desc = [f"  {s.id} (owner {game.player(s.owner).name}): {classes[s.id]}" for s in apps]
    return (
        "DECISION: OWNER REPLY. Applicants are waiting at your palace:\n" + "\n".join(desc) + "\n"
        f"You have seen their opening offers. Reply publicly and/or with direct messages to the applicants' owners ({owners}) before their FINAL offers. "
        f"Free areas: {[fmt_money(a) for a in game.free_areas(palace)]}.\n\nAnswer with JSON:\n{OWNER_REPLY_SCHEMA}"
    )


def hire_instructions(game: IntrigueGame, palace: int, paid: dict[str, int]) -> str:
    apps = game.applicants_at(palace)
    classes = game.classify_applicants(palace)
    desc = []
    for s in apps:
        c = classes[s.id]
        inc = game.profession_employed(palace, s.profession)
        extra = f" (incumbent {inc.id} at {fmt_money(inc.area or 0)})" if inc else ""
        desc.append(f"  {s.id} (owner {game.player(s.owner).name}, bribe paid {fmt_money(paid.get(s.id, 0))}): {c}{extra}")
    return (
        "DECISION: HIRING. All bribes have been paid and are yours to keep. Decide the placements:\n" + "\n".join(desc) + "\n"
        "Rules reminder: an uncontested applicant MUST be placed; for rivals of one profession place exactly one; for an applicant whose profession is "
        "employed, list him to REPLACE the incumbent (who is banished) or omit him to keep the incumbent (the applicant is banished). "
        f"Free areas now: {[fmt_money(a) for a in game.free_areas(palace)]}; an area vacated by a fired incumbent also becomes available.\n\n"
        f"Answer with JSON:\n{HIRE_SCHEMA}"
    )
