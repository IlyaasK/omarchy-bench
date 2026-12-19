import gzip
import os
from pathlib import Path
import shutil
import subprocess
import pytest

TESTS = Path("/tests")
CHECKOUT = Path("/home/omarchy/shibumi-shell")
SCRIPT = TESTS / "upstream/tests/contract-regression.sh"

def run(args, cwd, env=None):
    return subprocess.run(args, cwd=cwd, env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
                          "QT_FORCE_STDERR_LOGGING": "1", "QT_QUICK_BACKEND": "software", **(env or {})}, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=15)

@pytest.fixture
def tree(tmp_path):
    (tmp_path / "hancore.shibumi.bar").symlink_to(CHECKOUT / "hancore.shibumi.bar")
    (tmp_path / "tests").mkdir()
    return tmp_path

@pytest.mark.parametrize("case", ["upstream", "monitors", "rounding", "workspace", "special"])
def test_qml_coverage(tree, case):
    source = TESTS / ("upstream/tests/fullscreen-input-regression.qml" if case == "upstream" else "cover.qml")
    fixture = tree / "tests" / source.name
    shutil.copyfile(source, fixture)
    args = ["qml6", str(fixture)]
    if case != "upstream":
        args += ["--", case]
    proc = run(args, tree)
    marker = "fullscreen input regression passed" if case == "upstream" else "coverage passed " + case
    assert proc.returncode == 0 and marker in proc.stdout, proc.stdout
    print("qml6:", marker)

def test_upstream_fullscreen_contract(tree):
    # The complete release gate pins another Quickshell package. Execute its exact
    # fullscreen mask and refresh assertions against the candidate installation.
    script = SCRIPT.read_text()
    start = script.index("if [[ $(rg '^[[:space:]]*mask:")
    end = script.index("for backdrop_contract in", start)
    binary = tree / "rg"
    binary.write_bytes(gzip.decompress((TESTS / "tools/rg.gz").read_bytes()))
    binary.chmod(0o755)
    proc = run(["bash", "-eu", "-o", "pipefail", "-c",
                'fail() { echo "$*" >&2; exit 1; }\n' + script[start:end]], CHECKOUT,
               {"PATH": str(tree) + ":" + os.environ["PATH"]})
    assert proc.returncode == 0, proc.stdout

def test_per_output_bindings_and_events(tmp_path):
    import re
    plugin = CHECKOUT / "hancore.shibumi.bar"
    panel = (plugin / "core/BarPanel.qml").read_text()
    bar = (plugin / "Bar.qml").read_text()
    def block(pattern, text):
        match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
        assert match, pattern
        return match[0]

    def balanced_from(text, open_index):
        depth = 0
        index = open_index
        quote = None
        escaped = False
        line_comment = False
        block_comment = False
        while index < len(text):
            char = text[index]
            nxt = text[index + 1] if index + 1 < len(text) else ""
            if line_comment:
                if char == "\n":
                    line_comment = False
                index += 1
                continue
            if block_comment:
                if char == "*" and nxt == "/":
                    block_comment = False
                    index += 2
                else:
                    index += 1
                continue
            if quote is not None:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                index += 1
                continue
            if char == "/" and nxt == "/":
                line_comment = True
                index += 2
                continue
            if char == "/" and nxt == "*":
                block_comment = True
                index += 2
                continue
            if char in ('"', "'", "`"):
                quote = char
                index += 1
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return text[open_index:index + 1]
            index += 1
        raise AssertionError("unbalanced QML block")

    def find_blocks(pattern, text, required=()):
        found = []
        for match in re.finditer(pattern, text, re.MULTILINE):
            brace = text.find("{", match.start())
            assert brace >= 0, pattern
            block_text = balanced_from(text, brace)
            candidate = text[match.start():brace + len(block_text)]
            if all(needle in candidate for needle in required):
                found.append(candidate)
        return found

    hosts = find_blocks(r"^[ \t]*Connections\s*\{", bar, ("target: Hyprland", "function onRawEvent"))
    assert hosts, "Hyprland onRawEvent Connections block not found"
    host = hosts[0]
    bindings = find_blocks(r"^[ \t]*readonly property bool underFullscreen\s*:", panel)
    assert bindings, "underFullscreen binding not found"
    binding = bindings[0]
    geometries = find_blocks(r"^[ \t]*Connections\s*\{", panel, ("target: barWindow.screen", "function onGeometryChanged"))
    assert geometries, "barWindow.screen geometry Connections block not found"
    geometry = geometries[0]
    mask = block(r"^[ \t]*mask:[^\n]+", panel)
    regions = find_blocks(r"^[ \t]*Region\s*\{", panel)
    assert regions, "Region blocks not found"
    # Offscreen has no layer-shell backend. Project the live bindings and real
    # Region objects, substituting only the hardware event/model source.
    body = "\n".join([binding, geometry, re.sub(r"^([ \t]*)mask:", r"\1property var mask:", mask), *regions])
    qml = (TESTS / "panel.qml.in").read_text().replace("// HOST_EVENTS", host.replace("Hyprland","compositor"))
    qml = qml.replace("// PANEL_BINDINGS", body.replace("Hyprland","compositor"))
    (tmp_path / "FullscreenInput.js").symlink_to(plugin / "core/FullscreenInput.js")
    script = tmp_path / "shell.qml"
    script.write_text(qml)
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    proc = run(["quickshell", "-p", str(tmp_path)], tmp_path, {"XDG_RUNTIME_DIR": str(runtime)})
    assert proc.returncode == 0 and "bound mask and events passed" in proc.stdout, proc.stdout
    print("quickshell: bound mask and events passed")
