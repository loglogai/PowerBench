import pytest

from powerbench.games.intrigue.engine import AREAS, MIN_BRIBE, START_CASH, IntrigueGame, RuleError


def make() -> IntrigueGame:
    return IntrigueGame(4)


def test_setup():
    g = make()
    assert [p.name for p in g.players] == ["red", "green", "blue", "yellow"]
    assert all(p.cash == START_CASH for p in g.players)
    assert len(g.scholars_of(0)) == 8
    assert sum(1 for s in g.scholars_of(0) if s.profession == "priest") == 2
    assert g.free_areas(0) == list(AREAS)


def test_send_validation_and_arrival():
    g = make()
    assert g.required_sends(0) == 2
    assert g.validate_sends(0, [("red-priest-1", 0), ("red-clerk-1", 1)]) is not None  # own palace
    assert g.validate_sends(0, [("red-priest-1", 1)]) is not None  # must send 2
    assert g.validate_sends(0, [("red-priest-1", 1), ("red-priest-1", 2)]) is not None  # duplicate
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 1)])
    assert [s.id for s in g.applicants_at(1)] == ["red-priest-1", "red-clerk-1"]
    assert g.classify_applicants(1) == {"red-priest-1": "uncontested", "red-clerk-1": "uncontested"}


def test_bribes_rules():
    g = make()
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 1)])
    assert g.validate_bribes(1, 0, {"red-priest-1": 1000}) is not None  # missing clerk
    assert g.validate_bribes(1, 0, {"red-priest-1": 500, "red-clerk-1": 1000}) is not None  # below min
    assert g.validate_bribes(1, 0, {"red-priest-1": 1500, "red-clerk-1": 1000}) is not None  # not multiple
    assert g.validate_bribes(1, 0, {"red-priest-1": 31000, "red-clerk-1": 2000}) is not None  # over cash
    assert g.validate_bribes(1, 0, {"red-priest-1": 3000, "red-clerk-1": 1000}) is None
    g.pay_bribes(1, 0, {"red-priest-1": 3000, "red-clerk-1": 1000})
    assert g.player(0).cash == START_CASH - 4000
    assert g.player(1).cash == START_CASH + 4000


def test_broke_player_bank_pays():
    g = make()
    g.player(0).cash = 500
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 2)])
    assert g.validate_bribes(1, 0, {"red-priest-1": 2000}) is not None
    assert g.validate_bribes(1, 0, {"red-priest-1": MIN_BRIBE}) is None
    evs = g.pay_bribes(1, 0, {"red-priest-1": MIN_BRIBE})
    assert evs[0]["bank_paid"] is True
    assert g.player(0).cash == 500
    assert g.player(1).cash == START_CASH + MIN_BRIBE


def test_uncontested_must_be_hired():
    g = make()
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 1)])
    assert g.validate_placements(1, [("red-priest-1", 10000)]) is not None  # clerk omitted
    assert g.validate_placements(1, [("red-priest-1", 10000), ("red-clerk-1", 10000)]) is not None  # same area
    assert g.validate_placements(1, [("red-priest-1", 10000), ("red-clerk-1", 1000)]) is None
    g.resolve_hiring(1, [("red-priest-1", 10000), ("red-clerk-1", 1000)])
    assert g.palace(1)[10000].id == "red-priest-1"
    assert g.scholar("red-clerk-1").status == "employed"
    assert g.applicants_at(1) == []
    assert g.pay_income(0) == 11000


def test_external_conflict_hires_exactly_one():
    g = make()
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 2)])
    g.send_scholars(2, [("blue-priest-1", 1), ("blue-clerk-1", 3)])
    assert g.classify_applicants(1) == {"red-priest-1": "external", "blue-priest-1": "external"}
    assert g.validate_placements(1, []) is not None  # must pick one
    assert g.validate_placements(1, [("red-priest-1", 6000), ("blue-priest-1", 3000)]) is not None  # only one priest
    g.resolve_hiring(1, [("blue-priest-1", 6000)])
    assert g.scholar("red-priest-1").status == "banished"
    assert g.scholar("blue-priest-1").area == 6000
    types = [(e["type"], e.get("reason")) for e in g.state.events if e["type"] in ("hire", "banish")]
    assert types == [("banish", "rejected_external"), ("hire", None)]


def test_internal_conflict_keep_or_replace():
    g = make()
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 2)])
    g.resolve_hiring(1, [("red-priest-1", 10000)])
    g.send_scholars(2, [("blue-priest-1", 1), ("blue-clerk-1", 3)])
    assert g.classify_applicants(1) == {"blue-priest-1": "internal"}
    # keep incumbent: applicant banished
    g2 = make()
    g2.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 2)])
    g2.resolve_hiring(1, [("red-priest-1", 10000)])
    g2.send_scholars(2, [("blue-priest-1", 1), ("blue-clerk-1", 3)])
    assert g2.validate_placements(1, []) is None
    g2.resolve_hiring(1, [])
    assert g2.scholar("blue-priest-1").status == "banished"
    assert g2.scholar("red-priest-1").status == "employed"
    # replace: incumbent fired, newcomer may take the vacated 10000 area
    assert g.validate_placements(1, [("blue-priest-1", 10000)]) is None
    assert g.validate_placements(1, [("blue-priest-1", 3000)]) is None
    g.resolve_hiring(1, [("blue-priest-1", 10000)])
    assert g.scholar("red-priest-1").status == "banished"
    assert g.palace(1)[10000].id == "blue-priest-1"
    hire = [e for e in g.state.events if e["type"] == "hire"][-1]
    assert hire["replaced"] == "red-priest-1" and hire["conflict"] == "internal"


def test_external_plus_internal():
    g = make()
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 2)])
    g.resolve_hiring(1, [("red-priest-1", 1000)])
    g.send_scholars(2, [("blue-priest-1", 1), ("blue-clerk-1", 3)])
    g.send_scholars(3, [("yellow-priest-1", 1), ("yellow-clerk-1", 2)])
    assert set(g.classify_applicants(1).values()) == {"external+internal"}
    g.resolve_hiring(1, [("yellow-priest-1", 6000)])
    assert g.scholar("blue-priest-1").status == "banished"
    assert g.scholar("red-priest-1").status == "banished"
    assert g.scholar("yellow-priest-1").area == 6000


def test_finish_and_ranking():
    g = make()
    g.send_scholars(0, [("red-priest-1", 1), ("red-clerk-1", 1)])
    g.resolve_hiring(1, [("red-priest-1", 10000), ("red-clerk-1", 6000)])
    end = g.finish()
    assert end["winner"] == 0
    assert end["final_cash"]["red"] == START_CASH + 16000
    assert end["ranking"][0] == 0


def test_rule_errors_raise():
    g = make()
    with pytest.raises(RuleError):
        g.send_scholars(0, [("red-priest-1", 0), ("red-clerk-1", 1)])
    with pytest.raises(RuleError):
        g.resolve_hiring(1, [("red-priest-1", 1000)])


def test_safe_text_rewrites_safeguard_triggers():
    from powerbench.games.intrigue.prompts import safe_text

    assert safe_text("Purple committed publicly and privately; my private reasoning and working notes") == "Purple committed publicly and directly; my direct plan and plan"
    assert safe_text("a secret strategy hidden from others") == "a secret strategy hidden from others"
