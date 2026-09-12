"""Decision schemas exchanged between the runner and agents (LLM or bot)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class SendItem(BaseModel):
    scholar_id: str
    to_palace: str = Field(description="name (colour) of the palace owner")
    message_to_owner: str = Field(default="", description="optional message delivered only to that palace owner")


class SendDecision(BaseModel):
    plan: str = Field(default="", description="your strategy for this decision; other players do not see it")
    public_message: str = ""
    sends: list[SendItem] = Field(default_factory=list)


class OfferDecision(BaseModel):
    plan: str = ""
    bribes: dict[str, int] = Field(description="scholar_id -> bribe in ducats")
    public_message: str = ""
    message_to_owner: str = Field(default="", description="optional message delivered only to the palace owner")


class OwnerReply(BaseModel):
    plan: str = ""
    public_message: str = ""
    direct_messages: dict[str, str] = Field(default_factory=dict, description="player name -> message delivered only to that player")


class Placement(BaseModel):
    scholar_id: str
    area: int


class HireDecision(BaseModel):
    plan: str = ""
    placements: list[Placement] = Field(default_factory=list)
    public_message: str = ""
