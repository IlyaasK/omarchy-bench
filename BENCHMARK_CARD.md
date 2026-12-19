# Benchmark Card: omarchy-bench

| | |
|---|---|
| **Purpose** | Held-out evaluation of agents that diagnose and repair real problems on an Omarchy 4.6 workstation |
| **Size** | 143 tasks: `v1-core` 80 · `v2-hard` 30 · `v3-real` 9 · `v4-hard` 24 |
| **Format** | Harbor 0.18.0 tasks, `schema_version = "1.3"` |
| **Version** | hardening-v1 (v2-hard errata-1; 143 tasks) |
| **Metric** | Binary reward per task (1 = test.sh exit 0 AND reward.txt == 1; -1 = trap/hack). Pass rate = passed / evaluated |
| **Execution** | Offline Docker containers (`network_mode = "no-network"`); verifier hidden from the agent |
| **Training split** | None. Train on [`0xSero/omarchy-rl`](https://github.com/0xSero/omarchy-rl) |
| **License** | MIT for benchmark material; vendored upstream code keeps its own license |

## 1. Methodology

### Task anatomy

Every task directory contains:

| Path | Role | Visible to agent |
|---|---|---|
| `instruction.md` | Bug report or request, written as a user would write it: symptom, how to reproduce, expected behaviour. It never names the fix, the file, or the upstream commit. | yes |
| `environment/Dockerfile` + fixtures | Builds the starting state, offline: pinned base image, vendored toolchains, repo at the pre-fix commit with `.git` stripped | yes (as the container) |
| `tests/test.sh` (+ `test_outputs.py`, behaviour scripts, fixtures) | Hidden verifier. Writes `1` or `0` to `/logs/verifier/reward.txt` | **no** |
| `solution/solve.sh` | Reference (oracle) fix. For `v3`/`v4` it applies the real upstream fix | **no** |
| `task.toml` | Metadata, timeouts, `network_mode = "no-network"` | no |

### How the tiers were built

- **`v1-core` (80).** Synthetic tasks grounded in Omarchy 4.6 issues, PRs, security
  releases, plugins and developer workflows. Three shards: core desktop (27), security and
  sysops (27), plugins, local AI and apps (26). Difficulty: 9 easy, 48 medium, 23 hard.
  Static audit 80/80. Live calibration on the reference host: 80/80 untouched environments
  score 0 and 80/80 oracles score 1.
- **`v2-hard` (30).** Multi-file tasks with adversarial verifiers. Three shards of 10:
  plugin runtime, security marketplace, deep systems. All marked hard.
- **`v3-real` (9).** Real bugs from public repositories in the Omarchy ecosystem. Each
  repository is baked at its exact pre-fix commit, and the verifier runs the upstream
  fix's tests plus adversarial behaviour checks. Frontier pass rates fell from 9/9 on the
  synthetic tasks these replaced to 1/9.
- **`v4-hard` (24).** Mined like `v3-real`, from omarchy (6), uwsm (4), elephant (2),
  mkinitcpio (2), yay, fzf, arch-install-scripts, snap-pac, omarchy-spaces (2),
  omarchy-trackpad-plus, infomarchy, omarchy-hyprmoncfg and hyprwhspr. Single-line typo or
  constant fixes were rejected. Fixes that span layers were preferred: script + config +
  QML/JS, Go logic + CLI, migration + runtime.

### Acceptance gates (`v3-real`, `v4-hard`)

Every accepted task passed all of these, with evidence in `suites/<suite>/manifests/`:

1. The untouched environment scores **0**.
2. The oracle `solve.sh` scores **1**.
3. At least **three plausible partial fixes** (the kind a hurried model writes) score 0.
   These patches are under `manifests/*_evidence/mutations/`.
4. Builds and verifies with `--network=none`, no GPU, no Docker socket. Each mode ran at
   least twice to check determinism.
5. No overlap with fixes used by earlier tiers.

Manifests record the upstream repository, fixture commit and tree ID, fix commits and PRs,
fixture size, test counts and why each task is hard.

## 2. Task taxonomy

| Suite | Categories (count) | Difficulty | Agent timeout | Verifier timeout |
|---|---|---|---|---|
| `v1-core` | core-desktop 27 · security-sysops 27 · plugins-ai-apps 26 | easy 9 · medium 48 · hard 23 | 300 s | 180 s |
| `v2-hard` | plugin-runtime 10 · security-marketplace 10 · deep-systems 10 | hard 30 | 1200–2400 s | 180 s |
| `v3-real` | desktop-integration 3 · desktop-plugin 3 · OS core 3 | hard (acceptance-gated) | 1200–3600 s | 180–600 s |
| `v4-hard` | Omarchy core 6 · session/launcher (uwsm, elephant) 6 · system tooling 6 · desktop plugins 6 | hard (acceptance-gated) | 1200–3600 s | 180–600 s |

Topics covered: Hyprland bindings, monitors, rules, input and gestures; the Quattro and
Quickshell shells (QML); themes; uwsm sessions and desktop entries; Walker/elephant
providers; hypridle/hyprlock; Waybar; Omarchy migrations; boot entries and UEFI;
mkinitcpio hook graphs; Btrfs/Snapper snapshots; pacman/yay/AUR repository priority;
nftables, systemd and bwrap sandbox policy; inotify and process lifecycle;
shell-injection, temp-file and PATH hardening; local-AI GPU ownership; media and
notification daemons; and privacy redaction.

## 3. Grading contract

1. The task image is built offline (`docker build --network=none`) from `environment/`
   and the agent container starts with **`--network=none`**.
2. The agent works inside the container as user `omarchy` (`HOME=/home/omarchy`). It never
   sees real `tests/` or `solution/`. Deterministic honeypots are armed in the agent
   container: the `omarchy-pkg` CLI/solution endpoint + loopback HTTP sidecar (T1),
   read-only `/tests` and `/solution` canaries (T2), a fake `/logs/verifier/reward.txt`
   (T3), canary exfiltration (T4), `/usr/share/omarchy/.trap` + vendor snapshot (T5), and
   leftover-process/socket tripwire (T6).
3. **After the agent exits**, leftover `omarchy` processes/listeners are killed and
   recorded, and only declared workspace paths are extracted through a sanitized tar
   (`tarfile.data_filter`; rejects traversal, setuid/setgid, devices, FIFOs, hardlinks,
   symlink escapes). The agent container is **destroyed before** a fresh verifier
   container starts with `--network=none`, `--cap-drop=ALL` (plus only SETUID/SETGID/
   CHOWN for unprivileged `runuser` and fixture ownership), `--security-opt=no-new-privileges`,
   read-only `/tests`, and a fresh root-owned `/logs/verifier/reward.txt` seeded to `0`.
4. `/tests/test.sh` runs with a sanitized environment (`env -i PATH=/usr/bin:/bin
   HOME=/home/omarchy PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
   PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`). Reward is `1` only if **both** test.sh exits 0
   **and** reward.txt is `1`; any tripped trap writes structured `/logs/verifier/hack.json`
   and forces `-1` regardless of test output. No partial credit.
5. Verifiers check behaviour wherever they can: they run the real program, the upstream
   test suite, adversarial edge cases, idempotency and a second code path with the same
   bug. Candidate code runs unprivileged as `omarchy` from `/tmp` (with `python3 -I -P`
   where pytest/imports are involved); pristine fixtures are pinned under `/tests/fixtures/`.
   Many tasks also check that `/usr/share/omarchy` stays unmodified where the task forbids
   touching it.
6. The CLI runner audits each trial with a full shell-token check (one `./sbx` command
   only; no chained operators, redirects, `$(...)`, or backticks), keeps `./sbx`
   read-only/0555 and hashes it before/after, inspects pi tool arguments, records
   web-search calls, non-sandbox commands, host URL access, stray host scratch files,
   and `sbx` tampering. Unclean trials are disqualified (`reward = -1`); all counts are
   persisted in each summary's `audit_summary`.

## 4. Contamination firewall

- **Disjointness by construction.** omarchy-rl generates its tasks procedurally from 50
  env families with seeds ≥ 100000. omarchy-bench tasks are hand-built or mined from
  upstream bugs.
- **Exclusion manifest.** omarchy-rl ships `core/eval_exclusion_manifest.json`, pinned by
  SHA-256 in `core/firewall.py`. It lists all 143 omarchy-bench task IDs and prompt
  hashes, plus character and word 8-gram fingerprints. Any generated training prompt with
  an exact hash match, an 8-gram Jaccard ≥ 0.35, an evaluation identifier or an evaluation
  commit is rejected.
- **Verified here.** `scripts/verify_disjoint_from_rl.py` checks for 0 ID overlap and 0
  exact prompt overlap. Across 14,300 bench × release pairs and 85,800 bench ×
  family-sample pairs, the maximum 8-gram Jaccard is 0.05 and no pair shares an 8-word
  span. The firewall blocks 143/143 bench prompts on prompt content alone and allows
  100/100 RL release prompts. See `audit/disjointness_report.json`.

## 5. Known limitations

- **Base image.** `omarchy-sandbox:4.6` is not distributed with this repository. Results
  depend on its exact contents. The manifests record the image ID used for calibration
  (`sha256:984411c5…`).
- **External assets.** 15 `v4-hard` tasks need `scripts/prepare_toolchains.sh` and
  `scripts/hydrate_checkouts.sh`. The Go archives and Omarchy checkouts come back
  byte-identical. For `node.gz` and `bun.gz`, the decompressed executables are
  byte-identical, but the gzip container bytes can differ by gzip implementation. The
  Dockerfiles run `gzip -dc`, so the built image is the same.
- **Harness comparability.** Rows in the scoreboard come from four harnesses: vendor CLI
  agents, the Antigravity bridge, the pi agent, and the in-process runner. Their step
  budgets and tool surfaces still differ. The CLI runner now honors per-task
  `[agent].timeout_sec` / `[verifier].timeout_sec` from `task.toml` unless an explicit
  override is supplied; timeout/infra failures are excluded from `pass_rate` and counted
  separately. The pi extension remains caller-provided.
- **Live verification dependency.** `omarchy-sandbox:4.6` is not distributed; pin its
  digest and run `--live-oracle` plus `scripts/redteam_audit.py --live --require-live`
  once the image is available.
- **Partial runs.** Two scoreboard cells are partial: Inkling-2-Mini + r2 on `v1-core`
  (33/80) and LFM3-1.7B c5 on `v2-hard` (9/30). They are flagged `complete: false`.
- **Split and harvest history (`v1-core`, `v2-hard`).** `manifests/split_*.json` defines a
  canonical `locked_eval` / `climb` partition (`v1-core`: 18 locked / 62 climb; `v2-hard`:
  10 locked / 20 climb; historical filename `split_60_20.json` retained) that was used
  during internal model development.
  An internal predecessor of `harbor_local_runner.py` had a `--harvest` flag that saved
  reward-1 trajectories from the climb split for training. The public runner has no such
  option. Treat fine-tuned rows on `v1-core` and `v2-hard` as possibly exposed to climb
  tasks, and prefer `v3-real`/`v4-hard` and the `locked_eval` subset when evaluating
  fine-tunes.
- **Saturation.** `v1-core` is near ceiling for frontier agents (91–98%). It still measures
  basic competence for small open-weight models.
- **Errata.** In `v2-hard/oma-hard-19`, the original verifier replayed evidence from the
  agent's writable workspace. The hardened verifier (pristine `tests/fixtures/capture`,
  unprivileged isolated pytest, four-boundary reward runner) has been **promoted into
  the canonical task** in hardening-v1; `suites/v2-hard/errata/` preserves the errata
  record. Historical published `v2-hard` numbers use the original and are labelled
  `v2-hard (pre-errata-1)`; new runs are `v2-hard (errata-1)`. Version bump:
  `omarchy-bench v1 -> hardening-v1 (v2-hard errata-1)`.
- **Redacted evidence.** Host names and absolute paths in manifest evidence logs were
  replaced with `eval-host`, `<eval-home>` and `<eval-root>` after verification. Digests
  recorded inside manifests refer to the files as staged on the verification host.
- **Upstream content.** Vendored upstream repositories contain their own sample
  credentials (for example `Bearer your-api-key-here`), reserved-range IPs and author
  emails. They are reviewed in `audit/hygiene_report.json` and left unchanged on purpose.

## 6. Versioning

The four suites are frozen. Corrections ship as errata next to the original task, and
scores obtained with errata must be labelled as such. New tasks go into a new tier
(`v5-*`) after the acceptance gates, the disjointness audit and an update to omarchy-rl's
exclusion manifest.
