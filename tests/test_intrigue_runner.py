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
