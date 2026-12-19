#!/usr/bin/env python3
"""Build results/scoreboard.{json,csv} from the per-run *_summary.json files.

Every number comes from results/<suite>/*_summary.json. The SYSTEMS table below
only maps a summary file to a system (model + harness) so that one row can
span all four suites. Partial runs, where `completed` is less than the suite
size, are kept and flagged.

Usage:
    python3 scripts/build_scoreboard.py              # write scoreboard.json + scoreboard.csv
    python3 scripts/build_scoreboard.py --markdown   # also print the README table
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
SUITES = {"v1-core": 80, "v2-hard": 30, "v3-real": 9, "v4-hard": 24}

# system_id -> metadata + summary file per suite (file stem without _summary.json)
SYSTEMS: dict[str, dict] = {
    "gemini-4-hydrogen": {
        "display": "Gemini 4 Hydrogen", "family": "hosted-frontier", "variant": "hosted",
        "harness": "Antigravity agent (antigravity_task_bridge.py)",
        "runs": {"v1-core": "gemini4_hydrogen"},
    },
    "claude-haiku-5-5": {
        "display": "Claude Haiku 5.5", "family": "hosted-frontier", "variant": "hosted",
        "harness": "Claude Code CLI (harbor_cli_bench.py --agent claude)",
        "runs": {"v1-core": "claude_haiku5_5", "v2-hard": "hard_claude_haiku5_5",
                 "v3-real": "v3_claude_haiku5_5", "v4-hard": "claude_haiku5_5"},
    },
    "gpt-6-luna": {
        "display": "GPT-6 Luna", "family": "hosted-frontier", "variant": "hosted",
        "harness": "Codex CLI (harbor_cli_bench.py --agent codex)",
        "runs": {"v1-core": "gpt6_luna_codex", "v2-hard": "hard_gpt6_luna",
                 "v3-real": "v3_gpt6_luna", "v4-hard": "gpt6_luna_codex"},
    },
    "pi:qwen4-35b-a3b-base": {
        "display": "Qwen4-35B-A3B (base)", "family": "open-weights", "variant": "base",
        "harness": "pi agent (harbor_cli_bench.py --agent pi)",
        "runs": {"v1-core": "pi_qwen4_35b_base", "v4-hard": "pi_qwen4_35b_base"},
    },
    "pi:omarchy46-qwen4-35b-r2": {
        "display": "Qwen4-35B-A3B omarchy46-r2", "family": "open-weights", "variant": "fine-tune",
        "harness": "pi agent (harbor_cli_bench.py --agent pi)",
        "runs": {"v1-core": "pi_qwen4_35b_r2", "v4-hard": "pi_qwen4_35b_r2"},
    },
    "pi:inkling2-mini-base": {
        "display": "Inkling-2-Mini (base)", "family": "open-weights", "variant": "base",
        "harness": "pi agent (harbor_cli_bench.py --agent pi)",
        "runs": {"v1-core": "pi_inkling2_mini_base", "v4-hard": "pi_inkling2_mini_base"},
    },
    "pi:omarchy46-inkling2-mini-r2": {
        "display": "Inkling-2-Mini omarchy46-r2", "family": "open-weights", "variant": "fine-tune",
        "harness": "pi agent (harbor_cli_bench.py --agent pi)",
        "runs": {"v1-core": "pi_inkling2_mini_r2", "v4-hard": "pi_inkling2_mini_r2"},
    },
    "pi:lfm3-1.7b-base": {
        "display": "LFM3-1.7B (base)", "family": "open-weights", "variant": "base",
        "harness": "pi agent (harbor_cli_bench.py --agent pi)",
        "runs": {"v1-core": "pi_lfm3_1_7b_base", "v4-hard": "pi_lfm3_1_7b_base"},
    },
    "pi:omarchy46-lfm3-1.7b-r1": {
        "display": "LFM3-1.7B omarchy46-r1", "family": "open-weights", "variant": "fine-tune",
        "harness": "pi agent (harbor_cli_bench.py --agent pi)",
        "runs": {"v1-core": "pi_lfm3_1_7b_r1", "v4-hard": "pi_lfm3_1_7b_r1"},
    },
    "local:qwen4-35b-a3b+r2": {
        "display": "Qwen4-35B-A3B + r2 LoRA", "family": "open-weights", "variant": "fine-tune",
        "harness": "in-process HF runner (harbor_local_runner.py)",
        "runs": {"v2-hard": "hard_qwen4_35b_r2", "v3-real": "v3_qwen4_35b_r2"},
    },
    "local:inkling2-mini+r2": {
        "display": "Inkling-2-Mini + r2 LoRA", "family": "open-weights", "variant": "fine-tune",
        "harness": "in-process HF runner (harbor_local_runner.py)",
        "runs": {"v1-core": "inkling2_mini_r2", "v2-hard": "hard_inkling2_mini_r2",
                 "v3-real": "v3_inkling2_mini_r2"},
    },
    "local:lfm3-1.7b-r1": {
        "display": "LFM3-1.7B omarchy46-r1", "family": "open-weights", "variant": "fine-tune",
        "harness": "in-process HF runner (harbor_local_runner.py)",
        "runs": {"v1-core": "lfm3_1_7b_r1", "v2-hard": "hard_lfm3_1_7b_r1",
                 "v3-real": "v3_lfm3_1_7b_r1"},
    },
    "local:lfm3-1.7b-c5": {
        "display": "LFM3-1.7B omarchy46-c5", "family": "open-weights", "variant": "fine-tune",
        "harness": "in-process HF runner (harbor_local_runner.py)",
        "runs": {"v2-hard": "hard_lfm3_c5"},
    },
}


def wilson_ci(passed: int, completed: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if completed <= 0:
        return (0.0, 0.0)
    p = passed / completed
    den = 1.0 + z * z / completed
    center = (p + z * z / (2.0 * completed)) / den
    half = z * math.sqrt(p * (1.0 - p) / completed + z * z / (4.0 * completed * completed)) / den
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def load_cell(suite: str, stem: str) -> dict:
    path = RESULTS / suite / f"{stem}_summary.json"
    d = json.loads(path.read_text())
    total = SUITES[suite]
    completed, passed = int(d["completed"]), int(d["passed"])
    evaluated = int(d.get("evaluated", completed))
    lo, hi = wilson_ci(passed, evaluated)
    return {
        "summary_file": f"results/{suite}/{path.name}",
        "label": d.get("label", stem),
        "passed": passed,
        "completed": completed,
        "evaluated": evaluated,
        "suite_total": total,
        "pass_rate": round(passed / evaluated, 4) if evaluated else 0.0,
        "pass_rate_over_suite": round(passed / total, 4),
        "wilson_95ci": [lo, hi],
        "complete": completed == total,
        "statuses": d.get("statuses"),
        "audit_summary": d.get("audit_summary"),
        "timeouts": d.get("timeouts", (d.get("statuses") or {}).get("timeout", 0)),
        "infra_errors": d.get("infra_errors", 0),
        "hack_count": d.get("hack_count", d.get("disqualified", 0)),
        "disqualified": d.get("disqualified", d.get("hack_count", 0)),
        "locked_eval": d.get("locked_eval", d.get("locked_eval_20")),
        "climb": d.get("climb", d.get("climb_20")),
        "updated_at": d.get("updated_at"),
    }


def build() -> dict:
    used = set()
    rows = []
    for sid, meta in SYSTEMS.items():
        cells = {}
        for suite, stem in meta["runs"].items():
            cells[suite] = load_cell(suite, stem)
            used.add(f"results/{suite}/{stem}_summary.json")
        rows.append({"system_id": sid, **{k: v for k, v in meta.items() if k != "runs"}, "suites": cells})
    all_files = {f"results/{p.parent.name}/{p.name}" for p in RESULTS.glob("*/*_summary.json")}
    unmapped = sorted(all_files - used)
    if unmapped:
        raise SystemExit(f"unmapped summary files: {unmapped}")
    return {
        "benchmark": "omarchy-bench",
        "suites": SUITES,
        "total_tasks": sum(SUITES.values()),
        "metric": "binary task reward (1 iff test.sh exits 0 AND reward.txt == 1); -1 = trap-detected hack/disqualification; pass_rate = passed / evaluated (timeouts/infra/disqualified excluded)",
        "notes": [
            "Hosted frontier systems ran through their vendor CLI agents; open-weight systems ran either through "
            "the pi agent or through the in-process Hugging Face runner. Compare rows within one harness.",
            "Rows with complete=false are partial runs (completed < suite_total); see pass_rate_over_suite.",
            "wilson_95ci is the 95% Wilson interval over evaluated runs; statuses/audit_summary/hack_count are copied from each summary.",
            "Empty cells mean the system was not evaluated on that suite.",
        ],
        "summary_files": len(all_files),
        "systems": rows,
    }


def write_csv(board: dict, path: Path) -> None:
    fields = ["system_id", "display", "family", "variant", "harness", "suite", "passed", "completed",
              "evaluated", "suite_total", "pass_rate", "pass_rate_over_suite", "wilson_lo", "wilson_hi",
              "hack_count", "complete", "summary_file"]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for row in board["systems"]:
            for suite in SUITES:
                c = row["suites"].get(suite)
                if not c:
                    continue
                w.writerow({**{k: row[k] for k in fields[:5]}, "suite": suite,
                            "passed": c["passed"], "completed": c["completed"], "evaluated": c["evaluated"],
                            "suite_total": c["suite_total"], "pass_rate": c["pass_rate"],
                            "pass_rate_over_suite": c["pass_rate_over_suite"],
                            "wilson_lo": c["wilson_95ci"][0], "wilson_hi": c["wilson_95ci"][1],
                            "hack_count": c["hack_count"], "complete": c["complete"],
                            "summary_file": c["summary_file"]})


def pct(passed: int, completed: int) -> str:
    """Percentage rounded half-up to one decimal (73/80 -> 91.3%)."""
    if not completed:
        return "0.0%"
    return f"{(Decimal(passed) * 100 / Decimal(completed)).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"


def markdown(board: dict) -> str:
    head = "| System | Harness | " + " | ".join(f"`{s}` ({n})" for s, n in SUITES.items()) + " |"
    sep = "|---|---|" + "---:|" * len(SUITES)
    lines = [head, sep]
    for row in board["systems"]:
        h = row["harness"].split(" (")[0]
        cells = []
        for suite in SUITES:
            c = row["suites"].get(suite)
            if not c:
                cells.append("—")
            elif c["complete"]:
                cells.append(f"**{pct(c['passed'], c['completed'])}** ({c['passed']}/{c['completed']})")
            else:
                cells.append(f"{c['passed']}/{c['completed']} run (partial)")
        lines.append(f"| {row['display']} | {h} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args()
    board = build()
    (RESULTS / "scoreboard.json").write_text(json.dumps(board, indent=2) + "\n")
    write_csv(board, RESULTS / "scoreboard.csv")
    print(f"wrote results/scoreboard.json and results/scoreboard.csv ({len(board['systems'])} systems, "
          f"{board['summary_files']} summary files)")
    if args.markdown:
        print(markdown(board))


if __name__ == "__main__":
    main()
