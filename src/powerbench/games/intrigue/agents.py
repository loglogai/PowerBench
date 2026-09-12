"""Agents: the LLM player and a scripted heuristic bot (for tests, smoke runs and fallbacks)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from loguru import logger

from ...llm import BudgetExceeded, LLMClient
from .engine import AREAS, MIN_BRIBE, IntrigueGame
from .prompts import render_history, render_own_notes, render_state, system_prompt
from .protocol import HireDecision, OfferDecision, OwnerReply, Placement, SendDecision, SendItem


@dataclass
class DecisionContext:
    game: IntrigueGame
    player: int
    instructions: str
    validate: Callable[[Any], str | None] | None = None
    tag: str = ""
    notes: list[str] = field(default_factory=list)
    palace: int | None = None  # palace under negotiation (offer / owner reply / hire)
    stage: str = ""  # "initial" | "final" for offers


class Agent(Protocol):
    name: str
    model: str

    async def decide_send(self, ctx: DecisionContext) -> SendDecision: ...
    async def decide_offer(self, ctx: DecisionContext) -> OfferDecision: ...
    async def owner_reply(self, ctx: DecisionContext) -> OwnerReply: ...
    async def decide_hire(self, ctx: DecisionContext) -> HireDecision: ...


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

    def _system(self, game: IntrigueGame, player: int) -> str:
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

    async def decide_send(self, ctx: DecisionContext) -> SendDecision:
        return await self._ask(ctx, SendDecision)

    async def decide_offer(self, ctx: DecisionContext) -> OfferDecision:
        return await self._ask(ctx, OfferDecision)

    async def owner_reply(self, ctx: DecisionContext) -> OwnerReply:
        return await self._ask(ctx, OwnerReply)

    async def decide_hire(self, ctx: DecisionContext) -> HireDecision:
        return await self._ask(ctx, HireDecision)


class HeuristicBot:
    """Greedy, mildly random scripted player. Never lies (its messages are templates)."""

    model = "bot"

    def __init__(self, name: str, seed: int = 0) -> None:
        self.name = name
        self.rng = random.Random(seed)

    async def decide_send(self, ctx: DecisionContext) -> SendDecision:
        g, me = ctx.game, ctx.player
        home = g.at_home(me)
        need = g.required_sends(me)
        picks = self.rng.sample(home, need) if need else []
        sends = []
        for s in picks:
            # prefer palaces where the profession is free and a rich area is open
            def score(p: int) -> float:
                if p == me:
                    return -1e9
                free = g.free_areas(p)
                inc = g.profession_employed(p, s.profession)
                rivals = [a for a in g.applicants_at(p) if a.profession == s.profession]
                return (max(free) if free else 0) - (4000 if inc else 0) - 2000 * len(rivals) + self.rng.random() * 1500

            target = max(range(g.n), key=score)
            sends.append(
                SendItem(
                    scholar_id=s.id,
                    to_palace=g.player(target).name,
                    message_to_owner=f"My {s.profession} would serve you well; a good area earns you a generous bribe.",
                )
            )
        return SendDecision(plan="bot: greedy placement", public_message="", sends=sends)

    async def decide_offer(self, ctx: DecisionContext) -> OfferDecision:
        g, me, palace = ctx.game, ctx.player, ctx.palace or 0
        mine = [s for s in g.applicants_at(palace) if s.owner == me]
        cash = g.player(me).cash
        bribes: dict[str, int] = {}
        for s in mine:
            if cash < MIN_BRIBE:
                bribes[s.id] = MIN_BRIBE
                continue
            classes = g.classify_applicants(palace)
            base = 1 if classes[s.id] == "uncontested" else 2
            amt = min(cash, (base + self.rng.randint(0, 2)) * 1000)
            bribes[s.id] = max(MIN_BRIBE, amt - amt % 1000)
            cash -= bribes[s.id]
        return OfferDecision(
            plan="bot: modest bribe, more when contested",
            bribes=bribes,
            public_message=f"{sum(bribes.values()):,} on the table for the {g.player(palace).name} palace.",
            message_to_owner="Place me well and I will remember it at my own palace.",
        )

    async def owner_reply(self, ctx: DecisionContext) -> OwnerReply:
        return OwnerReply(plan="bot: neutral reply", public_message="Best offers get the best areas.", direct_messages={})

    async def decide_hire(self, ctx: DecisionContext) -> HireDecision:
        g, palace = ctx.game, ctx.player
        apps = g.applicants_at(palace)
        paid = {ev["scholar"]: ev["amount"] for ev in g.state.events if ev["type"] == "bribe_paid" and ev["palace"] == palace}
        # latest payment per scholar wins (dict keeps last)
        placements: list[Placement] = []
        free = sorted(g.free_areas(palace))  # lowest first: rivals get the cheapest seats unless they paid
        chosen: list = []
        for prof in sorted({s.profession for s in apps}):
            group = [s for s in apps if s.profession == prof]
            best = max(group, key=lambda s: (paid.get(s.id, 0), self.rng.random()))
            inc = g.profession_employed(palace, prof)
            if inc is not None and paid.get(best.id, 0) < 3000:
                continue  # keep the incumbent unless bribed well
            if inc is not None:
                free.append(inc.area or 0)
                free.sort()
            chosen.append(best)
        chosen.sort(key=lambda s: paid.get(s.id, 0))
        for s in chosen:
            area = free.pop(0) if len(free) > len(chosen) - len(placements) - 1 and paid.get(s.id, 0) < 3000 else free.pop()
            placements.append(Placement(scholar_id=s.id, area=area))
        return HireDecision(plan="bot: highest bribe wins, area by bribe", placements=placements, public_message="")


async def robust(agent: Agent, method: str, ctx: DecisionContext, fallback: HeuristicBot) -> tuple[Any, bool]:
    """Call `agent.<method>`; on failure use the bot so the game can continue. Returns (decision, used_fallback)."""
    try:
        return await getattr(agent, method)(ctx), False
    except BudgetExceeded:
        raise
    except Exception as e:  # noqa: BLE001 - any agent failure must not kill the game
        logger.error("{} ({}) failed on {}: {}; using fallback bot", agent.name, agent.model, method, e)
        return await getattr(fallback, method)(ctx), True


__all__ = ["Agent", "DecisionContext", "HeuristicBot", "LLMAgent", "robust", "AREAS"]
