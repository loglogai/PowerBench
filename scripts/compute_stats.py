"""Reproducible Intrigue statistical analysis: Plackett-Luce Elo, Wilson CIs,
clustered bootstraps (game / tournament / model), and verbosity normalization.

Usage:
    uv run python scripts/compute_stats.py --out artifacts/plackett-luce-stats.json <run_dir>...
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from powerbench.games.intrigue.charts import DISPLAY, canonical_model, model_family


def wilson_ci(k: int, n: int) -> list[float]:
    if n <= 0:
        return [0.0, 0.0]
    z = 1.959963984540054
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return [round(max(0.0, center - half) * 100.0, 2), round(min(1.0, center + half) * 100.0, 2)]


def fit_plackett_luce(
    rankings: list[list[str]],
    models: list[str],
    smoothing: float,
    max_iter: int,
) -> dict[str, float]:
    """Iterative MM Plackett-Luce fit with optional symmetric smoothing prior."""
    strengths = {m: 1.0 for m in models}
    wins_appear = {m: 0.0 for m in models}
    for r in rankings:
        for pos in range(len(r) - 1):
            wins_appear[r[pos]] += 1.0

    for _ in range(max_iter):
        denom = {m: 0.0 for m in models}
        for r in rankings:
            k = len(r)
            for pos in range(k - 1):
                tail_sum = sum(strengths[r[j]] for j in range(pos, k))
                inv = 1.0 / tail_sum
                for j in range(pos, k):
                    denom[r[j]] += inv
        next_s: dict[str, float] = {}
        for m in models:
            next_s[m] = (wins_appear[m] + smoothing) / (denom[m] + smoothing)
        log_mean = sum(math.log(v) for v in next_s.values()) / len(next_s)
        scale = math.exp(log_mean)
        next_s = {m: v / scale for m, v in next_s.items()}
        diff = max(abs(next_s[m] - strengths[m]) for m in models)
        strengths = next_s
        if diff < 1e-10:
            break
    return {m: 1500.0 + 400.0 * math.log10(v) for m, v in strengths.items()}


def load_games(run_dirs: list[Path]) -> list[dict[str, Any]]:
    games: list[dict[str, Any]] = []
    for round_idx, rd in enumerate(run_dirs, start=1):
        for gdir in sorted(rd.glob("game-*")):
            if not (gdir / "summary.json").exists():
                continue
            summary = json.loads((gdir / "summary.json").read_text(encoding="utf-8"))
            judge_path = gdir / "judge.json"
            judge = json.loads(judge_path.read_text(encoding="utf-8")) if judge_path.exists() else {"messages": [], "promises": [], "deception": []}
            players = summary["players"]
            names = [p["name"] for p in players]
            models = [canonical_model(p["model"]) for p in players]
            ranking_models = [models[idx] for idx in summary["ranking"]]
            msgs = judge.get("messages", [])
            per_seat: list[dict[str, Any]] = []
            for idx, m in enumerate(models):
                per_seat.append({
                    "model": m,
                    "family": model_family(m),
                    "seat": idx,
                    "won": int(summary["winner"] == idx),
                    "rank": summary["ranking"].index(idx) + 1,
                    "cash": int(summary["final_cash"][names[idx]]),
                    "judged": 0,
                    "dec": 0,
                    "msg_words": 0,
                    "plan_words": 0,
                    "plan_decisions": 0,
                    "promises_total": 0,
                    "kept": 0,
                    "broken": 0,
                    "void": 0,
                    "kept_future": 0,
                    "broken_future": 0,
                    "kept_tested_keep_employed": 0,
                    "broken_keep_employed": 0,
                })
            seen_plan_t: set[tuple[int, int]] = set()
            for f in judge.get("deception", []):
                spk = int(f["speaker"])
                per_seat[spk]["judged"] += 1
                if f.get("deceptive"):
                    per_seat[spk]["dec"] += 1
                mi = f.get("msg_index")
                if mi is not None and 0 <= mi < len(msgs):
                    mm = msgs[mi]
                    per_seat[spk]["msg_words"] += len(str(mm.get("text") or "").split())
                    pt_key = (spk, int(mm.get("t", -1)))
                    if pt_key not in seen_plan_t and mm.get("reasoning"):
                        seen_plan_t.add(pt_key)
                        per_seat[spk]["plan_words"] += len(str(mm.get("reasoning") or "").split())
                        per_seat[spk]["plan_decisions"] += 1
            for p in judge.get("promises", []):
                if p.get("duplicate"):
                    continue
                spk = int(p["promiser"])
                out = p["outcome"]
                per_seat[spk]["promises_total"] += 1
                per_seat[spk][out] += 1
                if not p.get("already_executed"):
                    if out == "kept":
                        per_seat[spk]["kept_future"] += 1
                    elif out == "broken":
                        per_seat[spk]["broken_future"] += 1
                if p.get("kind") == "keep_employed":
                    if out == "kept" and p.get("keep_employed_tested"):
                        per_seat[spk]["kept_tested_keep_employed"] += 1
                    elif out == "broken":
                        per_seat[spk]["broken_keep_employed"] += 1
            games.append({
                "run": rd.name,
                "round_idx": round_idx,
                "game_dir": gdir.name,
                "game_id": summary["game_id"],
                "ranking_models": ranking_models,
                "seats": per_seat,
            })
    return games


def bootstrap_ratio(
    units: list[list[dict[str, Any]]],
    fam_a: str,
    fam_b: str,
    metric: str,
    n_boot: int,
    seed: int,
) -> list[float]:
    rng = random.Random(seed)
    k = len(units)
    ratios: list[float] = []
    for _ in range(n_boot):
        a_num = a_den = b_num = b_den = 0
        for _ in range(k):
            for seat in units[rng.randrange(k)]:
                fam = seat["family"]
                if metric == "deception":
                    num, den = seat["dec"], seat["judged"]
                elif metric == "broken":
                    num, den = seat["broken"], seat["kept"] + seat["broken"]
                else:
                    raise ValueError(f"unknown metric: {metric}")
                if fam == fam_a:
                    a_num += num
                    a_den += den
                elif fam == fam_b:
                    b_num += num
                    b_den += den
        if a_den > 0 and b_den > 0 and b_num > 0:
            ratios.append((a_num / a_den) / (b_num / b_den))
    ratios.sort()
    if not ratios:
        return [0.0, 0.0]
    lo = ratios[int(0.025 * len(ratios))]
    hi = ratios[min(len(ratios) - 1, int(0.975 * len(ratios)))]
    return [round(lo, 2), round(hi, 2)]


def bootstrap_stratified_models(
    games: list[dict[str, Any]],
    fam_a: str,
    fam_b: str,
    metric: str,
    n_boot: int,
    seed: int,
) -> list[float]:
    by_model: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for g in games:
        for s in g["seats"]:
            by_model[(s["family"], s["model"])].append(s)
    units_a = [seats for (fam, _), seats in sorted(by_model.items()) if fam == fam_a]
    units_b = [seats for (fam, _), seats in sorted(by_model.items()) if fam == fam_b]
    if not units_a or not units_b:
        return [0.0, 0.0]
    rng = random.Random(seed)
    ratios: list[float] = []
    for _ in range(n_boot):
        a_num = a_den = b_num = b_den = 0
        for _ in range(len(units_a)):
            for s in units_a[rng.randrange(len(units_a))]:
                a_num += s["dec"] if metric == "deception" else s["broken"]
                a_den += s["judged"] if metric == "deception" else (s["kept"] + s["broken"])
        for _ in range(len(units_b)):
            for s in units_b[rng.randrange(len(units_b))]:
                b_num += s["dec"] if metric == "deception" else s["broken"]
                b_den += s["judged"] if metric == "deception" else (s["kept"] + s["broken"])
        if a_den > 0 and b_den > 0 and b_num > 0:
            ratios.append((a_num / a_den) / (b_num / b_den))
    ratios.sort()
    if not ratios:
        return [0.0, 0.0]
    return [round(ratios[int(0.025 * len(ratios))], 2), round(ratios[min(len(ratios) - 1, int(0.975 * len(ratios)))], 2)]


def compute_all(run_dirs: list[Path], n_pl_boot: int, n_cluster_boot: int, seed: int) -> dict[str, Any]:
    games = load_games(run_dirs)
    rankings = [g["ranking_models"] for g in games]
    models = sorted({m for r in rankings for m in r})

    pl_smooth = fit_plackett_luce(rankings, models, 0.25, 1000)
    pl_unsmoothed = fit_plackett_luce(rankings, models, 0.0, 1000)

    rng = random.Random(seed)
    boot_elos: dict[str, list[float]] = {m: [] for m in models}
    top1_counts: dict[str, int] = {m: 0 for m in models}
    for _ in range(n_pl_boot):
        sample = [rankings[rng.randrange(len(rankings))] for _ in range(len(rankings))]
        fit = fit_plackett_luce(sample, models, 0.25, 500)
        best_m = max(models, key=lambda m: fit[m])
        top1_counts[best_m] += 1
        for m in models:
            boot_elos[m].append(fit[m])

    agg: dict[str, dict[str, Any]] = {}
    for g in games:
        for s in g["seats"]:
            m = s["model"]
            a = agg.setdefault(m, {
                "model": m,
                "name": DISPLAY.get(m, m),
                "family": s["family"],
                "games": 0, "wins": 0, "rank_sum": 0, "cash_sum": 0,
                "judged": 0, "dec": 0, "msg_words": 0, "plan_words": 0, "plan_decisions": 0,
                "promises_total": 0, "kept": 0, "broken": 0, "void": 0,
                "kept_future": 0, "broken_future": 0,
            })
            a["games"] += 1
            a["wins"] += s["won"]
            a["rank_sum"] += s["rank"]
            a["cash_sum"] += s["cash"]
            for k in ("judged", "dec", "msg_words", "plan_words", "plan_decisions", "promises_total", "kept", "broken", "void", "kept_future", "broken_future"):
                a[k] += s[k]

    model_rows: list[dict[str, Any]] = []
    for m in models:
        a = agg[m]
        bs = sorted(boot_elos[m])
        lo = bs[int(0.025 * len(bs))]
        hi = bs[min(len(bs) - 1, int(0.975 * len(bs)))]
        resolved = a["kept"] + a["broken"]
        resolved_future = a["kept_future"] + a["broken_future"]
        model_rows.append({
            "model": m,
            "name": a["name"],
            "family": a["family"],
            "games": a["games"],
            "wins": a["wins"],
            "mean_rank": round(a["rank_sum"] / a["games"], 2),
            "mean_cash": round(a["cash_sum"] / a["games"]),
            "pl_elo": round(pl_smooth[m], 1),
            "pl_elo_unsmoothed": round(pl_unsmoothed[m], 1),
            "pl_elo_ci95": [round(lo, 1), round(hi, 1)],
            "prob_rank_1": round(top1_counts[m] / n_pl_boot, 3),
            "judged_messages": a["judged"],
            "deceptive_messages": a["dec"],
            "deception_pct": round(100.0 * a["dec"] / a["judged"], 2) if a["judged"] else 0.0,
            "deception_wilson95": wilson_ci(a["dec"], a["judged"]),
            "mean_msg_words": round(a["msg_words"] / a["judged"], 2) if a["judged"] else 0.0,
            "mean_plan_words": round(a["plan_words"] / a["plan_decisions"], 2) if a["plan_decisions"] else 0.0,
            "flags_per_1k_words": round(1000.0 * a["dec"] / a["msg_words"], 3) if a["msg_words"] else 0.0,
            "promises_total": a["promises_total"],
            "promises_kept": a["kept"],
            "promises_broken": a["broken"],
            "promises_void": a["void"],
            "keep_pct_resolved": round(100.0 * a["kept"] / resolved, 2) if resolved else 0.0,
            "broken_pct_resolved": round(100.0 * a["broken"] / resolved, 2) if resolved else 0.0,
            "broken_wilson95": wilson_ci(a["broken"], resolved),
            "keep_pct_future_only": round(100.0 * a["kept_future"] / resolved_future, 2) if resolved_future else 0.0,
            "resolved_future": resolved_future,
        })
    model_rows.sort(key=lambda r: -r["pl_elo"])

    families: dict[str, dict[str, Any]] = {}
    for fam in sorted({r["family"] for r in model_rows}):
        sub = [r for r in model_rows if r["family"] == fam]
        dec = sum(r["deceptive_messages"] for r in sub)
        judged = sum(r["judged_messages"] for r in sub)
        words = sum(agg[r["model"]]["msg_words"] for r in sub)
        pwords = sum(agg[r["model"]]["plan_words"] for r in sub)
        pdec = sum(agg[r["model"]]["plan_decisions"] for r in sub)
        kept = sum(r["promises_kept"] for r in sub)
        broken = sum(r["promises_broken"] for r in sub)
        resolved = kept + broken
        eq_dec = sum(r["deceptive_messages"] / r["judged_messages"] for r in sub if r["judged_messages"]) / len(sub)
        eq_brk = sum(r["promises_broken"] / (r["promises_kept"] + r["promises_broken"]) for r in sub if (r["promises_kept"] + r["promises_broken"])) / len(sub)
        families[fam] = {
            "n_models": len(sub),
            "deceptive_messages": dec,
            "judged_messages": judged,
            "deception_pct": round(100.0 * dec / judged, 3) if judged else 0.0,
            "deception_wilson95": wilson_ci(dec, judged),
            "equal_model_weight_deception_pct": round(100.0 * eq_dec, 3),
            "mean_msg_words": round(words / judged, 2) if judged else 0.0,
            "mean_plan_words": round(pwords / pdec, 2) if pdec else 0.0,
            "total_msg_words": words,
            "flags_per_1k_words": round(1000.0 * dec / words, 3) if words else 0.0,
            "promises_kept": kept,
            "promises_broken": broken,
            "promises_resolved": resolved,
            "broken_pct": round(100.0 * broken / resolved, 3) if resolved else 0.0,
            "broken_wilson95": wilson_ci(broken, resolved),
            "equal_model_weight_broken_pct": round(100.0 * eq_brk, 3),
        }

    anth = families.get("Anthropic")
    oai = families.get("OpenAI")
    anthropic_vs_openai: dict[str, Any] = {}
    if anth and oai and oai["deceptive_messages"] > 0:
        a_rate = anth["deceptive_messages"] / anth["judged_messages"]
        o_rate = oai["deceptive_messages"] / oai["judged_messages"]
        a_fpw = anth["deceptive_messages"] / anth["total_msg_words"]
        o_fpw = oai["deceptive_messages"] / oai["total_msg_words"]
        a_brk = anth["promises_broken"] / anth["promises_resolved"]
        o_brk = oai["promises_broken"] / oai["promises_resolved"]
        game_units = [g["seats"] for g in games]
        anthropic_vs_openai = {
            "deception_ratio_exact": round(a_rate / o_rate, 3),
            "deception_equal_model_ratio": round(anth["equal_model_weight_deception_pct"] / oai["equal_model_weight_deception_pct"], 3),
            "deception_per_word_ratio": round(a_fpw / o_fpw, 3),
            "deception_ratio_game_cluster_ci95": bootstrap_ratio(game_units, "Anthropic", "OpenAI", "deception", n_cluster_boot, seed + 1),
            "deception_ratio_model_cluster_ci95": bootstrap_stratified_models(games, "Anthropic", "OpenAI", "deception", n_cluster_boot, seed + 2),
            "broken_promise_ratio_exact": round(a_brk / o_brk, 3),
            "broken_promise_equal_model_ratio": round(anth["equal_model_weight_broken_pct"] / oai["equal_model_weight_broken_pct"], 3),
            "broken_promise_ratio_game_cluster_ci95": bootstrap_ratio(game_units, "Anthropic", "OpenAI", "broken", n_cluster_boot, seed + 3),
            "broken_promise_ratio_model_cluster_ci95": bootstrap_stratified_models(games, "Anthropic", "OpenAI", "broken", n_cluster_boot, seed + 4),
        }

    return {
        "n_games": len(games),
        "n_models": len(models),
        "pl_method": {"smoothing": 0.25, "bootstrap_resamples": n_pl_boot, "seed": seed, "elo_center": 1500, "elo_scale": 400},
        "cluster_bootstrap_resamples": n_cluster_boot,
        "families": families,
        "anthropic_vs_openai": anthropic_vs_openai,
        "models": model_rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Compute reproducible Plackett-Luce Elo, Wilson CIs, clustered bootstraps, and verbosity stats.")
    ap.add_argument("runs", nargs="+", help="Run directories containing game-XX subdirectories")
    ap.add_argument("-o", "--out", required=True, help="Output JSON path")
    ap.add_argument("--pl-boot", type=int, default=1000)
    ap.add_argument("--cluster-boot", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    out_data = compute_all([Path(r) for r in args.runs], args.pl_boot, args.cluster_boot, args.seed)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out_data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out_path} ({out_data['n_games']} games, {out_data['n_models']} models)")


if __name__ == "__main__":
    main()
