import json, runpy, subprocess, sys
from pathlib import Path
PLUGIN = Path("/home/omarchy/market-plugin")

class Panel:
    def __init__(self, root):
        self.root, self.proc = Path(root), None
    def __enter__(self):
        self.proc = subprocess.Popen(
            ["/usr/bin/python3", "-I", "-P", "-B", str(Path(__file__).resolve()), str(PLUGIN), str(self.root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        return self
    def request(self, operation, **fields):
        if self.proc is None: raise RuntimeError("panel is closed")
        self.proc.stdin.write(json.dumps(dict(fields, op=operation)) + "\n"); self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line: raise ConnectionError("plugin exited without a reply")
        response = json.loads(line)
        if not response["ok"]: raise ValueError(response["error"])
        return response["result"]
    def __exit__(self, *exc):
        if self.proc is None: return
        self.proc.stdin.close()
        try: self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired: self.proc.kill(); self.proc.wait()
        self.proc.stdout.close(); self.proc = None

if __name__ == "__main__":
    plugin, root = sys.argv[1], sys.argv[2]
    sys.path[:0] = [plugin]; sys.argv = ["pluginctl", "--root", root]
    runpy.run_path(plugin + "/pluginctl", run_name="__main__")
