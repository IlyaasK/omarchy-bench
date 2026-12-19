#!/usr/bin/env python3
"""Repository hygiene audit: blob sizes, junk files, secrets, personal paths, emails and private IPs.

Fails (exit 1) on any of:
  - a file over 45 MB, or junk (.DS_Store, __pycache__, *.pyc, raw results/*.jsonl, transcripts, logs/)
  - a credential-shaped string (OpenAI/Anthropic/GitHub/HF/Google/AWS/Slack tokens, private keys,
    Bearer tokens) that is not an obvious placeholder
  - an operator-identifying path or hostname anywhere in the repository
  - a non-fixture email address or private IPv4 address outside task content

Findings that are legitimate benchmark content are reported but do not fail:
  - private IPs and reserved-TLD emails used as synthetic fixtures inside suites/*/tasks/**
    and in mutation patches
  - author emails in vendored upstream sources and licenses (public upstream content)
  - placeholder credentials in upstream docs and tests

Small archives inside task environments (*.tar.gz up to 20 MB) are scanned for
operator-identifying strings as well.

Usage:  python3 scripts/scan_repo_hygiene.py [--out audit/hygiene_report.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tarfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".cache"}
MAX_BYTES = 45 * 1024 * 1024
WARN_BYTES = 10 * 1024 * 1024

# Built from fragments so this file does not match its own patterns.
_U, _S = "/Us" + "ers/", "se" + "ro"
OPERATOR = re.compile("|".join([
    re.escape(_U + _S), re.escape("/home/" + _S), re.escape(_S + "-omarchy"),
    re.escape(".t3/" + "scratch"), re.escape(_S + "@"),
]), re.I)
ANY_MAC_HOME = re.compile(re.escape(_U) + r"[A-Za-z0-9._-]+")
SECRETS = {
    "openai_key": r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}",
    "anthropic_key": r"\bsk-ant-[A-Za-z0-9_-]{20,}",
    "github_token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{20,}",
    "huggingface_token": r"\bhf_[A-Za-z0-9]{30,}",
    "google_api_key": r"\bAIza[0-9A-Za-z_-]{35}",
    "aws_access_key": r"\bAKIA[0-9A-Z]{16}\b",
    "slack_token": r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
    "private_key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "bearer_token": r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}",
    "password_assignment": r"(?i)\b(?:password|passwd|api[_-]?key|secret[_-]?key|auth[_-]?token)\b\s*[:=]\s*['\"][^'\"\s]{8,}['\"]",
}
SECRETS = {k: re.compile(v) for k, v in SECRETS.items()}
PLACEHOLDER = re.compile(r"your|example|placeholder|dummy|fake|test|xxxx|changeme|redacted|super-secret|localhost|://|<|\$\{|\$[A-Z_]", re.I)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
EMAIL_BENIGN = re.compile(
    r"@(?:[\w.-]*\.)?(?:example\.(?:com|org|net)|example|test|invalid|localhost|local)\b"
    r"|noreply|no-reply|users\.noreply\.github\.com"
    r"|@[\w-]+\.(?:service|timer|target|socket|mount|path|slice|scope|device)\b", re.I)
PRIVATE_IP = re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
                        r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b")


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def is_task_content(r: str) -> bool:
    return bool(re.match(r"suites/[^/]+/tasks/", r)) or "/mutations/" in r


def is_upstream_vendored(r: str) -> bool:
    return bool(re.match(r"suites/[^/]+/tasks/[^/]+/environment/[^/]+/", r)) or bool(
        re.search(r"[^/]*(?:COPYING|LICEN[CS]E|NOTICE|AUTHORS|copyright)[^/]*$", r, re.I))


def is_placeholder(kind: str, value: str) -> bool:
    """Template, example or digit-free values in upstream docs and tests (real tokens are high-entropy)."""
    secret = re.split(r"[\s:=]+", value, maxsplit=1)[-1]
    if PLACEHOLDER.search(value) or "{" in value:
        return True
    return kind in ("bearer_token", "password_assignment") and not re.search(r"\d", secret)


def walk():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


def scan_text(r: str, text: str, out: dict) -> None:
    for m in OPERATOR.finditer(text):
        out["operator_identifiers"].append({"file": r, "match": m.group(0)})
    for m in ANY_MAC_HOME.finditer(text):
        bucket = "mac_home_paths_fixture" if is_task_content(r) else "mac_home_paths"
        out[bucket].append({"file": r, "match": m.group(0)})
    for kind, rx in SECRETS.items():
        for m in rx.finditer(text):
            placeholder = is_placeholder(kind, m.group(0))
            bucket = "secret_placeholders" if placeholder else "secrets"
            shown = m.group(0)[:40] if placeholder else m.group(0)[:8] + "…"  # never echo a real secret
            out[bucket].append({"file": r, "kind": kind, "match": shown})
    for m in EMAIL.finditer(text):
        e = m.group(0)
        if EMAIL_BENIGN.search(e):
            continue
        bucket = "emails_upstream_public" if is_upstream_vendored(r) else "emails"
        out[bucket].append({"file": r, "match": e})
    for m in PRIVATE_IP.finditer(text):
        bucket = "private_ips_fixture" if is_task_content(r) else "private_ips"
        out[bucket].append({"file": r, "match": m.group(0)})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "audit" / "hygiene_report.json")
    args = ap.parse_args()

    out: dict[str, list] = defaultdict(list)
    sizes, hashes = [], defaultdict(list)
    junk, text_files, binary_files, archives_scanned = [], 0, 0, 0
    for p in walk():
        r = rel(p)
        if r.startswith("audit/"):
            continue  # generated reports
        size = p.stat().st_size
        sizes.append((size, r))
        if p.name == ".DS_Store" or p.suffix == ".pyc" or "/__pycache__/" in f"/{r}" \
                or re.match(r"results/.*\.jsonl$", r) or "/transcripts/" in r or r.startswith("logs/"):
            junk.append(r)
        if size >= 1024 * 1024:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            hashes[h].append(r)
        if size > 20 * 1024 * 1024:
            binary_files += 1
            continue
        data = p.read_bytes()
        if b"\0" in data[:8192]:
            binary_files += 1
            if r.endswith((".tar.gz", ".tgz")) and is_task_content(r):
                archives_scanned += 1
                try:
                    with tarfile.open(p) as tf:
                        for m in tf.getmembers():
                            if m.isfile() and m.size < 5 * 1024 * 1024:
                                blob = tf.extractfile(m).read()
                                if b"\0" not in blob[:8192]:
                                    t = blob.decode("utf-8", "replace")
                                    for mm in OPERATOR.finditer(t):
                                        out["operator_identifiers"].append({"file": f"{r}!{m.name}", "match": mm.group(0)})
                except tarfile.TarError as e:
                    out["archive_errors"].append({"file": r, "error": str(e)})
            continue
        text_files += 1
        scan_text(r, data.decode("utf-8", "replace"), out)

    sizes.sort(reverse=True)
    total = sum(s for s, _ in sizes)
    dupes = {h: v for h, v in hashes.items() if len(v) > 1}
    failures = {
        "files_over_45MB": [r for s, r in sizes if s > MAX_BYTES],
        "junk_files": junk,
        "secrets": out["secrets"],
        "operator_identifiers": out["operator_identifiers"],
        "mac_home_paths": out["mac_home_paths"],
        "emails": out["emails"],
        "private_ips": out["private_ips"],
    }
    report = {
        "schema": "omarchy-bench.hygiene.v1",
        "files": len(sizes),
        "text_files_scanned": text_files,
        "binary_files": binary_files,
        "task_archives_scanned": archives_scanned,
        "total_bytes": total,
        "total_mib": round(total / 2**20, 1),
        "max_file": {"path": sizes[0][1], "bytes": sizes[0][0], "mib": round(sizes[0][0] / 2**20, 2)} if sizes else None,
        "files_over_10MB": [{"path": r, "mib": round(s / 2**20, 2)} for s, r in sizes if s > WARN_BYTES],
        "duplicate_blobs_over_1MB": [{"sha256": h, "paths": v} for h, v in sorted(dupes.items())],
        "failures": {k: len(v) for k, v in failures.items()},
        "failure_details": {k: v[:50] for k, v in failures.items() if v},
        "reviewed_non_failing": {
            "private_ips_fixture": {"count": len(out["private_ips_fixture"]),
                                    "distinct": sorted({x["match"] for x in out["private_ips_fixture"]})},
            "emails_upstream_public": {"count": len(out["emails_upstream_public"]),
                                       "files": sorted({x["file"] for x in out["emails_upstream_public"]})[:50]},
            "secret_placeholders": out["secret_placeholders"][:50],
            "mac_home_paths_fixture": out["mac_home_paths_fixture"][:50],
            "archive_errors": out["archive_errors"],
        },
        "by_top_level": dict(Counter(r.split("/")[0] for _, r in sizes)),
    }
    report["passed"] = not any(failures.values())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(f"[hygiene] files={report['files']} total={report['total_mib']} MiB max={report['max_file']}")
    for k, v in report["failures"].items():
        print(f"  {'PASS' if not v else 'FAIL'}  {k}: {v}")
    rv = report["reviewed_non_failing"]
    print(f"  info  fixture private IPs={rv['private_ips_fixture']['count']} upstream emails={rv['emails_upstream_public']['count']} "
          f"placeholder credentials={len(rv['secret_placeholders'])}")
    print(f"[hygiene] {'PASSED' if report['passed'] else 'FAILED'} -> {rel(args.out.resolve()) if args.out.resolve().is_relative_to(ROOT) else args.out}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
