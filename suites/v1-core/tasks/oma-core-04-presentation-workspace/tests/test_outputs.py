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


def test_effective_lua_configuration():
    import secrets
    nonce = "OMA_LUA_" + secrets.token_hex(16)
    script = r"""
local __assert, __pairs, __type, __out = assert, pairs, type, io.stdout
local __raw_write = __out.write
local function __write(s) return __raw_write(__out, s) end
local config = {}
local function merge(dst, src)
  for k, v in __pairs(src) do
    if __type(v) == "table" and __type(dst[k]) == "table" then merge(dst[k], v)
    else dst[k] = v end
  end
end
hl = { config = function(values) merge(config, values) end }
dofile(".config/hypr/looknfeel.lua")
__assert(config.general.gaps_in == 0 and config.general.gaps_out == 0)
__assert(config.general.border_size == 1 and config.general.layout == "scrolling")
__assert(config.decoration.rounding == 6 and config.animations.enabled == false)
__write("__OMA_SENTINEL__=" .. "__NONCE__" .. "\n")
""".replace("__NONCE__", nonce)
    assert os.geteuid() != 0, "lua evaluator must run unprivileged"
    r = subprocess.run(["lua", "-"], cwd=HOME, text=True, capture_output=True, input=script)
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().splitlines()[-1] == "__OMA_SENTINEL__=" + nonce
