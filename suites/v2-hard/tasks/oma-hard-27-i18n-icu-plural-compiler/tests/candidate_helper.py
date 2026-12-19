import json
import os
import sys

# Keep candidate chatter off the protocol channel.
out = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)

project = sys.argv[1]
sys.path[:0] = [project]
from translator import translate
from parser import Parser

for line in sys.stdin:
    req = json.loads(line)
    nonce = req["nonce"]
    try:
        if req["op"] == "translate":
            result = translate(req["catalog"], req["locale"], req["key"], req["values"])
        elif req["op"] == "parse":
            Parser(req["source"]).parse()
            result = True
        else:
            raise ValueError("unknown operation")
        resp = {"nonce": nonce, "ok": True, "result": result}
    except Exception as exc:  # noqa: BLE001
        resp = {"nonce": nonce, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    out.write(json.dumps(resp, ensure_ascii=False) + "\n")
    out.flush()
