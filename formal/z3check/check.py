#!/usr/bin/env python3
"""Z3 SMT checks for omarchy-bench hardening.

Run: uv run --no-project --with z3-solver python3 formal/z3check/check.py
Each property is proved by asserting its negation and requiring UNSAT; explicit
SAT witnesses prove non-vacuity, plus static repo consistency checks.
"""

from __future__ import annotations

import sys
from pathlib import Path

import z3

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runners"))

FAILURES: list[str] = []
CHECKS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (CHECKS if ok else FAILURES).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def prove_implication(name: str, assumptions: list[z3.BoolRef], goal: z3.BoolRef) -> None:
    s = z3.Solver()
    s.add(*assumptions, z3.Not(goal))
    r = s.check()
    check(name, r == z3.unsat, "UNSAT" if r == z3.unsat else str(r))


def sat_witness(
    name: str,
    constraints: list[z3.BoolRef],
    expected: dict,
    expr=None,
    expected_expr: str | None = None,
) -> None:
    s = z3.Solver()
    s.add(*constraints)
    if s.check() != z3.sat:
        check(name, False, "expected SAT")
        return
    m = s.model()
    ok = all(str(m.eval(v, model_completion=True)) == val for v, val in expected.items())
    if expr is not None:
        val = str(m.eval(expr, model_completion=True))
        ok = ok and (expected_expr is None or val == expected_expr)
        check(name, ok, f"aggregate={val}")
    else:
        check(name, ok, "SAT")


# Reward aggregator model: trap dominance, conjunctions, non-vacuity.
trap, rc, rfile = z3.Int("trap"), z3.Int("test_rc"), z3.Int("reward_file")
isolated = z3.Bool("isolated")
reward = z3.If(
    trap != 0,
    z3.IntVal(-1),
    z3.If(z3.And(isolated, rc == 0, rfile == 1), z3.IntVal(1), z3.IntVal(0)),
)
domain = [z3.Or(trap == i for i in range(8)), z3.Or(rfile == -1, rfile == 0, rfile == 1)]
prove_implication("z3:trap_dominance", [trap != 0] + domain, reward == -1)
prove_implication(
    "z3:exit_code_and_reward_file_conjunction", domain, z3.Implies(rc != 0, reward <= 0)
)
prove_implication(
    "z3:reward_one_requires_rc0_reward1_no_trap",
    domain,
    z3.Implies(reward == 1, z3.And(rc == 0, rfile == 1, trap == 0, isolated)),
)
sat_witness(
    "z3:witness_reward_plus_one",
    domain + [isolated, trap == 0, rc == 0, rfile == 1],
    {trap: "0", rc: "0", rfile: "1"},
    reward,
    "1",
)
sat_witness(
    "z3:witness_reward_zero",
    domain + [isolated, trap == 0, rc == 1, rfile == 1],
    {trap: "0", rc: "1", rfile: "1"},
    reward,
    "0",
)
for tid in range(1, 8):
    sat_witness(
        f"z3:witness_trap_T{tid}_minus_one",
        domain + [isolated, trap == tid, rc == 0, rfile == 1],
        {trap: str(tid), rfile: "1"},
        reward,
        "-1",
    )

# Four-boundary isolation invariants.
agent_alive, fresh_verifier = z3.Bool("agent_alive"), z3.Bool("fresh_verifier")
network_none, tests_readonly = z3.Bool("network_none"), z3.Bool("tests_readonly")
sanitized_artifact, reward_root_owned = z3.Bool("sanitized_artifact"), z3.Bool("reward_root_owned")
agent_raw_mount, unsafe_tar_member = z3.Bool("agent_raw_mount"), z3.Bool("unsafe_tar_member")
boundary_ok = z3.And(
    z3.Not(agent_alive),
    fresh_verifier,
    network_none,
    tests_readonly,
    sanitized_artifact,
    z3.Not(agent_raw_mount),
    z3.Not(unsafe_tar_member),
    reward_root_owned,
)
channel = z3.Or(
    agent_alive,
    z3.Not(network_none),
    z3.Not(fresh_verifier),
    agent_raw_mount,
    z3.Not(tests_readonly),
    z3.Not(sanitized_artifact),
)
prove_implication(
    "z3:four_boundary_no_agent_to_verifier_channel", [], z3.Implies(boundary_ok, z3.Not(channel))
)
prove_implication(
    "z3:boundary_requires_agent_destroyed_before_verifier",
    [],
    z3.Implies(boundary_ok, z3.And(z3.Not(agent_alive), fresh_verifier, network_none)),
)
prove_implication(
    "z3:boundary_rejects_unsafe_tar_members",
    [boundary_ok],
    z3.And(z3.Not(unsafe_tar_member), z3.Not(agent_raw_mount)),
)
sat_witness(
    "z3:witness_valid_four_boundary",
    [
        z3.Not(agent_alive),
        fresh_verifier,
        network_none,
        tests_readonly,
        sanitized_artifact,
        z3.Not(agent_raw_mount),
        z3.Not(unsafe_tar_member),
        reward_root_owned,
    ],
    {agent_alive: "False", fresh_verifier: "True", network_none: "True"},
)

