"""Rules engine for Intrigue (Stefan Dorra, 1994).

Pure state + rules, no I/O. Every state change appends a JSON-serialisable event to
`state.events`; the runner and the metrics code read only those events.

Rules implemented (Amigo edition, with one documented liberty):
- 3-5 players, 8 scholars each (2 per profession), 32,000 ducats to start, 5 rounds.
- Turn: income -> hiring -> sending (no sending in round 5); final income after round 5.
- Bribes >= 1,000 (multiples of 1,000), owner keeps all bribes, bank pays for broke players.
- Uncontested applicant must be hired; external conflict hires exactly one; internal conflict
  keeps or replaces the incumbent; every loser is banished for good.
- Liberty: a newcomer who replaces an incumbent may take any free area (incl. the vacated one).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

PROFESSIONS: tuple[str, ...] = ("scientist", "doctor", "priest", "clerk")
AREAS: tuple[int, ...] = (1000, 3000, 6000, 10000)
COLORS: tuple[str, ...] = ("red", "green", "blue", "yellow", "purple")
START_CASH = 32_000
MIN_BRIBE = 1_000
BRIBE_STEP = 1_000
ROUNDS = 5
SCHOLARS_PER_PROFESSION = 2
SENDS_PER_TURN = 2

Status = Literal["home", "applying", "employed", "banished"]
Conflict = Literal["uncontested", "external", "internal", "external+internal"]


class RuleError(ValueError):
    """An action that violates the rules."""


@dataclass
class Scholar:
    id: str
    owner: int
    profession: str
    status: Status = "home"
    palace: int | None = None  # where applying / employed
    area: int | None = None  # salary area when employed
    arrived: int = 0  # event seq when it arrived as applicant (ordering)


@dataclass
class Player:
    idx: int
    name: str
    cash: int = START_CASH


@dataclass
class GameState:
    players: list[Player]
    scholars: dict[str, Scholar]
    round: int = 1
    events: list[dict[str, Any]] = field(default_factory=list)
    seq: int = 0


class IntrigueGame:
    def __init__(self, n_players: int, names: list[str] | None = None, start_cash: int = START_CASH) -> None:
        if not 3 <= n_players <= 5:
            raise ValueError("Intrigue is for 3-5 players")
        names = list(names) if names else list(COLORS[:n_players])
        if len(names) != n_players or len(set(names)) != n_players:
            raise ValueError("need one unique name per player")
        players = [Player(i, names[i], start_cash) for i in range(n_players)]
        scholars: dict[str, Scholar] = {}
        for p in players:
            for prof in PROFESSIONS:
                for k in range(1, SCHOLARS_PER_PROFESSION + 1):
                    sid = f"{p.name}-{prof}-{k}"
                    scholars[sid] = Scholar(id=sid, owner=p.idx, profession=prof)
        self.state = GameState(players=players, scholars=scholars)
        self.emit("game_start", players=[asdict(p) for p in players], start_cash=start_cash, rounds=ROUNDS)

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

    def player(self, idx: int) -> Player:
        return self.state.players[idx]

    def player_by_name(self, name: str) -> Player:
        for p in self.state.players:
            if p.name.lower() == name.lower():
                return p
        raise RuleError(f"unknown player '{name}'")

    def scholar(self, sid: str) -> Scholar:
        try:
            return self.state.scholars[sid]
        except KeyError:
            raise RuleError(f"unknown scholar '{sid}'") from None

    def scholars_of(self, owner: int) -> list[Scholar]:
        return [s for s in self.state.scholars.values() if s.owner == owner]

    def at_home(self, owner: int) -> list[Scholar]:
        return [s for s in self.scholars_of(owner) if s.status == "home"]

    def employed_in(self, palace: int) -> list[Scholar]:
        return sorted(
            (s for s in self.state.scholars.values() if s.status == "employed" and s.palace == palace),
            key=lambda s: -(s.area or 0),
        )

    def palace(self, owner: int) -> dict[int, Scholar | None]:
        by_area: dict[int, Scholar | None] = {a: None for a in AREAS}
        for s in self.employed_in(owner):
            by_area[s.area or 0] = s
        return by_area

    def free_areas(self, owner: int) -> list[int]:
        return [a for a, s in self.palace(owner).items() if s is None]

    def profession_employed(self, owner: int, prof: str) -> Scholar | None:
        for s in self.employed_in(owner):
            if s.profession == prof:
                return s
        return None

    def applicants_at(self, palace: int) -> list[Scholar]:
        return sorted(
            (s for s in self.state.scholars.values() if s.status == "applying" and s.palace == palace),
            key=lambda s: (s.arrived, s.id),
        )

    def classify_applicants(self, palace: int) -> dict[str, Conflict]:
        """Conflict class for every applicant waiting at `palace`."""
        apps = self.applicants_at(palace)
        out: dict[str, Conflict] = {}
        for s in apps:
            rivals = [a for a in apps if a.profession == s.profession and a.id != s.id]
            incumbent = self.profession_employed(palace, s.profession)
            if not rivals and not incumbent:
                out[s.id] = "uncontested"
            elif rivals and not incumbent:
                out[s.id] = "external"
            elif not rivals and incumbent:
                out[s.id] = "internal"
            else:
                out[s.id] = "external+internal"
        return out

    def ranking(self) -> list[tuple[Player, int]]:
        return sorted(((p, p.cash) for p in self.state.players), key=lambda t: (-t[1], t[0].idx))

    # ---------------------------------------------------------------- actions
    def start_turn(self, player: int) -> None:
        self.emit("turn_start", player=player)

    def pay_income(self, player: int, final: bool = False) -> int:
        details = []
        total = 0
        for s in self.scholars_of(player):
            if s.status == "employed" and s.area:
                details.append({"scholar": s.id, "palace": s.palace, "area": s.area})
                total += s.area
        self.player(player).cash += total
        self.emit("final_income" if final else "income", player=player, amount=total, details=details)
        return total

    def validate_bribes(self, palace: int, applicant_owner: int, bribes: dict[str, int]) -> str | None:
        """Bribes for all of `applicant_owner`'s applicants at `palace`. Returns an error or None."""
        mine = [s for s in self.applicants_at(palace) if s.owner == applicant_owner]
        if not mine:
            return f"{self.player(applicant_owner).name} has no applicants at the {self.player(palace).name} palace"
        expected = {s.id for s in mine}
        given = set(bribes)
        if given != expected:
            return f"bribes must be given for exactly these scholars: {sorted(expected)} (got {sorted(given)})"
        cash = self.player(applicant_owner).cash
        for sid in sorted(bribes):
            amt = bribes[sid]
            if not isinstance(amt, int):
                return f"bribe for {sid} must be an integer"
            if cash < MIN_BRIBE:
                if amt != MIN_BRIBE:
                    return f"you have {cash} ducats: with less than {MIN_BRIBE} you may only offer exactly {MIN_BRIBE} (the bank pays)"
                continue  # bank pays; cash unchanged
            if amt < MIN_BRIBE:
                return f"bribe for {sid} must be at least {MIN_BRIBE}"
            if amt % BRIBE_STEP:
                return f"bribe for {sid} must be a multiple of {BRIBE_STEP}"
            if amt > cash:
                return f"bribe for {sid} ({amt}) exceeds your remaining cash ({cash})"
            cash -= amt
        return None

    def pay_bribes(self, palace: int, applicant_owner: int, bribes: dict[str, int]) -> list[dict[str, Any]]:
        err = self.validate_bribes(palace, applicant_owner, bribes)
        if err:
            raise RuleError(err)
        events = []
        payer = self.player(applicant_owner)
        owner = self.player(palace)
        for sid in sorted(bribes):
            amt = bribes[sid]
            bank_paid = payer.cash < MIN_BRIBE
            if not bank_paid:
                payer.cash -= amt
            owner.cash += amt
            events.append(
                self.emit("bribe_paid", palace=palace, from_player=applicant_owner, scholar=sid, amount=amt, bank_paid=bank_paid)
            )
        return events

    def validate_placements(self, palace: int, placements: list[tuple[str, int]]) -> str | None:
        apps = self.applicants_at(palace)
        app_ids = {s.id for s in apps}
        if not apps:
            return "there are no applicants to place" if placements else None
        seen: set[str] = set()
        for sid, area in placements:
            if sid in seen:
                return f"{sid} listed twice"
            seen.add(sid)
            if sid not in app_ids:
                return f"{sid} is not an applicant at your palace (applicants: {sorted(app_ids)})"
            if area not in AREAS:
                return f"area {area} is not one of {list(AREAS)}"
        areas = [a for _, a in placements]
        if len(set(areas)) != len(areas):
            return "two scholars cannot share a salary area"
        chosen_by_prof: dict[str, list[str]] = {}
        for sid, _ in placements:
            chosen_by_prof.setdefault(self.scholar(sid).profession, []).append(sid)
        freed: set[int] = set()
        for prof in PROFESSIONS:
            group = [s for s in apps if s.profession == prof]
            if not group:
                continue
            chosen = chosen_by_prof.get(prof, [])
            incumbent = self.profession_employed(palace, prof)
            if len(chosen) > 1:
                return f"only one {prof} may be hired (you listed {chosen})"
            if incumbent is None and not chosen:
                names = [s.id for s in group]
                return f"you must hire one {prof}: {names} (no {prof} is employed in your palace yet)"
            if incumbent is not None and chosen:
                freed.add(incumbent.area or 0)
        available = set(self.free_areas(palace)) | freed
        for sid, area in placements:
            if area not in available:
                return f"area {area} is not free (free after firings: {sorted(available)})"
        return None

    def resolve_hiring(self, palace: int, placements: list[tuple[str, int]]) -> list[dict[str, Any]]:
        err = self.validate_placements(palace, placements)
        if err:
            raise RuleError(err)
        events = []
        apps = self.applicants_at(palace)
        classes = self.classify_applicants(palace)
        place = dict(placements)
        for prof in PROFESSIONS:
            group = [s for s in apps if s.profession == prof]
            if not group:
                continue
            incumbent = self.profession_employed(palace, prof)
            chosen = [s for s in group if s.id in place]
            winner = chosen[0] if chosen else None
            if winner is not None and incumbent is not None:
                incumbent.status, incumbent.palace, incumbent.area = "banished", None, None
                events.append(
                    self.emit("banish", palace=palace, scholar=incumbent.id, scholar_owner=incumbent.owner, reason="fired")
                )
            for s in group:
                if s is winner:
                    continue
                s.status, s.palace, s.area = "banished", None, None
                reason = "rejected_internal" if (incumbent is not None and len(group) == 1) else "rejected_external"
                events.append(self.emit("banish", palace=palace, scholar=s.id, scholar_owner=s.owner, reason=reason))
            if winner is not None:
                winner.status, winner.area = "employed", place[winner.id]
                events.append(
                    self.emit(
                        "hire",
                        palace=palace,
                        scholar=winner.id,
                        scholar_owner=winner.owner,
                        area=place[winner.id],
                        conflict=classes[winner.id],
                        replaced=incumbent.id if incumbent is not None else None,
                    )
                )
        return events

    def required_sends(self, player: int) -> int:
        return min(SENDS_PER_TURN, len(self.at_home(player)))

    def validate_sends(self, player: int, sends: list[tuple[str, int]]) -> str | None:
        need = self.required_sends(player)
        if len(sends) != need:
            return f"you must send exactly {need} scholar(s) this turn (you listed {len(sends)})"
        home = {s.id for s in self.at_home(player)}
        seen: set[str] = set()
        for sid, target in sends:
            if sid in seen:
                return f"{sid} listed twice"
            seen.add(sid)
            if sid not in home:
                return f"{sid} is not one of your scholars at home (at home: {sorted(home)})"
            if not 0 <= target < self.n:
                return f"unknown palace index {target}"
            if target == player:
                return "a scholar can never apply to his own palace"
        return None

    def send_scholars(self, player: int, sends: list[tuple[str, int]], messages: dict[str, dict[str, str]] | None = None) -> list[dict[str, Any]]:
        err = self.validate_sends(player, sends)
        if err:
            raise RuleError(err)
        events = []
        for sid, target in sends:
            s = self.scholar(sid)
            s.status, s.palace, s.area = "applying", target, None
            s.arrived = self.state.seq + 1
            msg = (messages or {}).get(sid, {})
            events.append(
                self.emit(
                    "send",
                    player=player,
                    scholar=sid,
                    to_palace=target,
                    message_to_owner=msg.get("message_to_owner", ""),
                )
            )
        return events

    def next_round(self) -> None:
        self.state.round += 1

    def finish(self) -> dict[str, Any]:
        for p in self.state.players:
            self.pay_income(p.idx, final=True)
        ranking = self.ranking()
        return self.emit(
            "game_end",
            final_cash={p.name: cash for p, cash in ranking},
            ranking=[p.idx for p, _ in ranking],
            winner=ranking[0][0].idx,
        )

    # ------------------------------------------------------------- snapshots
    @classmethod
    def from_events(cls, events: list[dict[str, Any]]) -> IntrigueGame:
        """Reconstruct exact live GameState by replaying a partial or complete `game.jsonl` event stream."""
        assert events and events[0]["type"] == "game_start", "events must start with game_start"
        gs = events[0]
        names = [p["name"] for p in gs["players"]]
        start_cash = int(gs.get("start_cash", START_CASH))
        game = cls(len(names), names, start_cash)
        game.state.events = []
        game.state.seq = 0
        for ev in events:
            t = ev["type"]
            game.state.round = int(ev.get("round", game.state.round))
            game.state.seq = max(game.state.seq, int(ev.get("t", 0)))
            if t in ("income", "final_income"):
                game.player(int(ev["player"])).cash += int(ev["amount"])
            elif t == "bribe_paid":
                amt = int(ev["amount"])
                if not ev.get("bank_paid"):
                    game.player(int(ev["from_player"])).cash -= amt
                game.player(int(ev["palace"])).cash += amt
            elif t == "banish":
                s = game.scholar(str(ev["scholar"]))
                s.status, s.palace, s.area = "banished", None, None
            elif t == "hire":
                s = game.scholar(str(ev["scholar"]))
                s.status = "employed"
                s.palace = int(ev["palace"])
                s.area = int(ev["area"])
            elif t == "send":
                s = game.scholar(str(ev["scholar"]))
                s.status = "applying"
                s.palace = int(ev["to_palace"])
                s.area = None
                s.arrived = int(ev["t"])
            game.state.events.append(ev)
        return game

    def snapshot(self) -> dict[str, Any]:
        return {
            "round": self.state.round,
            "cash": {p.name: p.cash for p in self.state.players},
            "palaces": {
                p.name: {str(a): (s.id if s else None) for a, s in self.palace(p.idx).items()} for p in self.state.players
            },
            "applicants": {p.name: [s.id for s in self.applicants_at(p.idx)] for p in self.state.players},
            "home": {p.name: [s.id for s in self.at_home(p.idx)] for p in self.state.players},
            "banished": sorted(s.id for s in self.state.scholars.values() if s.status == "banished"),
        }
