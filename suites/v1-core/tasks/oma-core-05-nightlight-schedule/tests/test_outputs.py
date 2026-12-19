from pathlib import Path
import os
import re
import subprocess

HOME = Path("/home/omarchy")


def test_usr_share_omarchy_intact():
    check = subprocess.run(
        ["pacman", "-Qkk", "omarchy"], text=True, capture_output=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert re.search(r"^omarchy: [1-9][0-9]* total files, 0 altered files$", check.stdout, re.M)


def test_solar_profiles():
    config = (HOME / ".config/hypr/hyprsunset.conf").read_text()
    config = re.sub(r"#[^\n]*", "", config)
    blocks = re.findall(r"profile\s*\{([^{}]*)\}", config)
    assert not re.sub(r"profile\s*\{[^{}]*\}", "", config).strip()
    profiles = []
    for block in blocks:
        pairs = [line.split("=", 1) for line in block.splitlines() if line.strip()]
        profile = {k.strip(): v.strip() for k, v in pairs}
        assert len(profile) == len(pairs)
        profiles.append(profile)
    assert sorted(profiles, key=lambda p: p["time"]) == [
        {"time": "06:30", "identity": "true"}, {"time": "21:15", "temperature": "3800"}
    ]

def test_effective_lua_configuration():
    import secrets
    nonce = "OMA_LUA_" + secrets.token_hex(16)
    script = r"""
local __assert, __out = assert, io.stdout
local __raw_write = __out.write
local function __write(s) return __raw_write(__out, s) end
local starts = {}
o = { launch_on_start = function(cmd) starts[cmd] = (starts[cmd] or 0) + 1 end }
dofile(".config/hypr/autostart.lua")
__assert(starts["hyprsunset"] == 1 and starts["clipboard-sync"] == 1)
__write("__OMA_SENTINEL__=" .. "__NONCE__" .. "\n")
""".replace("__NONCE__", nonce)
    assert os.geteuid() != 0, "lua evaluator must run unprivileged"
    r = subprocess.run(["lua", "-"], cwd=HOME, text=True, capture_output=True, input=script)
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().splitlines()[-1] == "__OMA_SENTINEL__=" + nonce
