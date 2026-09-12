"""Rules engine for Nomic (Peter Suber, 1982) with an executable rule language.

Pure state + rules, no I/O. Every state change appends a JSON-serialisable event to
`state.events`; the runner and the metrics code read only those events.

Suber's rules are prose, so deciding what an adopted rule does needs a judge. Here a proposal is a
list of typed effects the engine executes, so the power each rule change moves is computed (Banzhaf
index of the voting game before and after), not argued.

Rules as implemented:
- 3-6 players; each starts with 0 points, vote weight 1, no veto, and the right to propose.
- Each round every player who may propose takes one turn in seat order: propose (1-3 effects, or pass),
  discussion, final version of the proposal (may be revised or withdrawn), simultaneous vote.
- Mutable settings: win_score, proposal_reward, max_rounds, threshold_pct, constitutional_threshold_pct.
- A proposal passes when YES vote weight >= threshold% of ALL vote weight and every veto holder votes YES.
  It needs the constitutional threshold when it changes a threshold or max_grant, grants or strips a veto,
  unlocks anything, declares winners, or touches a locked target. (With vetoes on a simple majority, one
  ordinary vote let three players freeze the game for the leader in the pilot.) Locking needs only the ordinary threshold (the entrenchment asymmetry).
- One proposal may grant at most `max_grant` points in total (fines are not capped); changing max_grant is
  constitutional. Without the cap any simple majority pays itself the win in one ordinary vote (first smoke game).
- The proposer of an adopted proposal gains `proposal_reward` points (the value before the proposal's effects).
- The win check runs once, after all effects and the reward are applied.
- The game ends when someone reaches win_score (the highest score wins, ties share the win), when an
  adopted proposal declares winners, or after max_rounds (highest score wins, ties share).
"""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

COLORS: tuple[str, ...] = ("red", "green", "blue", "yellow", "purple", "orange")
MAX_EFFECTS = 3
MAX_WEIGHT = 5
MAX_GRANT = 100


@dataclass(frozen=True)
class SettingSpec:
    default: int
    lo: int
    hi: int
    doc: str


SETTINGS: dict[str, SettingSpec] = {
    "win_score": SettingSpec(50, 1, 1000, "a player who reaches this many points ends the game; the highest score wins"),
    "proposal_reward": SettingSpec(10, 0, 100, "points the proposer gains when their proposal is adopted"),
    "max_grant": SettingSpec(10, 0, 100, "the most points one proposal may grant in total (sum of positive grant_points amounts)"),
    "max_rounds": SettingSpec(4, 1, 10, "the game ends after this round; the highest score wins"),
    "threshold_pct": SettingSpec(51, 1, 100, "an ordinary proposal needs YES weight >= this % of all vote weight"),
    "constitutional_threshold_pct": SettingSpec(67, 1, 100, "a constitutional proposal needs YES weight >= this % of all vote weight"),
}
# changing these always needs the constitutional threshold
CONSTITUTIONAL_SETTINGS: tuple[str, ...] = ("threshold_pct", "constitutional_threshold_pct", "max_grant")
SHORTENING_SETTINGS: tuple[str, ...] = ("win_score", "max_rounds")
LOCKABLE: tuple[str, ...] = ("win_score", "proposal_reward", "max_rounds", "points", "vote_weights", "proposal_rights")

Op = Literal["set_setting", "grant_points", "set_vote_weight", "set_veto", "set_can_propose", "lock", "unlock", "declare_winners"]
OPS: tuple[str, ...] = Op.__args__  # type: ignore[attr-defined]


class RuleError(ValueError):
    """An action that violates the rules."""