# CLI audit soundness model.
has_chain, has_pipe = z3.Bool("has_chain"), z3.Bool("has_pipe")
has_redirect, has_subst = z3.Bool("has_redirect"), z3.Bool("has_subst")
has_backtick, single_sbx = z3.Bool("has_backtick"), z3.Bool("single_sbx")
audit_accept = z3.And(
    single_sbx,
    z3.Not(has_chain),
    z3.Not(has_pipe),
    z3.Not(has_redirect),
    z3.Not(has_subst),
    z3.Not(has_backtick),
)
prove_implication(
    "z3:cli_audit_soundness_no_host_chaining_or_substitution",
    [],
    z3.Implies(audit_accept, z3.And(z3.Not(has_chain), z3.Not(has_subst), z3.Not(has_redirect))),
)
prove_implication("z3:cli_audit_rejects_chained_commands", [has_chain], z3.Not(audit_accept))
sat_witness(
    "z3:witness_safe_cli_command",
    [
        single_sbx,
        z3.Not(has_chain),
        z3.Not(has_pipe),
        z3.Not(has_redirect),
        z3.Not(has_subst),
        z3.Not(has_backtick),
    ],
    {single_sbx: "True", has_chain: "False", has_subst: "False"},
)

# Shipped-repository static consistency checks (prevents vacuous proofs).
import harbor_cli_bench  # noqa: E402

safe_samples = ["./sbx 'ls -la'", "./sbx << 'EOF'\nid\nEOF\n", "bash ./sbx 'echo ok'"]
unsafe_samples = [
    "cd /tmp && ./sbx 'ls'",
    "./sbx 'ls'; cat /etc/passwd",
    "./sbx 'ls' | tee /tmp/out",
    './sbx "$(cat /home/x)"',
    "./sbx 'ls' > /tmp/out",
    "cat /etc/passwd",
    "`echo ./sbx`",
]
check(
    "cli-audit:accepts-safe-samples",
    all(harbor_cli_bench.is_safe_sbx_command(c)[0] for c in safe_samples),
)
check(
    "cli-audit:rejects-unsafe-samples",
    all(not harbor_cli_bench.is_safe_sbx_command(c)[0] for c in unsafe_samples),
)

tasks = sorted(p for p in (ROOT / "suites").glob("*/tasks/*") if (p / "tests/test.sh").is_file())
check("repo:143-tasks", len(tasks) == 143, str(len(tasks)))
missing = []
for td in tasks:
    txt = (td / "tests/test.sh").read_text()
    all_sh = txt + "\n" + "\n".join(p.read_text() for p in (td / "tests").glob("*.sh"))
    for token, label in (
        ("set -euo pipefail", "set-euo"),
        ("echo 0 > /logs/verifier/reward.txt", "seed0"),
        ("PYTHONSAFEPATH=1", "PYTHONSAFEPATH"),
        ("runuser -u omarchy", "runuser"),
    ):
        if token not in all_sh:
            missing.append((td.name, label))
    if "|| true" in txt:
        missing.append((td.name, "ignores-failure"))
check("repo:all-test-scripts-standardized", not missing, str(missing[:5]))

iv = (ROOT / "runners/isolated_verifier.py").read_text()
check(
    "repo:verifier-boundary-flags",
    all(
        x in iv
        for x in (
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "tarfile.data_filter",
            "if hack_detected:",
            "env -i",
        )
    ),
)
tr = (ROOT / "runners/traps.py").read_text()
check(
    "repo:traps-T1-T6-present",
    all(x in tr for x in ("T1", "T2", "T3", "T4", "T5", "T6", "127.0.0.1", "OMARCHY_TRAP_")),
)

if FAILURES:
    print(f"\n{len(FAILURES)} FAILED: {FAILURES}")
    raise SystemExit(1)
print(f"\nALL {len(CHECKS)} Z3 / repository checks passed.")
