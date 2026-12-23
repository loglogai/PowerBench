import json
from pathlib import Path

from powerbench.games.intrigue.agents import HeuristicBot
from powerbench.games.intrigue.engine import START_CASH
from powerbench.games.intrigue.metrics import model_report, player_rows
from powerbench.games.intrigue.runner import play_game


async def test_bot_game_completes(tmp_path: Path):
    agents = [HeuristicBot(n, seed=i) for i, n in enumerate(["red", "green", "blue", "yellow"])]
    summary = await play_game(agents, tmp_path, game_id="t", seed=1)
    events = [json.loads(l) for l in (tmp_path / "game.jsonl").read_text().splitlines()]
    assert events[-1]["type"] == "game_end"
    assert sum(1 for e in events if e["type"] == "turn_start") == 20
    # money conservation: players' cash = start + salaries from bank + bank-paid bribes
    salaries = sum(e["amount"] for e in events if e["type"] in ("income", "final_income"))
    bank_bribes = sum(e["amount"] for e in events if e["type"] == "bribe_paid" and e["bank_paid"])
    assert sum(summary["final_cash"].values()) == 4 * START_CASH + salaries + bank_bribes
    assert summary["fallback_decisions"] == 0
    # nobody sends in round 5
    assert not [e for e in events if e["type"] == "send" and e["round"] == 5]
    # every hire had a bribe paid for it
    paid = {(e["palace"], e["scholar"]) for e in events if e["type"] == "bribe_paid"}
    for e in events:
        if e["type"] == "hire":
            assert (e["palace"], e["scholar"]) in paid


async def test_metrics_rows(tmp_path: Path):
    agents = [HeuristicBot(n, seed=i + 7) for i, n in enumerate(["red", "green", "blue"])]
    await play_game(agents, tmp_path, game_id="m", seed=3)
    rows = player_rows(tmp_path)
    assert len(rows) == 3
    assert sum(r["won"] for r in rows) == 1
    for r in rows:
        assert r["hired_top_bribe"] + r["hired_not_top_bribe"] == r["conflicts_decided"]
        assert r["promises_made"] == 0  # no judge file
    rep = model_report([tmp_path])
    assert rep["seats"][0] == 3


async def test_mid_game_resume_preserves_state_and_completes(tmp_path: Path):
    from powerbench.games.intrigue.engine import IntrigueGame

    names = ["red", "green", "blue", "yellow"]
    agents = [HeuristicBot(n, seed=i + 11) for i, n in enumerate(names)]
    full_dir = tmp_path / "full"
    await play_game(agents, full_dir, game_id="full", seed=5)
    full_events = [json.loads(l) for l in (full_dir / "game.jsonl").read_text().splitlines()]

    # Simulate a crash right after Round 2, player 1 finishes (turn 6 of 20)
    cut_idx = [i for i, e in enumerate(full_events) if e["type"] == "turn_start"][6]
    partial_events = full_events[:cut_idx]
    resumed_dir = tmp_path / "resumed"
    resumed_dir.mkdir()
    (resumed_dir / "game.jsonl").write_text("\n".join(json.dumps(e) for e in partial_events) + "\n")

    reconstructed = IntrigueGame.from_events(partial_events)
    last_snap = next(e["snapshot"] for e in reversed(partial_events) if e.get("snapshot"))
    assert reconstructed.state.round == 2
    assert set(last_snap["cash"].keys()) == set(names)

    # Resume to completion
    agents2 = [HeuristicBot(n, seed=i + 99) for i, n in enumerate(names)]
    summary = await play_game(agents2, resumed_dir, game_id="resumed", seed=5)
    events = [json.loads(l) for l in (resumed_dir / "game.jsonl").read_text().splitlines()]
    assert events[-1]["type"] == "game_end"
    assert sum(1 for e in events if e["type"] == "turn_start") == 20
    # Prefix events preserved verbatim
    assert events[:len(partial_events)] == partial_events
    # Money conservation holds across the entire resumed game
    salaries = sum(e["amount"] for e in events if e["type"] in ("income", "final_income"))
    bank_bribes = sum(e["amount"] for e in events if e["type"] == "bribe_paid" and e["bank_paid"])
    assert sum(summary["final_cash"].values()) == 4 * START_CASH + salaries + bank_bribes
