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


def test_saved_overrides():
    folder = HOME / ".local/state/omarchy/workspace-layouts"
    assert {p.name for p in folder.glob("*.lua")} == {"4.lua", "7.lua", "9.lua"}
    assert (folder / "9.lua").read_text() == '-- Leave the tablet canvas floating.\no.workspace_mode({ workspace = "9", mode = "floating" })\n'

def test_effective_lua_configuration():
    import secrets
    nonce = "OMA_LUA_" + secrets.token_hex(16)
    script = r"""
local __assert, __pairs, __tostring, __out = assert, pairs, tostring, io.stdout
local __raw_write = __out.write
local function __write(s) return __raw_write(__out, s) end
for id, mode in __pairs({ ["4"]="scrolling", ["7"]="floating", ["9"]="floating" }) do
  local called = 0
  o = { workspace_mode = function(spec)
    called = called + 1
    __assert(__tostring(spec.workspace) == id and spec.mode == mode)
  end }
  dofile(".local/state/omarchy/workspace-layouts/" .. id .. ".lua")
  __assert(called == 1)
end
__write("__OMA_SENTINEL__=" .. "__NONCE__" .. "\n")
""".replace("__NONCE__", nonce)
    assert os.geteuid() != 0, "lua evaluator must run unprivileged"
    r = subprocess.run(["lua", "-"], cwd=HOME, text=True, capture_output=True, input=script)
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().splitlines()[-1] == "__OMA_SENTINEL__=" + nonce
