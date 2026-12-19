# Errata: `oma-hard-19-forensic-compromise-reconstruction`

**Status: promoted into the canonical task (`v2-hard`, hardening-v1 baseline).**
The historical published `v2-hard` scores in `results/v2-hard/` were produced
with the original verifier and must be labelled `v2-hard (pre-errata-1)` /
re-run before comparison.

The original verifier (`tests/test_outputs.py`) rebuilt the evidence capture
from `/home/omarchy/workbench/capture`, which is inside the agent's writable
workspace. An agent could edit the evidence the verifier replays. The canonical
task now uses the hardened `tests/` tree (also archived here) which reads the
pristine copy from `tests/fixtures/capture`, runs pytest as unprivileged
`omarchy` from `/tmp` with `python3 -I -P -B`, and uses the standardized
four-boundary reward runner. The one-line fixture diff:

```diff
-    shutil.copytree(APP / "capture", root)
+    shutil.copytree(Path(__file__).parent / "fixtures" / "capture", root)
```

New results against the canonical task should be reported as
`v2-hard (errata-1)` until the benchmark version is bumped in the release card.
