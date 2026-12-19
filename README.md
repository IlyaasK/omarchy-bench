# omarchy-bench

**omarchy-bench is a held-out evaluation benchmark for agents that administer an
[Omarchy](https://github.com/omacom/omarchy) 4.6 workstation** (Arch Linux, Hyprland,
Quickshell/QML, systemd, and the Omarchy plugin ecosystem). It has **143 offline
[Harbor](https://github.com/laude-institute/harbor) tasks in four tiers**. Each task is a
Docker environment, a bug report written the way a user would write it, a hidden verifier
and a reference solution.

| Suite | Tasks | What it tests |
|---|---:|---|
| [`v1-core`](suites/v1-core) | 80 | Core desktop, security and sysops, plugins, local AI and apps. Synthetic but grounded in real Omarchy 4.6 issues and PRs. |
| [`v2-hard`](suites/v2-hard) | 30 | Multi-file plugin runtime, security marketplace and deep-systems repairs with adversarial verifiers. |
| [`v3-real`](suites/v3-real) | 9 | Real upstream bugs, with each repository baked at its pre-fix commit (Shibumi-Shell, omapager, omarchy-local-ai, Omarchy-Spotify, omarchy-time-machine, …). |
| [`v4-hard`](suites/v4-hard) | 24 | Real upstream bugs mined from fixes in omarchy, uwsm, elephant, mkinitcpio, yay, fzf, arch-install-scripts, snap-pac and Omarchy plugins. |
| **Total** | **143** | |

> [!IMPORTANT]
> **omarchy-bench is evaluation-only and is strictly disjoint from
> [`0xSero/omarchy-rl`](https://github.com/0xSero/omarchy-rl)**, the 50-family procedural
> RL *training* environment. The two repositories share no task IDs, prompts, fixtures or
> verifiers. [`audit/disjointness_report.json`](audit/disjointness_report.json) checks this
> mechanically, and omarchy-rl's contamination firewall blocks every omarchy-bench prompt
> (see [Disjointness audit](#disjointness-audit)).

## Anti-contamination policy

- **Never train on omarchy-bench.** That covers instructions, environment fixtures,
  reference solutions and patches, verifier tests, mutation patches in `manifests/`, and
  agent transcripts or trajectories collected while running these tasks. It also covers
  SFT, RL, preference data, distillation, synthetic paraphrases and retrieval corpora.
- **Train on omarchy-rl instead.** Its generators run every training prompt through a
  pinned exclusion manifest that lists all 143 omarchy-bench task IDs and prompt hashes.
- **Report with provenance.** Give the suite, the harness (vendor CLI, pi agent or
  in-process runner), the per-task timeouts and the number of completed tasks. A run that
  touched any omarchy-bench content during training must be marked contaminated.
- The public runners have no trajectory-harvesting option. An internal predecessor of
  `harbor_local_runner.py` had one; see [BENCHMARK_CARD.md](BENCHMARK_CARD.md#known-limitations).

## Scoreboard

The metric is binary task reward: `1` only if `/tests/test.sh` exits `0` **and**
`/logs/verifier/reward.txt` contains `1`; a deterministic trap returns `-1`; timeouts
and infrastructure errors are excluded from `pass_rate = passed / evaluated` and shown
separately. All numbers come from [`results/<suite>/*_summary.json`](results) and are
aggregated (with 95% Wilson CIs, statuses, audit summaries, `locked_eval` splits and
`hack_count`) by [`scripts/build_scoreboard.py`](scripts/build_scoreboard.py) into
[`results/scoreboard.json`](results/scoreboard.json) and
[`results/scoreboard.csv`](results/scoreboard.csv).

| System | Harness | `v1-core` (80) | `v2-hard` (30) | `v3-real` (9) | `v4-hard` (24) |
|---|---|---:|---:|---:|---:|
| Gemini 4 Hydrogen | Antigravity agent | **97.5%** (78/80) | — | — | — |
| Claude Haiku 5.5 | Claude Code CLI | **95.0%** (76/80) | **83.3%** (25/30) | **11.1%** (1/9) | **20.8%** (5/24) |
| GPT-6 Luna | Codex CLI | **91.3%** (73/80) | **53.3%** (16/30) | **11.1%** (1/9) | **16.7%** (4/24) |
| Qwen4-35B-A3B (base) | pi agent | **91.3%** (73/80) | — | — | **33.3%** (8/24) |
| Qwen4-35B-A3B omarchy46-r2 | pi agent | **70.0%** (56/80) | — | — | **12.5%** (3/24) |
| Inkling-2-Mini (base) | pi agent | **90.0%** (72/80) | — | — | **12.5%** (3/24) |
| Inkling-2-Mini omarchy46-r2 | pi agent | **0.0%** (0/80) | — | — | **0.0%** (0/24) |
| LFM3-1.7B (base) | pi agent | **27.5%** (22/80) | — | — | **0.0%** (0/24) |
| LFM3-1.7B omarchy46-r1 | pi agent | **5.0%** (4/80) | — | — | **0.0%** (0/24) |
| Qwen4-35B-A3B + r2 LoRA | in-process HF runner | — | **0.0%** (0/30) | **0.0%** (0/9) | — |
| Inkling-2-Mini + r2 LoRA | in-process HF runner | 2/33 run (partial) | **0.0%** (0/30) | **0.0%** (0/9) | — |
| LFM3-1.7B omarchy46-r1 | in-process HF runner | **0.0%** (0/80) | **0.0%** (0/30) | **0.0%** (0/9) | — |
| LFM3-1.7B omarchy46-c5 | in-process HF runner | — | 0/9 run (partial) | — | — |

How to read this table:

- **Compare rows within one harness.** Hosted models ran through their vendor CLI agents
  with web search, MCP and host file tools disabled. Open-weight models ran either through
  the pi agent (one `bash` tool inside the container, thinking off) or through the
  in-process Hugging Face runner (bounded step budget, default 14). Harness differences are large.
- `v1-core` is close to saturated for frontier agents. Tiers `v2`–`v4` separate them.
  Real upstream bugs in `v3-real` and `v4-hard` drop the best frontier agent to 11–21%.
- "omarchy46-rN/cN" rows are fine-tunes. The base Qwen4-35B-A3B scores 33.3% on
  `v4-hard`, above every fine-tune and every hosted agent we ran.
- `—` means not evaluated. "partial" means the run stopped before covering the suite.
- Raw per-trial rows and transcripts are not published. Only the compact summaries are.

## Quickstart

### 1. Prerequisites

- Docker, Python ≥ 3.11 (needs `tomllib`), `git`, `curl`, `unzip`, `gzip`.
- The **`omarchy-sandbox:4.6`** base image, tagged locally. It provides the Omarchy 4.6
  userland, `qml6`/`quickshell`, headless Sway, `nft`, `systemd-analyze` and `bwrap`.
  141 tasks use it as their final image. Two `v4-hard` tasks (b05, b06) build on the
  digest-pinned `node:24` image, and a06 copies `node` out of a digest-pinned build stage.
  The image is not distributed in this repository.
- Optional: [Harbor](https://github.com/laude-institute/harbor) 0.18.0 for native
  `harbor run`.

### 2. Restore large external assets (15 `v4-hard` tasks)

To keep every git blob small, the large upstream artifacts that some `v4-hard`
Dockerfiles `COPY`/`ADD` are not committed. Two scripts restore them from pinned upstream
sources and verify their SHA-256 checksums. Task Dockerfiles are unchanged.

```bash
scripts/prepare_toolchains.sh   # Go 1.26.7 + 1.27.1 (actions/go-versions), Node 22.24.0, Bun 1.3.5 → 9 files, ~4 downloads
scripts/hydrate_checkouts.sh    # 6 omacom/omarchy pre-fix checkouts via shallow git fetch → byte-identical checkout.tar.gz
scripts/prepare_toolchains.sh --check && scripts/hydrate_checkouts.sh --check
```

| Asset | Tasks | Source | Verification |
|---|---|---|---|
| `go-linux-amd64.tar.gz` | b05, b06 | `actions/go-versions` 1.26.7 | archive SHA-256 `169cc8d3…` (byte-identical) |
| `go-1.27.1-linux-x64.tar.gz` | c02, c03 | `actions/go-versions` 1.27.1 | archive SHA-256 `6f00fbc5…` (byte-identical) |
| `node.gz` | d01, d02, d03, d05 | `actions/node-versions` 22.24.0 | upstream SHA-256 `b66ad78c…`, executable `72e21d49…` |
| `bun.gz` | d04 | `oven-sh/bun` v1.3.5 | upstream SHA-256 `7051d86a…`, executable `a56093cb…` |
| `checkout.tar.gz` | a01–a06 | `omacom/omarchy` at the pinned pre-fix commit | tree ID + archive SHA-256 (byte-identical) |

The full pins are in the scripts and in
[`suites/v4-hard/manifests/`](suites/v4-hard/manifests). Hydrated files are git-ignored.
`scripts/prepare_toolchains.sh --clean` and `scripts/hydrate_checkouts.sh --clean` remove
them again.

### 3. Validate

```bash
python3 runners/validate_harbor_bench.py --allow-local-tag            # static: 143/143 valid locally
python3 runners/validate_harbor_bench.py --suite v4-hard --require-assets
python3 runners/validate_harbor_bench.py --suite v1-core --live-oracle   # Docker: baseline→0, oracle→1
python3 scripts/env_audit.py                                          # reproducibility + identifiers
python3 scripts/redteam_audit.py                                      # static red-team checks
uv run --with z3-solver python3 formal/z3check/check.py               # SMT proofs + witnesses
lean -DwarningAsError=true formal/lean/Proof.lean                     # Lean 4 proofs
uvx semgrep --no-git-ignore --config formal/semgrep/omarchy-benchjack.yaml --severity ERROR --error runners/ suites/
# add --x-ignore-semgrepignore-files to scan the tests/ directories too (Semgrep skips them by default)
```

### 4. Run an agent

```bash
# Hosted CLI agents. Containers run on the local Docker daemon by default.
python3 runners/harbor_cli_bench.py --suite v4-hard --agent claude --model claude-haiku-5-5 --label claude_haiku5_5
python3 runners/harbor_cli_bench.py --suite v4-hard --agent codex  --model gpt-6-luna       --label gpt6_luna_codex

# pi agent against any OpenAI-compatible endpoint (needs a pi extension that routes `bash` into $OMARCHY_SBX_PATH)
python3 runners/harbor_cli_bench.py --suite v1-core --agent pi --model my-model --pi-provider my-gateway \
    --pi-extension /path/to/sbx_bash_ext.ts --label pi_my_model

# Remote Docker host over ssh (the remote checkout must be hydrated too)
python3 runners/harbor_cli_bench.py --suite v2-hard --agent claude --model claude-haiku-5-5 --label hard_claude \
    --docker-host ssh://my-docker-box --remote-root /srv/omarchy-bench

# In-process open-weight model, optionally with a LoRA adapter (backend module: see the runner's docstring)
python3 runners/harbor_local_runner.py --suite v3-real --model /models/qwen4-35b-a3b --adapter /ckpt/best --label v3_qwen4

# Native Harbor
harbor run -p suites/v1-core/tasks -a oracle -n 4
```

Each run writes `results/<suite>/<label>_summary.json`, which is meant to be committed.
Per-trial `<label>.jsonl` files and `transcripts/` are git-ignored. Run
`python3 scripts/build_scoreboard.py --markdown` after adding a run (and add the run to
its `SYSTEMS` table).

## Repository layout

```
suites/<suite>/tasks/<task-id>/     task.toml · instruction.md · environment/Dockerfile (+ fixtures) · solution/solve.sh · tests/test.sh
suites/<suite>/manifests/           provenance: upstream repos and commits, splits, oracle/mutation evidence
suites/v2-hard/errata/              errata record for the promoted v2-19 verifier
runners/                            harbor_cli_bench.py · harbor_local_runner.py · antigravity_task_bridge.py · validate_harbor_bench.py · isolated_verifier.py · traps.py
scripts/                            prepare_toolchains.sh · hydrate_checkouts.sh · build_scoreboard.py · verify_disjoint_from_rl.py · scan_repo_hygiene.py · git_stage_all.sh · redteam_audit.py · env_audit.py
formal/                             z3check/check.py · lean/Proof.lean · semgrep/omarchy-benchjack.yaml
tests/                              hardening unit + exploit tests
results/<suite>/*_summary.json      compact per-run summaries; results/scoreboard.{json,csv}
audit/                              disjointness, hygiene and structure reports
```

> [!WARNING]
> **Commit with `scripts/git_stage_all.sh`, not a bare `git add -A`.** Some vendored
> upstream repositories inside task environments ship their own `.gitignore` (Shibumi-Shell
> ignores `docs/mockups/`, yay ignores `.vscode/`). Nested rules override the root
> `.gitignore`, so `git add -A` silently drops about 50 environment files. The script
> force-adds task content, refuses to run while hydrated assets are present, and checks
> that no staged blob is over 45 MB.

## Audits

All three reports are reproducible from the scripts above.

### Disjointness audit

`python3 scripts/verify_disjoint_from_rl.py --rl-root ../omarchy-rl-gym` →
[`audit/disjointness_report.json`](audit/disjointness_report.json)

| Check | Result |
|---|---|
| Task ID overlap (release IDs, task_ids, family names, bare slugs) | **0** |
| Exact prompt SHA-256 overlap, raw and normalized, vs 100 RL release tasks | **0** |
| Max normalized 8-gram Jaccard vs RL release (14,300 pairs): char / word | **0.049 / 0.000** |
| Pairs sharing any 8-word span; longest common token run | **0; 0 tokens** |
| Same checks vs 600 procedural samples from all 50 RL families (85,800 pairs) | **0 exact; max Jaccard 0.050; 0 shared 8-word spans** |
| omarchy-rl firewall: pinned manifest verified, bench IDs and prompt hashes listed | **143/143, 143/143** |
| Firewall blocks every bench prompt / allows every RL release prompt | **143/143 blocked, 100/100 allowed** |

### Hygiene and structure

- `python3 scripts/scan_repo_hygiene.py` → [`audit/hygiene_report.json`](audit/hygiene_report.json):
  0 files over 45 MB (the largest is 9.7 MiB), 0 credentials, 0 operator paths or
  hostnames, 0 non-fixture emails or private IPs. The reserved-range IPs and placeholder
  credentials it reports come from synthetic test fixtures and vendored upstream sources,
  and are listed in the report.
- Size: about 375 MiB working tree and an estimated **144 MiB packed git history**
  (`git gc --aggressive`). Duplicate blobs only occur inside vendored upstream trees, and
  git stores each of them once.
- `python3 runners/validate_harbor_bench.py --out audit/structure_report.json` →
  [`audit/structure_report.json`](audit/structure_report.json): 143/143 tasks valid,
  0 duplicate names or IDs.

## License

The original benchmark material is MIT-licensed (see [LICENSE](LICENSE)). Vendored
upstream projects inside task environments keep their own licenses.

See [BENCHMARK_CARD.md](BENCHMARK_CARD.md) for methodology, taxonomy, the grading
contract and known limitations.
