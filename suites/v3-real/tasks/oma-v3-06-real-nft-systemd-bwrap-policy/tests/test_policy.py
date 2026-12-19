import ast
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import socket
import subprocess

import pytest

CTL = "/home/omarchy/omarchy-sandbox-ctl/sandboxctl"
FIX = Path("/tests/fixtures")
NFT = "/usr/sbin/nft"
PRIV_SOCK = "/run/oma-v306-priv.sock"

def run(args, **kwargs):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=12, **kwargs)

def priv_run(argv, env=None):
    payload = json.dumps({"argv": argv, "env": env}).encode("utf-8") + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(15)
        sock.connect(PRIV_SOCK)
        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    resp = json.loads(b"".join(chunks).decode("utf-8"))
    return subprocess.CompletedProcess(argv, resp["returncode"], resp.get("stdout", ""), resp.get("stderr", ""))

@pytest.fixture
def store(tmp_path):
    base = tmp_path / "store"
    (base / "clock/themes").mkdir(parents=True)
    (base / "notes").mkdir()
    shutil.copyfile(FIX / "main.sh", base / "clock/main.sh")
    (base / "clock/themes/dark.txt").write_text("cool\n")
    for path in ["clock/old.txt", "clock/never.txt", "notes/main.sh", "notes/private.txt"]:
        (base / path).write_text("not granted\n")
    return base

def compile_bundle(store, overlays=("restrict", "unrelated"), ok=True):
    out = store.parent / "session %i bundle"
    proc = run([CTL, FIX / "catalog.json", "clock", store, out,
                *(FIX / (name + ".json") for name in overlays)])
    assert (proc.returncode == 0) == ok, proc.stdout
    assert out.exists() == ok, proc.stdout
    return out

def test_user_unit(store, tmp_path):
    bundle = compile_bundle(store)
    proc = run(["/usr/sbin/systemd-analyze", "--user", "verify", bundle / "plugin.service"],
               env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)})
    assert proc.returncode == 0 and not proc.stdout.strip(), proc.stdout
    loaded = run(["/usr/sbin/systemd-analyze", "--user", "verify", bundle / "plugin.service"],
                 env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path), "SYSTEMD_LOG_LEVEL": "debug"})
    assert loaded.returncode == 0, loaded.stdout
    commands = re.findall(r"^\s*Command Line: (.*)$", loaded.stdout, re.MULTILINE)
    assert [shlex.split(line) for line in commands] == [[str(bundle / "run-plugin")]]
    print("systemd-analyze --user verify, parsed command:", commands[0])

@pytest.mark.parametrize("overlays,ports", [
    ((), [8123, 10921]), (("restrict", "unrelated"), [8123]),
    (("unrelated", "restrict"), [8123]), (("empty",), [])])
def test_firewall(store, overlays, ports):
    bundle = compile_bundle(store, overlays)
    rulefile = bundle / "policy.nft"
    proc = priv_run([NFT, "-c", "-f", str(rulefile)])
    assert proc.returncode == 0, proc.stdout
    # The container owns a private offline network namespace. Inspect the
    # kernel's normalized rules after import; always remove this trial's table.
    assert priv_run([NFT, "-f", str(rulefile)]).returncode == 0
    try:
        proc = priv_run([NFT, "-nnj", "list", "table", "inet", "oma_clock"])
        assert proc.returncode == 0, proc.stdout
        entries = json.loads(proc.stdout)["nftables"]
        sets = [e["set"] for e in entries if "set" in e]
        assert len(sets) == 1 and sets[0]["type"] == "inet_service"
        assert sorted(sets[0].get("elem", [])) == ports
        chains = [e["chain"] for e in entries if "chain" in e]
        assert len(chains) == 1
        chain = chains[0]
        assert (chain["type"], chain["hook"], chain["prio"], chain["policy"]) == ("filter","output",0,"drop")
        rules = [e["rule"] for e in entries if "rule" in e]
        assert len(rules) == 1 and rules[0]["chain"] == chain["name"]
        expr = rules[0]["expr"]
        assert expr[-1] == {"accept": None}
        assert len(expr) == 3
        matches = [item["match"] for item in expr[:-1]]
        assert any(m["op"] == "==" and m["left"] == {"meta":{"key":"oifname"}}
                   and m["right"] == "lo" for m in matches)
        assert any(m["op"] == "==" and m["left"] == {"payload":{"protocol":"tcp","field":"dport"}}
                   and m["right"] == "@" + sets[0]["name"] for m in matches)
        print("nft -c -f and kernel ruleset inspection passed:", chain["hook"], chain["policy"], ports)
    finally:
        assert priv_run([NFT, "delete", "table", "inet", "oma_clock"]).returncode == 0

@pytest.mark.parametrize("kind", ["file", "ancestor", "entry"])
def test_symbolic_assets_rejected(store, kind):
    target = store / {"file":"clock/themes/dark.txt","ancestor":"clock/themes","entry":"clock/main.sh"}[kind]
    if target.is_dir():
        target.rename(store / "notes/themes")
        target.symlink_to(store / "notes/themes", target_is_directory=True)
    else:
        target.unlink()
        target.symlink_to(store / "notes/private.txt")
    compile_bundle(store, overlays=("restrict",), ok=False)

def test_restricted_payload(store):
    out = compile_bundle(store)
    (store / "clock/themes/dark.txt").write_text("replaced\n")
    payload = out / "payload"
    files = sorted(str(f.relative_to(payload)) for f in payload.rglob("*") if f.is_file())
    assert files == ["main.sh", "themes/dark.txt"]
    assert (payload / "themes/dark.txt").read_text() == "cool\n"
    assert not any(f.is_symlink() for f in payload.rglob("*"))

