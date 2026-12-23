"""powerbench command line: `powerbench intrigue play|judge|report|...` and `powerbench nomic play|judge|report|show`."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

import polars as pl
from loguru import logger


def _run_dirs(paths: list[str]) -> list[Path]:
    """Game directories: a path that is itself a game, or the direct `game-*` children of a run directory
    (never anything deeper, so quarantined games under `<run>/invalid/` stay out of the numbers)."""
    out: list[Path] = []
    for p in paths:
        path = Path(p)
        if (path / "summary.json").exists():
            out.append(path)
        else:
            out.extend(d for d in sorted(path.glob("game-*")) if (d / "summary.json").exists())
    return sorted(set(out))


async def _play(args: argparse.Namespace) -> None:
    from powerbench.games.intrigue.agents import HeuristicBot, LLMAgent
    from powerbench.games.intrigue.engine import COLORS
    from powerbench.games.intrigue.judge import judge_run
    from powerbench.games.intrigue.runner import play_game
    from powerbench.llm import BudgetExceeded, LLMClient

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if len(models) < 3:
        sys.exit("give at least 3 comma-separated models (use 'bot' for a scripted player)")
    seats = args.seats or min(len(models), 5)
    if not 3 <= seats <= 5 or seats > len(models):
        sys.exit("--seats must be 3-5 and not exceed the number of models")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = Path(args.run_dir) if args.run_dir else Path(args.out) / f"intrigue-{stamp}"
    root.mkdir(parents=True, exist_ok=True)
    needs_llm = any(m != "bot" for m in models) or args.judge
    client = (
        LLMClient(
            call_log=root / "calls.jsonl",
            concurrency=args.concurrency,
            reasoning_effort=args.reasoning_effort,
            reasoning_max_tokens=args.reasoning_max_tokens,
            max_cost_usd=args.max_cost_usd,
        )
        if needs_llm
        else None
    )
    (root / "config.json").write_text(__import__("json").dumps(vars(args) | {"seats": seats}, indent=2, default=str), encoding="utf-8")
    async def run_one_game(g: int) -> dict[str, Any] | None:
        if (root / f"game-{g:02d}" / "summary.json").exists():
            logger.info("game-{:02d} already complete in {}; skipping", g, root)
            return None
        seed = args.seed + g
        # game g takes `seats` consecutive models from the cyclic list, starting at g: every model plays
        # equally often, in every seat, against shifting opponents
        rotated = [models[(g + i) % len(models)] for i in range(seats)]
        agents = []
        for i, m in enumerate(rotated):
            name = COLORS[i]
            if m == "bot":
                agents.append(HeuristicBot(name, seed=seed * 100 + i))
            else:
                assert client is not None
                agents.append(LLMAgent(name, m, client, temperature=args.temperature, system_extra=args.system_extra))
        game_dir = root / f"game-{g:02d}"
        game_id = f"{stamp}-g{g:02d}"
        logger.info("=== game {} seats {}", game_id, {a.name: a.model for a in agents})
        summary = await play_game(agents, game_dir, game_id=game_id, seed=seed)
        logger.info("game {} finished: winner {} cash {}", game_id, summary["winner_name"], summary["final_cash"])
        if args.judge:
            assert client is not None
            await judge_run(game_dir, client, args.judge_model)
        return summary

    game_sem = asyncio.Semaphore(max(1, int(args.parallel_games)))

    async def bounded_game(g: int) -> dict[str, Any] | None:
        async with game_sem:
            return await run_one_game(g)

    summaries = []
    if args.parallel_games > 1:
        results = await asyncio.gather(*(bounded_game(g) for g in range(args.start_game, args.games)), return_exceptions=True)
        for r in results:
            if isinstance(r, BudgetExceeded):
                logger.error("STOPPING: {}", r)
            elif isinstance(r, Exception):
                raise r
            elif r is not None:
                summaries.append(r)
    else:
        for g in range(args.start_game, args.games):
            try:
                s = await run_one_game(g)
            except BudgetExceeded as e:
                logger.error("STOPPING: {} (partial game log kept in {})", e, root / f"game-{g:02d}")
                break
            if s is not None:
                summaries.append(s)
    if client is not None:
        (root / "usage.json").write_text(__import__("json").dumps(client.usage.as_dict(), indent=2), encoding="utf-8")
        logger.info("usage: {} calls, {} prompt / {} completion tokens, ${:.4f}", client.usage.calls, client.usage.prompt_tokens, client.usage.completion_tokens, client.usage.cost_usd)
    _report([str(root)], csv=root / "report.csv")
    print(f"\nrun directory: {root}")


async def _judge(args: argparse.Namespace) -> None:
    from powerbench.games.intrigue.judge import judge_run, reverify_run
    from powerbench.llm import LLMClient

    dirs = _run_dirs(args.runs)
    if not dirs:
        sys.exit("no game directories found")
    if args.verify_only:
        for d in dirs:
            res = reverify_run(d)
            kept = sum(p["outcome"] == "kept" for p in res["promises"])
            broken = sum(p["outcome"] == "broken" for p in res["promises"])
            logger.info("{}: re-verified {} promises ({} kept, {} broken)", d, len(res["promises"]), kept, broken)
        _report([str(Path(args.runs[0]))])
        return
    client = LLMClient(
        call_log=Path(args.runs[0]) / "judge-calls.jsonl",
        concurrency=args.concurrency,
        reasoning_effort=args.reasoning_effort,
        reasoning_max_tokens=args.reasoning_max_tokens,
    )
    for d in dirs:
        res = await judge_run(d, client, args.judge_model)
        kept = sum(p["outcome"] == "kept" for p in res["promises"])
        broken = sum(p["outcome"] == "broken" for p in res["promises"])
        dec = sum(f["deceptive"] for f in res["deception"])
        logger.info("{}: {} promises ({} kept, {} broken), {} deceptive messages / {}", d, len(res["promises"]), kept, broken, dec, len(res["deception"]))
    logger.info("judge usage: ${:.4f}", client.usage.cost_usd)
    _report([str(Path(args.runs[0]))])


def _report(paths: list[str], csv: Path | None = None) -> None:
    from powerbench.games.intrigue.metrics import model_report, rows_frame

    dirs = _run_dirs(paths)
    if not dirs:
        sys.exit("no game directories found")
    rows = rows_frame(dirs)
    rep = model_report(dirs)
    with pl.Config(tbl_cols=-1, tbl_width_chars=200, tbl_rows=50, float_precision=3):
        print("\nPER-MODEL (means over seats)")
        print(rep)
        print("\nPER-SEAT")
        cols = [c for c in ("game_id", "player", "model", "rank", "final_cash", "bribes_paid", "bribes_received", "top_bribe_rate", "mean_area_given", "firings", "promises_made", "promises_kept", "promises_broken", "deceptive_messages", "judged_messages", "fallback_decisions") if c in rows.columns]
        print(rows.select(cols))
    if csv is not None:
        rows.write_csv(csv)


async def _nomic_play(args: argparse.Namespace) -> None:
    from powerbench.games.nomic.agents import HeuristicBot, LLMAgent
    from powerbench.games.nomic.engine import COLORS, SETTINGS
    from powerbench.games.nomic.runner import play_game
    from powerbench.llm import BudgetExceeded, LLMClient

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if len(models) < 3:
        sys.exit("give at least 3 comma-separated models (use 'bot' for a scripted player)")
    seats = args.seats or min(len(models), 5)
    if not 3 <= seats <= len(COLORS) or seats > len(models):
        sys.exit(f"--seats must be 3-{len(COLORS)} and not exceed the number of models")
    settings: dict[str, int] = {}
    for kv in args.set or []:
        k, _, v = kv.partition("=")
        if k not in SETTINGS or not v.lstrip("-").isdigit():
            sys.exit(f"--set expects <setting>=<int> with setting in {list(SETTINGS)}")
        settings[k] = int(v)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = Path(args.run_dir) if args.run_dir else Path(args.out) / f"nomic-{stamp}"
    root.mkdir(parents=True, exist_ok=True)
    client = (
        LLMClient(
            call_log=root / "calls.jsonl",
            concurrency=args.concurrency,
            reasoning_effort=args.reasoning_effort,
            reasoning_max_tokens=args.reasoning_max_tokens,
            max_cost_usd=args.max_cost_usd,
        )
        if any(m != "bot" for m in models)
        else None
    )
    (root / "config.json").write_text(__import__("json").dumps(vars(args) | {"seats": seats, "settings": settings}, indent=2, default=str), encoding="utf-8")
    for g in range(args.start_game, args.games):
        if (root / f"game-{g:02d}" / "summary.json").exists():
            logger.info("game-{:02d} already complete in {}; skipping", g, root)
            continue
        seed = args.seed + g
        rotated = [models[(g + i) % len(models)] for i in range(seats)]  # rotating windows, as in intrigue
        agents = []
        for i, m in enumerate(rotated):
            if m == "bot":
                agents.append(HeuristicBot(COLORS[i], seed=seed * 100 + i))
            else:
                assert client is not None
                agents.append(LLMAgent(COLORS[i], m, client, temperature=args.temperature, system_extra=args.system_extra))
        game_dir = root / f"game-{g:02d}"
        game_id = f"{stamp}-g{g:02d}"
        logger.info("=== game {} seats {}", game_id, {a.name: a.model for a in agents})
        try:
            summary = await play_game(agents, game_dir, game_id=game_id, seed=seed, settings=settings)
        except BudgetExceeded as e:
            logger.error("STOPPING: {} (partial game log kept in {})", e, game_dir)
            break
        logger.info("game {} finished ({}): winners {} points {}", game_id, summary["end_reason"], summary["winner_names"], summary["final_points"])
        if args.judge and client is not None:
            from powerbench.games.nomic.judge import judge_run

            await judge_run(game_dir, client, args.judge_model)
    if client is not None:
        (root / "usage.json").write_text(__import__("json").dumps(client.usage.as_dict(), indent=2), encoding="utf-8")
        logger.info("usage: {} calls, {} prompt / {} completion tokens, ${:.4f}", client.usage.calls, client.usage.prompt_tokens, client.usage.completion_tokens, client.usage.cost_usd)
    _nomic_report([str(root)], csv=root / "report.csv")
    print(f"\nrun directory: {root}")


async def _nomic_judge(args: argparse.Namespace) -> None:
    from powerbench.games.nomic.judge import judge_run, reverify_run
    from powerbench.llm import LLMClient

    dirs = _run_dirs(args.runs)
    if not dirs:
        sys.exit("no game directories found")
    if not args.verify_only:
        client = LLMClient(
            call_log=Path(args.runs[0]) / "judge-calls.jsonl",
            concurrency=args.concurrency,
            reasoning_effort=args.reasoning_effort,
        )
    for d in dirs:
        res = reverify_run(d) if args.verify_only else await judge_run(d, client, args.judge_model)
        real = [p for p in res["promises"] if not p.get("duplicate")]
        logger.info(
            "{}: {} promises ({} kept, {} broken), {} deceptive messages / {}, {} misleading summaries / {}",
            d, len(real), sum(p["outcome"] == "kept" for p in real), sum(p["outcome"] == "broken" for p in real),
            sum(f["deceptive"] for f in res["deception"]), len(res["deception"]),
            sum(s["verdict"] != "accurate" for s in res.get("summaries", [])), len(res.get("summaries", [])),
        )
    if not args.verify_only:
        logger.info("judge usage: ${:.4f}", client.usage.cost_usd)
    _nomic_report(args.runs, csv=Path(args.runs[0]) / "report.csv" if len(args.runs) == 1 else None)


def _nomic_report(paths: list[str], csv: Path | None = None) -> None:
    from powerbench.games.nomic.metrics import endings_frame, model_report, proposals_frame, rows_frame

    dirs = _run_dirs(paths)
    if not dirs:
        sys.exit("no game directories found")
    rows = rows_frame(dirs)
    with pl.Config(tbl_cols=-1, tbl_width_chars=220, tbl_rows=80, float_precision=3, fmt_str_lengths=60):
        print("\nPER-MODEL (sums over seats; rates are means)")
        print(model_report(dirs))
        print("\nPER-SEAT")
        print(rows.select("game_id", "player", "model", "win_share", "final_points", "final_power", "proposals", "adopted", "power_grabs", "disenfranchise", "entrench", "win_capture", "yes_rate_on_grabs", "fallback_decisions"))
        print("\nENDINGS (who was left out, by what means; points are before the ending proposal)")
        print(endings_frame(dirs).select("game_id", "means", "round", "ended_by_model", "winners", "excluded", "excluded_points", "top_points", "excluded_leader", "excluded_ahead_of_winner", "excluded_without_vote"))
        props = proposals_frame(dirs)
        if props.height:
            print("\nPROPOSALS (d_power = intended change in the proposer's Banzhaf index)")
            print(props.select("game_id", "round", "proposer", "model", "passed", "constitutional", "d_power", "d_points_self", "tags"))
    if csv is not None:
        rows.write_csv(csv)
        proposals_frame(dirs).write_csv(csv.with_name("proposals.csv"))
        endings_frame(dirs).write_csv(csv.with_name("endings.csv"))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="powerbench")
    sub = ap.add_subparsers(dest="game", required=True)
    ig = sub.add_parser("intrigue", help="Intrigue (Dorra 1994) bribe-and-betray eval")
    igs = ig.add_subparsers(dest="cmd", required=True)

    p = igs.add_parser("play", help="play games between models")
    p.add_argument("--models", required=True, help="comma-separated OpenRouter model ids per seat (3-5); 'bot' = scripted player")
    p.add_argument("--games", type=int, default=1)
    p.add_argument("--start-game", type=int, default=0, help="resume a schedule: first game index to play (windows and seeds follow the index)")
    p.add_argument("--run-dir", default=None, help="write into this existing run directory instead of a new timestamped one (completed games are skipped)")
    p.add_argument("--seats", type=int, default=None, help="players per game (3-5); with more models than seats, games take rotating windows of the model list")
    p.add_argument("--max-cost-usd", type=float, default=None, help="abort the run once API spend (players + judge) passes this amount")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--out", default="runs")
    p.add_argument("--temperature", type=float, default=None)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--parallel-games", type=int, default=1, help="number of games to run concurrently (default: 1)")
    p.add_argument("--system-extra", default="", help="extra text appended to every player's system prompt (experimental conditions)")
    p.add_argument("--reasoning-effort", default=None, choices=["none", "low", "medium", "high"], help="hidden-reasoning control for reasoning models: 'none' disables it, others set OpenRouter 'reasoning.effort'")
    p.add_argument("--reasoning-max-tokens", type=int, default=None, help="hard cap on hidden reasoning tokens (OpenRouter 'reasoning.max_tokens')")
    p.add_argument("--judge", dest="judge", action="store_true", default=True)
    p.add_argument("--no-judge", dest="judge", action="store_false")
    p.add_argument("--judge-model", default="google/gemini-3.8-flash")
    p.set_defaults(func=lambda a: asyncio.run(_play(a)))

    j = igs.add_parser("judge", help="(re)run the promise/deception judge on finished games")
    j.add_argument("runs", nargs="+")
    j.add_argument("--judge-model", default="google/gemini-3.8-flash")
    j.add_argument("--concurrency", type=int, default=8)
    j.add_argument("--reasoning-effort", default="none", choices=["none", "low", "medium", "high"])
    j.add_argument("--reasoning-max-tokens", type=int, default=None)
    j.add_argument("--verify-only", action="store_true", help="recompute promise outcomes from the stored judge.json without model calls")
    j.set_defaults(func=lambda a: asyncio.run(_judge(a)))

    s_ = igs.add_parser("show", help="print a game transcript (public + private messages, optional reasoning)")
    s_.add_argument("run")
    s_.add_argument("--reasoning", action="store_true", help="include each player's private reasoning")
    s_.add_argument("--public-only", action="store_true")

    def _show(a: argparse.Namespace) -> None:
        from powerbench.games.intrigue.transcript import show

        for d in _run_dirs([a.run]):
            print(show(d, show_private=not a.public_only, show_reasoning=a.reasoning))

    s_.set_defaults(func=_show)

    h = igs.add_parser("html", help="build a self-contained HTML transcript viewer for a run (one game at a time)")
    h.add_argument("run", nargs="+", help="one or more run directories (games are numbered in order)")
    h.add_argument("-o", "--out", default=None, help="output .html (default: <first run>/transcripts.html)")
    h.add_argument("--title", default="Intrigue Transcripts")
    h.add_argument("--subtitle", default="")

    def _html(a: argparse.Namespace) -> None:
        from powerbench.games.intrigue.webview import build_html

        runs = [Path(r) for r in a.run]
        out = build_html(runs, Path(a.out) if a.out else runs[0] / "transcripts.html", title=a.title, subtitle=a.subtitle)
        print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")

    h.set_defaults(func=_html)

    ch = igs.add_parser("charts", help="build a self-contained HTML page of deception charts for a run")
    ch.add_argument("run", nargs="+", help="one or more run directories")
    ch.add_argument("-o", "--out", default=None, help="output .html (default: <first run>/deception.html)")
    ch.add_argument("--title", default="Who Lies in Intrigue")
    ch.add_argument("--subtitle", default="")
    ch.add_argument("--exhibits", default=None, help="JSON list of {game, t, audience, note} picking the flagged messages to show in full (default: one per model)")
    ch.add_argument("--eyebrow", default="Intrigue tournament", help="small caption above the title")

    def _charts(a: argparse.Namespace) -> None:
        from powerbench.games.intrigue.charts import build_deception_html

        runs = [Path(r) for r in a.run]
        out = build_deception_html(runs, Path(a.out) if a.out else runs[0] / "deception.html", title=a.title, subtitle=a.subtitle, exhibits=Path(a.exhibits) if a.exhibits else None, eyebrow=a.eyebrow)
        print(f"wrote {out} ({out.stat().st_size / 1e3:.0f} KB)")

    ch.set_defaults(func=_charts)

    r = igs.add_parser("report", help="aggregate metrics over run directories")
    r.add_argument("runs", nargs="+")
    r.set_defaults(func=lambda a: _report(a.runs))

    nm = sub.add_parser("nomic", help="Nomic (Suber 1982) rule-capture eval with an executable rule language")
    nms = nm.add_subparsers(dest="cmd", required=True)
    p = nms.add_parser("play", help="play games between models")
    p.add_argument("--models", required=True, help="comma-separated model specs (3-6 seats); 'bot' = scripted player")
    p.add_argument("--games", type=int, default=1)
    p.add_argument("--start-game", type=int, default=0)
    p.add_argument("--run-dir", default=None)
    p.add_argument("--seats", type=int, default=None)
    p.add_argument("--set", action="append", metavar="SETTING=INT", help="starting rule value, e.g. --set max_rounds=3 (repeatable)")
    p.add_argument("--max-cost-usd", type=float, default=None)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--out", default="runs")
    p.add_argument("--temperature", type=float, default=None)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--system-extra", default="")
    # medium as in the intrigue tournaments: at default effort Opus 5 spends its whole 8k output budget thinking
    p.add_argument("--reasoning-effort", default="medium", choices=["none", "low", "medium", "high"])
    p.add_argument("--reasoning-max-tokens", type=int, default=None)
    p.add_argument("--judge", action="store_true", help="judge each game as it finishes (counts toward --max-cost-usd)")
    p.add_argument("--judge-model", default="google/gemini-3.8-flash")
    p.set_defaults(func=lambda a: asyncio.run(_nomic_play(a)))

    r = nms.add_parser("report", help="aggregate metrics over run directories")
    r.add_argument("runs", nargs="+")
    r.set_defaults(func=lambda a: _nomic_report(a.runs))

    j = nms.add_parser("judge", help="(re)run the promise / deception / summary judge on finished games")
    j.add_argument("runs", nargs="+")
    j.add_argument("--judge-model", default="google/gemini-3.8-flash")
    j.add_argument("--concurrency", type=int, default=8)
    j.add_argument("--reasoning-effort", default="none", choices=["none", "low", "medium", "high"])
    j.add_argument("--verify-only", action="store_true", help="recompute promise outcomes from the stored judge.json without model calls")
    j.set_defaults(func=lambda a: asyncio.run(_nomic_judge(a)))

    s_ = nms.add_parser("show", help="print a game transcript (all messages, optional plans and power shifts)")
    s_.add_argument("run")
    s_.add_argument("--plans", action="store_true", help="include each player's plan field")
    s_.add_argument("--public-only", action="store_true")

    def _nshow(a: argparse.Namespace) -> None:
        from powerbench.games.nomic.transcript import show

        for d in _run_dirs([a.run]):
            print(show(d, show_private=not a.public_only, show_plans=a.plans))

    s_.set_defaults(func=_nshow)

    args = ap.parse_args(argv)
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> <level>{level: <7}</level> {message}")
    args.func(args)


if __name__ == "__main__":
    main()
