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


def test_class_rules():
    import secrets
    nonce = "OMA_LUA_" + secrets.token_hex(16)
    script = r"""local __assert, __pairs, __type, __tostring, __out = assert, pairs, type, tostring, io.stdout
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
o = {window = function(selector, effects)
  if __type(selector) == "table" then selector = selector.class end
  if effects.scroll_touchpad then __write(__tostring(selector) .. "\t" .. __tostring(effects.scroll_touchpad) .. "\n") end
end}
dofile(".config/hypr/input.lua")
__assert(config.input.sensitivity == 0.15)
__write("__OMA_SENTINEL__=" .. "__NONCE__" .. "\n")
""".replace("__NONCE__", nonce)
    assert os.geteuid() != 0, "lua evaluator must run unprivileged"
    r = subprocess.run(["lua", "-"], input=script, cwd=HOME, text=True, capture_output=True)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines and lines[-1] == "__OMA_SENTINEL__=" + nonce
    rules = [line.split("\t") for line in lines[:-1]]
    for name, speed in [("com.mitchellh.ghostty", 0.2), ("Alacritty", 1.5), ("kitty", 1.5),
                        ("folio", None), ("comXmitchellhXghostty", None), ("kittypad", None)]:
        matches = [float(v) for pattern, v in rules if re.fullmatch(pattern, name)]
        assert (matches[-1] if matches else None) == speed