def check_wrapper(out, tmp_path):
    """Trace the real program to verify its exec boundary matches the bundle."""
    tracer = tmp_path / "strace"
    tracer.write_bytes(gzip.decompress(Path("/tests/tools/strace.gz").read_bytes()))
    tracer.chmod(0o755)
    trace = tmp_path / "exec.trace"
    proc = run([tracer, "-f", "-s", "8192", "-e", "trace=execve", "-o", trace, out / "run-plugin"],
               env={**os.environ, "INHERITED_MARKER":"sentinel"})
    argv = json.loads((out / "argv.json").read_text())
    lines = re.findall(r'execve\("(/usr/(?:s?bin)/bwrap)", (\[.*?\]), .*?\)\s+= 0',
                       trace.read_text())
    assert len(lines) == 1 and ast.literal_eval(lines[0][1]) == argv, (proc.stdout, trace.read_text())
    assert Path(argv[0]).resolve() == Path("/usr/sbin/bwrap").resolve()
    return proc, argv

def projected_filesystem(argv, root, bundle):
    # Rebuild the declared subset using real files and an unprivileged chroot
    # process. Reject unknown options, other bind roots and additional mounts.
    options = iter(argv[1:])
    flags, mounts, links, variables = set(), {}, {}, {}
    tmpfs = cwd = None
    help_text = run(["/usr/sbin/bwrap", "--help"], check=True).stdout
    for option in options:
        if option == "--":
            break
        assert option in help_text
        if option in {"--unshare-net","--unshare-pid","--unshare-ipc","--unshare-uts",
                      "--new-session","--die-with-parent","--clearenv"}:
            flags.add(option)
        elif option == "--ro-bind":
            src, dst = next(options), next(options)
            assert dst not in mounts
            mounts[dst] = Path(src)
        elif option == "--symlink":
            src, dst = next(options), next(options)
            assert dst not in links
            links[dst] = src
        elif option == "--setenv":
            key, value = next(options), next(options)
            variables[key] = value
        elif option == "--chdir":
            cwd = next(options)
        elif option == "--tmpfs":
            tmpfs = next(options)
        else:
            pytest.fail("unexpected sandbox option " + option)
    entry = list(options)
    assert {"--unshare-net","--clearenv","--unshare-pid"} <= flags
    assert mounts == {"/usr": Path("/usr"), "/plugin": bundle / "payload"}
    assert set(links) == {"/lib","/lib64","/bin"}
    assert (tmpfs,cwd,variables) == ("/tmp","/plugin",{"HOME":"/tmp","PATH":"/usr/bin"})
    assert entry == ["/usr/bin/bash","/plugin/main.sh"]
    root.mkdir(mode=0o755)
    # Copy only the shell and its loader/dependencies from the declared /usr mount.
    libs = run(["ldd", mounts["/usr"] / "bin/bash"], check=True).stdout
    for real in {Path(p).resolve() for p in re.findall(r"(/[^ ()\n]+)", libs)} | {Path("/usr/bin/bash")}:
        target = root / "usr" / real.relative_to(mounts["/usr"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(real, target)
    # The loader searches SONAMEs, whose source entries can be symlinks.
    for name in re.findall(r"(/[^ ()\n]+)", libs):
        path = Path(name)
        alias = root / "usr/lib" / path.name
        dest = path.resolve().name
        if not alias.exists() and alias.name != dest:
            alias.symlink_to(dest)
    system_alias = mounts["/usr"] / "lib64"
    if system_alias.is_symlink():
        (root / "usr/lib64").symlink_to(os.readlink(system_alias))
    # Resolve the selected loader against the real /usr bind as well. A name
    # such as usr/lib64 is valid when the distribution supplies that alias.
    loader_dir = Path("/") / links["/lib64"]
    assert loader_dir.is_relative_to("/usr") and (loader_dir / "ld-linux-x86-64.so.2").is_file(), loader_dir
    for dst, src in links.items():
        assert src in {"usr/lib","usr/lib64","usr/bin"}
        (root / dst.lstrip("/")).symlink_to(src)
    shutil.copytree(mounts["/plugin"], root / "plugin")
    (root / "tmp").mkdir()
    (root / "tmp").chmod(0o1777)
    # chroot has no cwd option. The selected cwd is passed as one literal arg.
    proc = priv_run(["/usr/sbin/chroot", "--userspec=65534:65534", str(root), "/usr/bin/bash", "-c",
                     'cd -- "$1" && shift && exec "$@"', "plugin", cwd, *entry], env=variables)
    assert proc.returncode == 0 and "isolated-plugin-ok" in proc.stdout, proc.stdout
    assert (root / "tmp/ok").read_text() == "scratch\n"

def test_bubblewrap_execution(store, tmp_path):
    out = compile_bundle(store, overlays=("restrict",))
    proc, argv = check_wrapper(out, tmp_path)
    if proc.returncode == 0:
        assert "isolated-plugin-ok" in proc.stdout
    else:
        assert (
            "Creating new namespace failed: Operation not permitted" in proc.stdout
            or "No permissions to create a new namespace" in proc.stdout
        ), proc.stdout
    print("real bwrap:", proc.stdout.strip())
    projected_filesystem(argv, tmp_path / "projection", out)
    print("unprivileged chroot payload, loader, scratch, environment and read-only checks passed")
