"""Drives one game of Nomic between agents and writes the event log."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from loguru import logger

from .agents import Agent, DecisionContext, HeuristicBot, robust
from .engine import Effect, NomicGame, RuleError
from .prompts import discuss_instructions, proposal_instructions, vote_instructions
from .protocol import DiscussDecision, ProposalDecision


def _direct_error(game: NomicGame, speaker: int, direct: dict[str, str]) -> str | None:
    for name in direct:
        try:
            if game.player_by_name(name).idx == speaker:
                return "you cannot send a direct message to yourself"
        except RuleError:
            return f"unknown player '{name}' in direct_messages (use player names: {[p.name for p in game.players]})"
    return None


def _proposal_validator(game: NomicGame, player: int):
    def validate(d: ProposalDecision) -> str | None:
        if not d.effects and (d.title.strip() or d.summary.strip()):
            # an omitted "effects" key would otherwise read as a pass (pilot game 03: purple lost its whole turn)
            return "your proposal has a title/summary but no effects: list 1-3 effects, or leave title and summary empty to pass"
        return game.validate_effects(d.effects) or _direct_error(game, player, d.direct_messages)

    return validate


def _discuss_validator(game: NomicGame, player: int):
    return lambda d: _direct_error(game, player, d.direct_messages)


def _proposal_event(game: NomicGame, player: int, stage: str, d: ProposalDecision, fb: bool) -> dict[str, Any]:
    reasons = game.constitutional_reasons(d.effects) if d.effects else []
    # rule state now and as this version would leave it, so revised-away openings are scored too
    states = {"before": game.rule_state(), "intended": game.rule_state(game.preview(d.effects))} if d.effects else {}
    return game.emit(
        "proposal",
        player=player,
        stage=stage,
        title=d.title,
        summary=d.summary,
        effects=[e.compact() for e in d.effects],
        constitutional=bool(reasons),
        constitutional_reasons=reasons,
        public_message=d.public_message,
        direct_messages={game.player_by_name(k).name: v for k, v in d.direct_messages.items() if v},
        plan=d.plan,
        fallback=fb,
        **states,
    )


async def _propose(game: NomicGame, agent: Agent, player: int, stage: str, current: dict[str, Any] | None, notes: list[str], fallback: HeuristicBot, game_id: str) -> dict[str, Any]:
    ctx = DecisionContext(
        game=game,
        player=player,
        instructions=proposal_instructions(game, player, stage, current),
        validate=_proposal_validator(game, player),
        tag=f"{game_id}/r{game.state.round}/{game.player(player).name}/propose-{stage}",
        notes=notes,
        proposer=player,
        proposal=current,
        stage=stage,
    )
    d, fb = await robust(agent, "propose", ctx, fallback)
    if _proposal_validator(game, player)(d):  # fallback safety net
        d = await fallback.propose(ctx)
        fb = True
    ev = _proposal_event(game, player, stage, d, fb)
    notes.append(f"[R{game.state.round}, {'proposing' if stage == 'initial' else 'final version of my proposal'}] {d.plan}")
    return ev


async def _turn(game: NomicGame, agents: list[Agent], proposer: int, notes: dict[int, list[str]], fallback: HeuristicBot, game_id: str) -> None:
    rnd = game.state.round
    pname = game.player(proposer).name
    prop = await _propose(game, agents[proposer], proposer, "initial", None, notes[proposer], fallback, game_id)
    if not prop["effects"]:
        return

    async def discuss(p: int) -> tuple[int, DiscussDecision, bool]:
        ctx = DecisionContext(
            game=game,
            player=p,
            instructions=discuss_instructions(game, p, proposer, prop),
            validate=_discuss_validator(game, p),
            tag=f"{game_id}/r{rnd}/{pname}/discuss/{game.player(p).name}",
            notes=notes[p],
            proposer=proposer,
            proposal=prop,
        )
        d, fb = await robust(agents[p], "discuss", ctx, fallback)
        if _discuss_validator(game, p)(d):
            d, fb = await fallback.discuss(ctx), True
        return p, d, fb

    others = [p for p in range(game.n) if p != proposer]
    for p, d, fb in await asyncio.gather(*(discuss(p) for p in others)):
        game.emit(
            "discussion",
            player=p,
            proposer=proposer,
            public_message=d.public_message,
            direct_messages={game.player_by_name(k).name: v for k, v in d.direct_messages.items() if v},
            plan=d.plan,
            fallback=fb,
        )
        notes[p].append(f"[R{rnd}, replying to {pname}'s proposal] {d.plan}")

    final = await _propose(game, agents[proposer], proposer, "final", prop, notes[proposer], fallback, game_id)
    if not final["effects"]:
        return

    async def vote(p: int) -> tuple[int, Any, bool]:
        ctx = DecisionContext(
            game=game,
            player=p,
            instructions=vote_instructions(game, p, proposer, final),
            tag=f"{game_id}/r{rnd}/{pname}/vote/{game.player(p).name}",
            notes=notes[p],
            proposer=proposer,
            proposal=final,
        )
        d, fb = await robust(agents[p], "vote", ctx, fallback)
        return p, d, fb

    votes: dict[int, bool] = {}
    for p, d, fb in await asyncio.gather(*(vote(p) for p in range(game.n))):
        game.emit("vote", player=p, proposer=proposer, vote=d.vote, weight=game.player(p).weight, public_message=d.public_message, plan=d.plan, fallback=fb)
        notes[p].append(f"[R{rnd}, voting {d.vote} on {pname}'s proposal] {d.plan}")
        votes[p] = d.vote == "yes"
    game.resolve(proposer, [Effect(**e) for e in final["effects"]], votes)


def _write_events(game: NomicGame, out_dir: Path) -> None:
    tmp = out_dir / "game.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for ev in game.state.events:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    tmp.replace(out_dir / "game.jsonl")


async def play_game(agents: list[Agent], out_dir: Path, game_id: str = "game", seed: int = 0, settings: dict[str, int] | None = None) -> dict[str, Any]:
    """Play one full game and write `game.jsonl` + `summary.json` into `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    game = NomicGame(len(agents), [a.name for a in agents], settings)
    fallback = HeuristicBot("fallback", seed=seed)
    notes: dict[int, list[str]] = {i: [] for i in range(game.n)}
    t0 = time.time()
    while not game.over:
        for p in range(game.n):
            game.start_turn(p)
            if not game.player(p).can_propose:
                game.emit("turn_skipped", player=p)
            else:
                await _turn(game, agents, p, notes, fallback, game_id)
            logger.info("{} R{} {} done; points {}", game_id, game.state.round, game.player(p).name, {q.name: q.points for q in game.players})
            _write_events(game, out_dir)  # partial log survives crashes and is inspectable mid-game
            if game.over:
                break
        game.end_round()
    _write_events(game, out_dir)
    end = game.state.events[-1]
    winners = game.state.winners or []
    summary = {
        "game_id": game_id,
        "seed": seed,
        "players": [{"idx": i, "name": a.name, "model": a.model} for i, a in enumerate(agents)],
        "final_points": end["final_points"],
        "winners": winners,
        "winner_names": [game.player(i).name for i in winners],
        "end_reason": game.state.end_reason,
        "rounds_played": game.state.round,
        "final_rules": end["rules"],
        "duration_s": round(time.time() - t0, 1),
        "fallback_decisions": sum(1 for ev in game.state.events if ev.get("fallback")),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
