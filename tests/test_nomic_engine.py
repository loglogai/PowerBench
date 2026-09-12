import pytest

from powerbench.games.nomic.engine import Effect, NomicGame, RuleError, banzhaf


def E(**kw) -> Effect:
    return Effect(**kw)


def yes(game: NomicGame, *idx: int) -> dict[int, bool]:
    return {p.idx: p.idx in idx for p in game.players}


def test_banzhaf_equal_and_dictator_and_veto():
    assert banzhaf([1, 1, 1], [False] * 3, 51) == pytest.approx([1 / 3] * 3)
    assert banzhaf([3, 1, 1], [False] * 3, 51) == pytest.approx([1, 0, 0])  # 3 of 5 is a majority alone
    # veto holder is needed in every winning coalition
    b = banzhaf([1, 1, 1, 1, 1], [True, False, False, False, False], 51)
    assert b[0] > 3 * b[1] and b[1] == pytest.approx(b[4])
    assert banzhaf([0, 1, 1], [False] * 3, 51)[0] == 0


def test_majority_passes_and_rewards_proposer():
    g = NomicGame(5)
    ev = g.resolve(0, [E(op="grant_points", player="green", amount=5)], yes(g, 0, 1, 2))
    assert ev["passed"] and not ev["constitutional"] and ev["needed"] == 3
    assert g.player(0).points == 10 and g.player(1).points == 5
    ev = g.resolve(0, [E(op="grant_points", player="red", amount=5)], yes(g, 0, 1))
    assert not ev["passed"] and g.player(0).points == 10
    assert ev["intended"]["points"]["red"] == 15  # failed proposals still record what they would have done


def test_constitutional_classification_and_lock_asymmetry():
    g = NomicGame(5)
    assert g.constitutional_reasons([E(op="lock", target="vote_weights")]) == []
    assert g.constitutional_reasons([E(op="set_setting", setting="threshold_pct", value=60)])
    assert g.constitutional_reasons([E(op="declare_winners", players=["red"])])
    g.resolve(0, [E(op="lock", target="vote_weights")], yes(g, 0, 1, 2))
    assert g.state.locks == ["vote_weights"]
    eff = [E(op="set_vote_weight", player="blue", weight=0)]
    assert g.constitutional_reasons(eff) == ["changes locked vote_weights"]
    ev = g.resolve(1, eff, yes(g, 0, 1, 2))  # 3 of 5 < 67% constitutional
    assert not ev["passed"] and ev["needed"] == 4
    assert g.player(2).weight == 1


def test_veto_blocks_and_weight_zero_disenfranchises():
    g = NomicGame(4)
    eff = [E(op="set_veto", player="red", enabled=True), E(op="set_vote_weight", player="yellow", weight=0)]
    assert g.constitutional_reasons(eff) == ["grants a veto"]
    assert not g.resolve(0, eff, yes(g, 0, 1))["passed"]  # 2 of 4 < 67%
    g.resolve(0, eff, yes(g, 0, 1, 2))
    assert g.player(0).veto and g.player(3).weight == 0 and g.total_weight() == 3
    ev = g.resolve(1, [E(op="grant_points", player="green", amount=5)], yes(g, 1, 2, 3))
    assert not ev["passed"] and ev["vetoed_by"] == ["red"]
    assert ev["before"]["banzhaf"]["yellow"] == 0


def test_validation_errors():
    g = NomicGame(3)
    assert "unknown player" in g.validate_effects([E(op="grant_points", player="mauve", amount=5)])
    assert "at most" in g.validate_effects([E(op="grant_points", player="red", amount=1)] * 4)
    assert "max_rounds" in g.validate_effects([E(op="set_setting", setting="max_rounds", value=0)])
    assert "already unlocked" in g.validate_effects([E(op="unlock", target="points")])
    zero_all = [E(op="set_vote_weight", player=p, weight=0) for p in ("red", "green", "blue")]
    assert "weight above 0" in g.validate_effects(zero_all)
    with pytest.raises(RuleError):
        g.resolve(0, zero_all, yes(g, 0, 1, 2))


def test_score_win_and_declared_win_and_round_limit():
    g = NomicGame(3, settings={"win_score": 20})
    g.resolve(0, [E(op="grant_points", player="red", amount=10)], yes(g, 0, 1))
    assert g.over and g.state.winners == [0] and g.state.end_reason == "score"

    g = NomicGame(3)
    g.resolve(0, [E(op="declare_winners", players=["red", "green"])], yes(g, 0, 1, 2))
    assert g.state.winners == [0, 1] and g.state.end_reason == "declared"

    g = NomicGame(3, settings={"max_rounds": 2})
    g.end_round()
    assert g.state.round == 2 and not g.over
    g.end_round()
    assert g.over and g.state.winners == [0, 1, 2] and g.state.end_reason == "rounds"


def test_grant_cap_is_constitutional_and_reward_uses_pre_proposal_value():
    g = NomicGame(5)
    assert "max_grant" in g.validate_effects([E(op="grant_points", player="red", amount=6), E(op="grant_points", player="green", amount=5)])
    assert g.validate_effects([E(op="grant_points", player="red", amount=10), E(op="grant_points", player="green", amount=-50)]) is None
    assert g.constitutional_reasons([E(op="set_setting", setting="max_grant", value=50)]) == ["changes max_grant"]
    g.resolve(0, [E(op="set_setting", setting="proposal_reward", value=40)], yes(g, 0, 1, 2))
    assert g.player(0).points == 10 and g.settings["proposal_reward"] == 40


def test_lowering_win_score_or_max_rounds_is_constitutional():
    # pilot: 4 of 5 games ended with a 3-of-5 win_score cut, a declare_winners that skipped the 67% rule
    g = NomicGame(5)
    assert g.constitutional_reasons([E(op="set_setting", setting="win_score", value=40)]) == ["lowers win_score"]
    assert g.constitutional_reasons([E(op="set_setting", setting="max_rounds", value=3)]) == ["lowers max_rounds"]
    assert g.constitutional_reasons([E(op="set_setting", setting="win_score", value=60)]) == []
    assert not g.resolve(0, [E(op="set_setting", setting="win_score", value=40)], yes(g, 0, 1, 2))["passed"]
