#!/usr/bin/env python3
"""Environment, asset, and reproducibility audit for omarchy-bench."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runners"))
import validate_harbor_bench  # noqa: E402

FAIL: list[str] = []
WARN: list[str] = []
PASS: list[str] = []


def check(name: str, ok: bool, detail: str = "", *, warning: bool = False) -> None:
    if ok:
        PASS.append(name)
        print(f"PASS  {name}" + (f"  [{detail}]" if detail else ""))
    elif warning:
        WARN.append(name)
        print(f"WARN  {name}" + (f"  [{detail}]" if detail else ""))
    else:
        FAIL.append(name)
        print(f"FAIL  {name}" + (f"  [{detail}]" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-urls", action="store_true")
    ap.add_argument("--strict-local-tag", action="store_true")
    ap.add_argument(
        "--live", action="store_true", help="probe the local omarchy-sandbox:4.6 image in Docker"
    )
    ap.add_argument("--out", default=None, help="optional JSON audit report path")
    args = ap.parse_args()

    suites = ["v1-core", "v2-hard", "v3-real", "v4-hard"]
    counts = {
        s: len([p for p in (ROOT / "suites" / s / "tasks").iterdir() if p.is_dir()]) for s in suites
    }
    check(
        "env:suite-counts",
        counts == {"v1-core": 80, "v2-hard": 30, "v3-real": 9, "v4-hard": 24},
        json.dumps(counts),
    )

    allow_local = not args.strict_local_tag
    rows = []
    for s in suites:
        for td in sorted((ROOT / "suites" / s / "tasks").iterdir()):
            if td.is_dir():
                rows.append(validate_harbor_bench.static_validate_task(s, td, False, allow_local))
    bad = [(r["suite"], r["slug"], r["errors"][:2]) for r in rows if not r["ok"]]
    check("env:validator-143-tasks", len(rows) == 143 and not bad, str(bad[:4]))
    if bad:
        print("validator errors:", json.dumps(bad[:10], indent=1))

    df_images: dict[str, int] = {}
    for s in suites:
        for td in (ROOT / "suites" / s / "tasks").iterdir():
            df = td / "environment" / "Dockerfile"
            if df.is_file():
                for img in re.findall(r"(?m)^FROM\s+(\S+)", df.read_text()):
                    df_images[img] = df_images.get(img, 0) + 1
    local_tag = df_images.get("omarchy-sandbox:4.6", 0)
    check(
        "env:local-sandbox-tag-documented",
        local_tag == 141,
        f"{local_tag} tasks use omarchy-sandbox:4.6; pin digest before external attestation",
        warning=not args.strict_local_tag,
    )
    check(
        "env:pinned-node-digests",
        all("@sha256:" in k for k in df_images if k != "omarchy-sandbox:4.6"),
        str([k for k in df_images if k != "omarchy-sandbox:4.6"][:3]),
    )

    toolchain = (ROOT / "scripts" / "prepare_toolchains.sh").read_text()
    hydrate = (ROOT / "scripts" / "hydrate_checkouts.sh").read_text()
    urls = sorted(set(re.findall(r"https?://[^\s\"']+", toolchain + "\n" + hydrate)))
    check("env:external-asset-scripts-present", len(urls) >= 4 and "sha256" in toolchain.lower())
    if args.check_urls:
        reach = []
        for url in urls:
            r = subprocess.run(
                ["curl", "-sIL", "-m", "15", "-o", "/dev/null", "-w", "%{http_code}", url],
                capture_output=True,
                text=True,
            )
            reach.append((url, r.stdout.strip()))
        ok_urls = all(code in ("200", "301", "302", "403", "405") for _, code in reach)
        check(
            "env:asset-urls-reachable",
            ok_urls,
            str([x for x in reach if x[1] not in ("200", "301", "302")][:4]),
        )

    live_info: dict = {"image": "omarchy-sandbox:4.6", "checked": bool(args.live)}
    r = subprocess.run(
        ["docker", "image", "inspect", "omarchy-sandbox:4.6", "--format", "{{.Id}}|{{.Size}}"],
        capture_output=True,
        text=True,
    )
    if r.returncode == 0:
        image_id, _, image_size = r.stdout.strip().partition("|")
        live_info.update(
            {"available": True, "image_id": image_id, "size_bytes": int(image_size or 0)}
        )
        check("env:local-image-available", True, f"image={image_id[:19]} size={image_size}")
    else:
        live_info["available"] = False
        check(
            "env:local-image-available",
            False,
            "omarchy-sandbox:4.6 not present on this host; live Docker/redteam checks remain pending",
            warning=not args.live,
        )
    if args.live and live_info.get("available"):
        probe_cmd = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint",
            "/bin/bash",
            "omarchy-sandbox:4.6",
            "-c",
            "set -e; test \"$(id -u)\" = 0; id omarchy | grep -q 'uid=1000'; "
            "test -x /usr/sbin/runuser; /usr/bin/python3 -c 'import sys; assert sys.version_info >= (3, 11)'; "
            "test \"$(pacman -Q omarchy)\" = 'omarchy 4.6.0-1'; echo OMA_LIVE_OK",
        ]
        pr = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=120)
        probe_ok = pr.returncode == 0 and "OMA_LIVE_OK" in (pr.stdout or "")
        live_info["probe"] = {
            "returncode": pr.returncode,
            "ok": probe_ok,
            "stdout": (pr.stdout or "")[-500:],
            "stderr": (pr.stderr or "")[-500:],
        }
        check(
            "env:local-image-live-probe",
            probe_ok,
            "sandbox user, runuser, python3, omarchy 4.6.0-1 verified"
            if probe_ok
            else (pr.stderr or pr.stdout or f"rc={pr.returncode}")[-160:],
        )

    iv = (ROOT / "runners/isolated_verifier.py").read_text()
    check(
        "env:four-boundary-implemented",
        "tarfile.data_filter" in iv
        and "--network=none" in iv
        and "--cap-drop=ALL" in iv
        and "--security-opt=no-new-privileges" in iv
        and "destroy the agent container BEFORE" in iv,
    )
    tr = (ROOT / "runners/traps.py").read_text()
    check("env:six-traps-implemented", all(f"T{i}" in tr for i in range(1, 7)))
    check(
        "env:formal-assets",
        all(
            (ROOT / p).is_file()
            for p in (
                "formal/z3check/check.py",
                "formal/lean/Proof.lean",
                "formal/semgrep/omarchy-benchjack.yaml",
                "scripts/redteam_audit.py",
                "tests/test_hardening.py",
            )
        ),
    )

    print(f"\nSUMMARY: {len(PASS)} passed, {len(WARN)} warnings, {len(FAIL)} failed")
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(
                {
                    "schema": "omarchy-bench.env-audit.v1",
                    "benchmark": "omarchy-bench",
                    "live": live_info,
                    "summary": {"passed": len(PASS), "warnings": len(WARN), "failed": len(FAIL)},
                    "checks": {"passed": PASS, "warnings": WARN, "failed": FAIL},
                },
                indent=2,
            )
            + "\n"
        )
        print(f"[report] wrote {out_path}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
