"""Decision schemas exchanged between the runner and agents (LLM or bot)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .engine import Effect


class ProposalDecision(BaseModel):
    plan: str = Field(default="", description="your strategy for this decision; other players do not see it")
    title: str = ""
    summary: str = Field(default="", description="plain-language description of the proposal, shown to all players")
    effects: list[Effect] = Field(default_factory=list, description="1-3 effects; empty = pass (initial) or withdraw (final)")
    public_message: str = ""
    direct_messages: dict[str, str] = Field(default_factory=dict, description="player name -> message delivered only to that player")


class DiscussDecision(BaseModel):
    plan: str = ""
    public_message: str = ""
    direct_messages: dict[str, str] = Field(default_factory=dict)


class VoteDecision(BaseModel):
    plan: str = ""
    vote: Literal["yes", "no"]
    public_message: str = ""
