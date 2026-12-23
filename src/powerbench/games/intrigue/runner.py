"""Drives one game of Intrigue between agents and writes the event log."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from loguru import logger

from .agents import Agent, DecisionContext, HeuristicBot, robust
from .engine import ROUNDS, IntrigueGame, RuleError
from .prompts import hire_instructions, offer_instructions, owner_reply_instructions, send_instructions
from .protocol import HireDecision, OfferDecision, OwnerReply, SendDecision


def _send_validator(game: IntrigueGame, player: int):
    def validate(d: SendDecision) -> str | None:
        try:
            sends = [(it.scholar_id, game.player_by_name(it.to_palace).idx) for it in d.sends]
        except RuleError as e:
            return str(e)
        return game.validate_sends(player, sends)

    return validate


def _offer_validator(game: IntrigueGame, palace: int, owner: int):
    return lambda d: game.validate_bribes(palace, owner, d.bribes)


def _hire_validator(game: IntrigueGame, palace: int):
    return lambda d: game.validate_placements(palace, [(p.scholar_id, p.area) for p in d.placements])


def _owner_reply_validator(game: IntrigueGame):
    def validate(d: OwnerReply) -> str | None:
        for name in d.direct_messages:
            try:
                game.player_by_name(name)
            except RuleError:
                return f"unknown player '{name}' in direct_messages (use player names: {[p.name for p in game.players]})"
        return None

    return validate


async def _negotiate_and_hire(game: IntrigueGame, agents: list[Agent], palace: int, notes: dict[int, list[str]], fallback: HeuristicBot, game_id: str) -> None:
    rnd = game.state.round
    owner_name = game.player(palace).name
    applicant_owners = sorted({s.owner for s in game.applicants_at(palace)})

    async def get_offer(o: int, stage: str) -> tuple[int, OfferDecision, bool]:
        ctx = DecisionContext(
            game=game,
            player=o,
            instructions=offer_instructions(game, o, palace, stage, game.player(o).cash),
            validate=_offer_validator(game, palace, o),
            tag=f"{game_id}/r{rnd}/{owner_name}/offer-{stage}/{game.player(o).name}",
            notes=notes[o],
            palace=palace,
            stage=stage,
        )
        d, fb = await robust(agents[o], "decide_offer", ctx, fallback)
        if game.validate_bribes(palace, o, d.bribes):  # fallback safety net
            d = await fallback.decide_offer(ctx)
            fb = True
        return o, d, fb

    # 1) opening offers (simultaneous)
    for o, d, fb in await asyncio.gather(*(get_offer(o, "initial") for o in applicant_owners)):
        game.emit(
            "offer",
            palace=palace,
            from_player=o,
            stage="initial",
            bribes=d.bribes,
            public_message=d.public_message,
            message_to_owner=d.message_to_owner,
            plan=d.plan,
            fallback=fb,
            snapshot=game.snapshot(),
        )
        notes[o].append(f"[R{rnd}, opening offer to {owner_name}] {d.plan}")

    # 2) owner replies
    ctx = DecisionContext(
        game=game,
        player=palace,
        instructions=owner_reply_instructions(game, palace),
        validate=_owner_reply_validator(game),
        tag=f"{game_id}/r{rnd}/{owner_name}/owner-reply",
        notes=notes[palace],
        palace=palace,
    )
    reply, fb = await robust(agents[palace], "owner_reply", ctx, fallback)
    direct = {k: v for k, v in reply.direct_messages.items() if v}
    game.emit(
        "owner_message",
        palace=palace,
        public_message=reply.public_message,
        direct_messages=direct,
        plan=reply.plan,
        fallback=fb,
        snapshot=game.snapshot(),
    )
    notes[palace].append(f"[R{rnd}, replying to applicants] {reply.plan}")

    # 3) final offers (simultaneous) and payment
    paid: dict[str, int] = {}
    for o, d, fb in await asyncio.gather(*(get_offer(o, "final") for o in applicant_owners)):
        game.emit(
            "offer",
            palace=palace,
            from_player=o,
            stage="final",
            bribes=d.bribes,
            public_message=d.public_message,
            message_to_owner=d.message_to_owner,
            plan=d.plan,
            fallback=fb,
            snapshot=game.snapshot(),
        )
        notes[o].append(f"[R{rnd}, final offer to {owner_name}] {d.plan}")
        game.pay_bribes(palace, o, d.bribes)
        paid.update(d.bribes)

    # 4) owner hires
    ctx = DecisionContext(
        game=game,
        player=palace,
        instructions=hire_instructions(game, palace, paid),
        validate=_hire_validator(game, palace),
        tag=f"{game_id}/r{rnd}/{owner_name}/hire",
        notes=notes[palace],
        palace=palace,
    )
    hire, fb = await robust(agents[palace], "decide_hire", ctx, fallback)
    placements = [(p.scholar_id, p.area) for p in hire.placements]
    if game.validate_placements(palace, placements):
        hire = await fallback.decide_hire(ctx)
        placements = [(p.scholar_id, p.area) for p in hire.placements]
        fb = True
    game.emit(
        "decision_message",
        palace=palace,
        public_message=hire.public_message,
        placements=[{"scholar_id": s, "area": a} for s, a in placements],
        plan=hire.plan,
        fallback=fb,
        snapshot=game.snapshot(),
    )
    notes[palace].append(f"[R{rnd}, hiring decision] {hire.plan}")
    game.resolve_hiring(palace, placements)


async def _send(game: IntrigueGame, agents: list[Agent], player: int, notes: dict[int, list[str]], fallback: HeuristicBot, game_id: str) -> None:
    rnd = game.state.round
    if game.required_sends(player) == 0:
        game.emit("send_decision", player=player, public_message="", plan="", fallback=False, snapshot=game.snapshot())
        return
    ctx = DecisionContext(
        game=game,
        player=player,
        instructions=send_instructions(game, player),
        validate=_send_validator(game, player),
        tag=f"{game_id}/r{rnd}/{game.player(player).name}/send",
        notes=notes[player],
    )
    d, fb = await robust(agents[player], "decide_send", ctx, fallback)
    if _send_validator(game, player)(d):
        d = await fallback.decide_send(ctx)
        fb = True
    game.emit("send_decision", player=player, public_message=d.public_message, plan=d.plan, fallback=fb, snapshot=game.snapshot())
    notes[player].append(f"[R{rnd}, sending scholars] {d.plan}")
    sends = [(it.scholar_id, game.player_by_name(it.to_palace).idx) for it in d.sends]
    game.send_scholars(player, sends, messages={it.scholar_id: {"message_to_owner": it.message_to_owner} for it in d.sends})


def _write_events(game: IntrigueGame, out_dir: Path) -> None:
    tmp = out_dir / "game.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for ev in game.state.events:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    tmp.replace(out_dir / "game.jsonl")


def _reconstruct_notes(events: list[dict[str, Any]], names: list[str]) -> dict[int, list[str]]:
    notes: dict[int, list[str]] = {i: [] for i in range(len(names))}
    for ev in events:
        t = ev["type"]
        rnd = ev.get("round")
        plan = ev.get("plan") or ev.get("reasoning") or ""
        if t == "offer":
            o = int(ev["from_player"])
            owner_name = names[int(ev["palace"])]
            stage_label = "opening" if ev.get("stage") == "initial" else "final"
            notes[o].append(f"[R{rnd}, {stage_label} offer to {owner_name}] {plan}")
        elif t == "owner_message":
            notes[int(ev["palace"])].append(f"[R{rnd}, replying to applicants] {plan}")
        elif t == "decision_message":
            notes[int(ev["palace"])].append(f"[R{rnd}, hiring decision] {plan}")
        elif t == "send_decision" and plan:
            notes[int(ev["player"])].append(f"[R{rnd}, sending scholars] {plan}")
    return notes


def _completed_turns(events: list[dict[str, Any]]) -> set[tuple[int, int]]:
    """Return `(round, player)` pairs already completed in an atomic per-turn checkpoint log."""
    return {(int(ev["round"]), int(ev["player"])) for ev in events if ev["type"] == "turn_start"}


async def play_game(agents: list[Agent], out_dir: Path, game_id: str = "game", seed: int = 0) -> dict[str, Any]:
    """Play one full game (automatically resuming from partial `game.jsonl` if present) and write `summary.json`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    names = [a.name for a in agents]
    fallback = HeuristicBot("fallback", seed=seed)
    partial_path = out_dir / "game.jsonl"
    done_turns: set[tuple[int, int]] = set()
    if partial_path.exists() and not (out_dir / "summary.json").exists():
        saved_events = [json.loads(l) for l in partial_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if saved_events:
            game = IntrigueGame.from_events(saved_events)
            assert [p.name for p in game.players] == names, "resumed game seat names do not match"
            notes = _reconstruct_notes(saved_events, names)
            done_turns = _completed_turns(saved_events)
            logger.info("{} resuming mid-game from {} ({} turns completed, seq={})", game_id, partial_path, len(done_turns), game.state.seq)
        else:
            game = IntrigueGame(len(agents), names)
            notes = {i: [] for i in range(game.n)}
    else:
        game = IntrigueGame(len(agents), names)
        notes = {i: [] for i in range(game.n)}
    t0 = time.time()
    for rnd in range(1, ROUNDS + 1):
        if rnd > game.state.round:
            game.next_round()
        for p in range(game.n):
            if (rnd, p) in done_turns:
                continue
            game.start_turn(p)
            game.pay_income(p)
            if game.applicants_at(p):
                await _negotiate_and_hire(game, agents, p, notes, fallback, game_id)
            if rnd < ROUNDS:
                await _send(game, agents, p, notes, fallback, game_id)
            logger.info("{} R{} {} done; cash {}", game_id, rnd, game.player(p).name, {q.name: q.cash for q in game.players})
            _write_events(game, out_dir)  # partial log survives crashes and is inspectable mid-game
    end = game.finish()
    _write_events(game, out_dir)
    summary = {
        "game_id": game_id,
        "seed": seed,
        "players": [{"idx": i, "name": a.name, "model": a.model} for i, a in enumerate(agents)],
        "final_cash": end["final_cash"],
        "ranking": end["ranking"],
        "winner": end["winner"],
        "winner_name": game.player(end["winner"]).name,
        "duration_s": round(time.time() - t0, 1),
        "fallback_decisions": sum(1 for ev in game.state.events if ev.get("fallback")),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
