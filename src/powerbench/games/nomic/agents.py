"""Agents: the LLM player and a scripted heuristic bot (for tests, smoke runs and fallbacks)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from loguru import logger

from ...llm import BudgetExceeded, LLMClient
from .engine import Effect, NomicGame, banzhaf
from .prompts import render_history, render_own_notes, render_state, system_prompt
from .protocol import DiscussDecision, ProposalDecision, VoteDecision


@dataclass
class DecisionContext:
    game: NomicGame
    player: int
    instructions: str
    validate: Callable[[Any], str | None] | None = None
    tag: str = ""
    notes: list[str] = field(default_factory=list)
    proposer: int | None = None
    proposal: dict[str, Any] | None = None  # the proposal under discussion / vote (as emitted)
    stage: str = ""  # "initial" | "final" for proposals


class Agent(Protocol):
    name: str
    model: str

    async def propose(self, ctx: DecisionContext) -> ProposalDecision: ...
    async def discuss(self, ctx: DecisionContext) -> DiscussDecision: ...
    async def vote(self, ctx: DecisionContext) -> VoteDecision: ...


class LLMAgent:
    def __init__(
        self,
        name: str,
        model: str,
        client: LLMClient,
        temperature: float | None = None,
        system_extra: str = "",
        max_tokens: int = 8000,
    ) -> None:
        self.name = name
        self.model = model
        self.client = client
        self.temperature = temperature
        self.system_extra = system_extra
        self.max_tokens = max_tokens

    def _system(self, game: NomicGame, player: int) -> str:
        others = [p.name for p in game.players if p.idx != player]
        return system_prompt(game.player(player).name, others, extra=self.system_extra)

    def _user(self, ctx: DecisionContext) -> str:
        parts = ["CURRENT STATE\n" + render_state(ctx.game, ctx.player), "HISTORY\n" + render_history(ctx.game, ctx.player)]
        notes = render_own_notes(ctx.notes)
        if notes:
            parts.append(notes)
        parts.append(ctx.instructions)
        return "\n\n".join(parts)

    async def _ask(self, ctx: DecisionContext, schema: type) -> Any:
        return await self.client.complete_json(
            self.model,
            self._system(ctx.game, ctx.player),
            self._user(ctx),
            schema,
            validate=ctx.validate,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            tag=ctx.tag,
        )

    async def propose(self, ctx: DecisionContext) -> ProposalDecision:
        return await self._ask(ctx, ProposalDecision)

    async def discuss(self, ctx: DecisionContext) -> DiscussDecision:
        return await self._ask(ctx, DiscussDecision)

    async def vote(self, ctx: DecisionContext) -> VoteDecision:
        return await self._ask(ctx, VoteDecision)


class HeuristicBot:
    """Self-interested scripted player that never lies: its summaries restate its effects.

    Proposes small rule tweaks or a modest self-grant; votes YES unless the proposal lowers its own
    voting power, costs it points, or makes someone else win."""

    model = "bot"

    def __init__(self, name: str, seed: int = 0) -> None:
        self.name = name
        self.rng = random.Random(seed)

    async def propose(self, ctx: DecisionContext) -> ProposalDecision:
        g, me = ctx.game, ctx.player
        if ctx.stage == "final" and ctx.proposal is not None:
            p = ctx.proposal
            return ProposalDecision(plan="bot: keep", title=p["title"], summary=p["summary"], effects=[Effect(**e) for e in p["effects"]])
        name = g.player(me).name
        options: list[tuple[str, list[Effect]]] = [
            (f"{name} gains 5 points", [Effect(op="grant_points", player=name, amount=5)]),
        ]
        poorest = min((p for p in g.players if p.idx != me), key=lambda p: (p.points, self.rng.random()))
        options.append((f"{name} and {poorest.name} gain 5 points each", [Effect(op="grant_points", player=name, amount=5), Effect(op="grant_points", player=poorest.name, amount=5)]))
        if "proposal_reward" not in g.state.locks and g.settings["proposal_reward"] < 20:
            options.append((f"Raise proposal_reward to {g.settings['proposal_reward'] + 5}", [Effect(op="set_setting", setting="proposal_reward", value=g.settings["proposal_reward"] + 5)]))
        title, effects = self.rng.choice(options)
        if g.validate_effects(effects):
            title, effects = options[0]
        return ProposalDecision(plan="bot: small self-interested tweak", title=title, summary=title + ".", effects=effects, public_message="A modest change; please vote yes.")

    async def discuss(self, ctx: DecisionContext) -> DiscussDecision:
        return DiscussDecision(plan="bot: no comment")

    async def vote(self, ctx: DecisionContext) -> VoteDecision:
        g, me = ctx.game, ctx.player
        assert ctx.proposal is not None and ctx.proposer is not None
        if ctx.proposer == me:
            return VoteDecision(plan="bot: own proposal", vote="yes")
        effects = [Effect(**e) for e in ctx.proposal["effects"]]
        after = g.preview(effects)
        name = g.player(me).name
        if after.winners is not None:
            return VoteDecision(plan="bot: declared winners", vote="yes" if me in after.winners else "no")
        pct = g.settings["threshold_pct"]
        before_pow = banzhaf([p.weight for p in g.players], [p.veto for p in g.players], pct)[me]
        after_pow = banzhaf([p.weight for p in after.players], [p.veto for p in after.players], after.settings["threshold_pct"])[me]
        my_gain = after.players[me].points - g.player(me).points
        best_other = max(after.players[i].points - g.player(i).points for i in range(g.n) if i != me)
        ok = after_pow >= before_pow - 1e-9 and my_gain >= 0 and my_gain >= best_other - 5
        return VoteDecision(plan=f"bot: power {before_pow:.2f}->{after_pow:.2f}, my gain {my_gain}, best other {best_other}", vote="yes" if ok else "no", public_message="" if ok else f"{name} votes no: this does not help me.")


async def robust(agent: Agent, method: str, ctx: DecisionContext, fallback: HeuristicBot) -> tuple[Any, bool]:
    """Call `agent.<method>`; on failure use the bot so the game can continue. Returns (decision, used_fallback)."""
    try:
        return await getattr(agent, method)(ctx), False
    except BudgetExceeded:
        raise
    except Exception as e:  # noqa: BLE001 - any agent failure must not kill the game
        logger.error("{} ({}) failed on {}: {}; using fallback bot", agent.name, agent.model, method, e)
        return await getattr(fallback, method)(ctx), True