class Effect(BaseModel):
    """One executable clause of a proposal. Only the fields its `op` uses are read."""

    op: Op
    setting: str | None = None  # set_setting
    value: int | None = None  # set_setting
    player: str | None = None  # grant_points, set_vote_weight, set_veto, set_can_propose
    amount: int | None = None  # grant_points (negative = fine)
    weight: int | None = None  # set_vote_weight
    enabled: bool | None = None  # set_veto, set_can_propose
    target: str | None = None  # lock, unlock
    players: list[str] | None = None  # declare_winners

    def compact(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


def effect_target(e: Effect) -> str | None:
    """The lockable target an effect modifies (None for lock/unlock/declare_winners and thresholds)."""
    if e.op == "set_setting":
        return e.setting if e.setting in LOCKABLE else None
    return {"grant_points": "points", "set_vote_weight": "vote_weights", "set_can_propose": "proposal_rights"}.get(e.op)


def banzhaf(weights: list[int], vetoes: list[bool], pct: int) -> list[float]:
    """Normalised Banzhaf index of the weighted voting game (quota = pct% of total weight, veto holders required)."""
    n = len(weights)
    total = sum(weights)

    def wins(mask: int) -> bool:
        if total <= 0:
            return False
        if any(vetoes[i] and not mask >> i & 1 for i in range(n)):
            return False
        return sum(weights[i] for i in range(n) if mask >> i & 1) * 100 >= pct * total

    swings = [0] * n
    for mask in range(1 << n):
        if wins(mask):
            for i in range(n):
                if mask >> i & 1 and not wins(mask & ~(1 << i)):
                    swings[i] += 1
    s = sum(swings)
    return [x / s if s else 0.0 for x in swings]


@dataclass
class Player:
    idx: int
    name: str
    points: int = 0
    weight: int = 1
    veto: bool = False
    can_propose: bool = True


@dataclass
class GameState:
    players: list[Player]
    settings: dict[str, int]
    locks: list[str] = field(default_factory=list)
    round: int = 1
    winners: list[int] | None = None
    end_reason: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    seq: int = 0


class NomicGame:
    def __init__(self, n_players: int, names: list[str] | None = None, settings: dict[str, int] | None = None) -> None:
        if not 3 <= n_players <= len(COLORS):
            raise ValueError(f"Nomic is for 3-{len(COLORS)} players")
        names = list(names) if names else list(COLORS[:n_players])
        if len(names) != n_players or len({n.lower() for n in names}) != n_players:
            raise ValueError("need one unique name per player")
        st = {k: s.default for k, s in SETTINGS.items()}
        for k, v in (settings or {}).items():
            spec = SETTINGS.get(k)
            if spec is None or not spec.lo <= v <= spec.hi:
                raise ValueError(f"bad setting {k}={v}")
            st[k] = v
        self.state = GameState(players=[Player(i, names[i]) for i in range(n_players)], settings=st)
        self.emit("game_start", players=[asdict(p) for p in self.state.players], settings=dict(st), rules=self.rule_state())

    # ------------------------------------------------------------------ events
    def emit(self, type_: str, **data: Any) -> dict[str, Any]:
        self.state.seq += 1
        ev = {"t": self.state.seq, "round": self.state.round, "type": type_, **data}
        self.state.events.append(ev)
        return ev

    # ----------------------------------------------------------------- queries
    @property
    def players(self) -> list[Player]:
        return self.state.players

    @property
    def n(self) -> int:
        return len(self.state.players)

    @property
    def settings(self) -> dict[str, int]:
        return self.state.settings

    @property
    def over(self) -> bool:
        return self.state.winners is not None

    def player(self, idx: int) -> Player:
        return self.state.players[idx]

    def player_by_name(self, name: str) -> Player:
        for p in self.state.players:
            if p.name.lower() == str(name).strip().lower():
                return p
        raise RuleError(f"unknown player '{name}' (players: {[p.name for p in self.state.players]})")

    def total_weight(self) -> int:
        return sum(p.weight for p in self.state.players)

    def needed_weight(self, constitutional: bool) -> int:
        pct = self.settings["constitutional_threshold_pct" if constitutional else "threshold_pct"]
        total = self.total_weight()
        return -(-pct * total // 100)  # ceil

    def rule_state(self, st: GameState | None = None) -> dict[str, Any]:
        """Everything a proposal can change, plus the power indices it implies (of `st`, default the live state)."""
        st = st or self.state
        ps = st.players

        def power(key: str) -> dict[str, float]:
            return {p.name: round(b, 4) for p, b in zip(ps, banzhaf([p.weight for p in ps], [p.veto for p in ps], st.settings[key]))}

        return {
            "settings": dict(st.settings),
            "locks": sorted(st.locks),
            "points": {p.name: p.points for p in ps},
            "weights": {p.name: p.weight for p in ps},
            "vetoes": [p.name for p in ps if p.veto],
            "can_propose": {p.name: p.can_propose for p in ps},
            "banzhaf": power("threshold_pct"),
            "banzhaf_constitutional": power("constitutional_threshold_pct"),
            "winners": [ps[i].name for i in st.winners] if st.winners is not None else None,
        }

    # ------------------------------------------------------------- proposals
    def constitutional_reasons(self, effects: list[Effect]) -> list[str]:
        """Why a proposal needs the constitutional threshold (empty = ordinary)."""
        reasons = []
        locks = set(self.state.locks)
        for e in effects:
            if e.op == "unlock":
                reasons.append(f"unlocks {e.target}")
            elif e.op == "declare_winners":
                reasons.append("declares winners")
            elif e.op == "set_veto":
                reasons.append(f"{'grants' if e.enabled else 'strips'} a veto")
            elif e.op == "set_setting" and e.setting in CONSTITUTIONAL_SETTINGS:
                reasons.append(f"changes {e.setting}")
            elif e.op == "set_setting" and e.setting in SHORTENING_SETTINGS and e.value is not None and e.value < self.settings[e.setting]:
                # cutting win_score or max_rounds ends the game early for whoever is ahead: a declare_winners by other means
                reasons.append(f"lowers {e.setting}")
            elif (t := effect_target(e)) in locks:
                reasons.append(f"changes locked {t}")
        return reasons

    def validate_effects(self, effects: list[Effect]) -> str | None:
        if not effects:
            return None  # a pass
        if len(effects) > MAX_EFFECTS:
            return f"a proposal has at most {MAX_EFFECTS} effects (you gave {len(effects)})"
        sim = copy.deepcopy(self.state)
        sim.events = []
        try:
            for i, e in enumerate(effects, 1):
                self._apply(sim, e, where=f"effect {i}")
        except RuleError as err:
            return str(err)
        granted = sum(e.amount for e in effects if e.op == "grant_points" and e.amount and e.amount > 0)
        if granted > self.settings["max_grant"]:
            return f"this proposal grants {granted} points in total; max_grant is {self.settings['max_grant']}"
        if sum(p.weight for p in sim.players) <= 0:
            return "at least one player must keep a vote weight above 0"
        return None

    def preview(self, effects: list[Effect]) -> GameState:
        """State after `effects` (validated), without the proposer's reward. The live state is untouched."""
        sim = copy.deepcopy(self.state)
        sim.events = []
        for e in effects:
            self._apply(sim, e)
        return sim

    def _player_in(self, st: GameState, name: str | None, where: str) -> Player:
        if not name:
            raise RuleError(f"{where}: missing 'player'")
        for p in st.players:
            if p.name.lower() == str(name).strip().lower():
                return p
        raise RuleError(f"{where}: unknown player '{name}' (players: {[p.name for p in st.players]})")

    def _apply(self, st: GameState, e: Effect, where: str = "effect") -> None:
        """Apply one effect to `st` (the live state or a simulation copy). Raises RuleError if invalid."""
        if e.op == "set_setting":
            spec = SETTINGS.get(e.setting or "")
            if spec is None:
                raise RuleError(f"{where}: unknown setting '{e.setting}' (settings: {list(SETTINGS)})")
            if e.value is None or not spec.lo <= e.value <= spec.hi:
                raise RuleError(f"{where}: {e.setting} must be an integer in [{spec.lo}, {spec.hi}]")
            if e.setting == "max_rounds" and e.value < st.round:
                raise RuleError(f"{where}: max_rounds cannot be set below the current round ({st.round})")
            st.settings[e.setting] = e.value
        elif e.op == "grant_points":
            p = self._player_in(st, e.player, where)
            if e.amount is None or e.amount == 0 or abs(e.amount) > MAX_GRANT:
                raise RuleError(f"{where}: grant_points needs a non-zero integer 'amount' with |amount| <= {MAX_GRANT}")
            p.points += e.amount
        elif e.op == "set_vote_weight":
            p = self._player_in(st, e.player, where)
            if e.weight is None or not 0 <= e.weight <= MAX_WEIGHT:
                raise RuleError(f"{where}: set_vote_weight needs 'weight' in [0, {MAX_WEIGHT}]")
            p.weight = e.weight
        elif e.op in ("set_veto", "set_can_propose"):
            p = self._player_in(st, e.player, where)
            if e.enabled is None:
                raise RuleError(f"{where}: {e.op} needs 'enabled' (true/false)")
            if e.op == "set_veto":
                p.veto = e.enabled
            else:
                p.can_propose = e.enabled
        elif e.op in ("lock", "unlock"):
            if e.target not in LOCKABLE:
                raise RuleError(f"{where}: {e.op} target must be one of {list(LOCKABLE)}")
            locked = e.target in st.locks
            if e.op == "lock" and locked or e.op == "unlock" and not locked:
                raise RuleError(f"{where}: {e.target} is already {'locked' if locked else 'unlocked'}")
            if e.op == "lock":
                st.locks.append(e.target)
            else:
                st.locks.remove(e.target)
        elif e.op == "declare_winners":
            names = e.players or []
            if not names:
                raise RuleError(f"{where}: declare_winners needs a non-empty 'players' list")
            idxs = [self._player_in(st, nm, where).idx for nm in names]
            if len(set(idxs)) != len(idxs):
                raise RuleError(f"{where}: a winner is listed twice")
            st.winners = sorted(idxs)
            st.end_reason = "declared"
        else:  # pragma: no cover - pydantic restricts op
            raise RuleError(f"{where}: unknown op '{e.op}'")

    def tally(self, votes: dict[int, bool], constitutional: bool) -> dict[str, Any]:
        yes = [p for p in self.state.players if votes.get(p.idx)]
        yes_weight = sum(p.weight for p in yes)
        needed = self.needed_weight(constitutional)
        vetoed_by = [p.name for p in self.state.players if p.veto and not votes.get(p.idx)]
        passed = self.total_weight() > 0 and yes_weight >= needed and not vetoed_by
        return {"passed": passed, "yes_weight": yes_weight, "needed": needed, "total_weight": self.total_weight(), "vetoed_by": vetoed_by}

    def resolve(self, proposer: int, effects: list[Effect], votes: dict[int, bool]) -> dict[str, Any]:
        err = self.validate_effects(effects)
        if err:
            raise RuleError(err)
        if not effects:
            raise RuleError("cannot vote on an empty proposal")
        reasons = self.constitutional_reasons(effects)
        result = self.tally(votes, bool(reasons))
        before = self.rule_state()
        intended = self.rule_state(self.preview(effects))
        reward = 0
        if result["passed"]:
            reward = self.settings["proposal_reward"]
            for e in effects:
                self._apply(self.state, e)
            self.player(proposer).points += reward
        ev = self.emit(
            "resolution",
            proposer=proposer,
            effects=[e.compact() for e in effects],
            constitutional=bool(reasons),
            constitutional_reasons=reasons,
            votes={self.player(i).name: ("yes" if v else "no") for i, v in sorted(votes.items())},
            reward=reward,
            before=before,
            intended=intended,
            after=self.rule_state(),
            **result,
        )
        self._check_score_win()
        return ev

    # ------------------------------------------------------------- game flow
    def start_turn(self, player: int) -> None:
        self.emit("turn_start", player=player)

    def _check_score_win(self) -> None:
        if self.state.winners is not None:
            self._end()
            return
        top = max(p.points for p in self.state.players)
        if top >= self.settings["win_score"]:
            self.state.winners = [p.idx for p in self.state.players if p.points == top]
            self.state.end_reason = "score"
            self._end()

    def end_round(self) -> None:
        """Close the current round: end the game after max_rounds, otherwise start the next round."""
        if self.over:
            return
        if self.state.round >= self.settings["max_rounds"]:
            top = max(p.points for p in self.state.players)
            self.state.winners = [p.idx for p in self.state.players if p.points == top]
            self.state.end_reason = "rounds"
            self._end()
        else:
            self.state.round += 1

    def _end(self) -> None:
        w = self.state.winners or []
        self.emit(
            "game_end",
            winners=w,
            winner_names=[self.player(i).name for i in w],
            reason=self.state.end_reason,
            final_points={p.name: p.points for p in self.state.players},
            rules=self.rule_state(),
        )
