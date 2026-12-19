import runpy, sys
from pathlib import Path
project = sys.argv[1]
sys.path[:0] = [project]
if sys.argv[2:3] == ["-c"]:
    code, args = sys.argv[3], sys.argv[4:]
    sys.argv = ["<candidate>", *args]
    exec(compile(code, "<candidate>", "exec"), {"__name__": "__main__"})
else:
    path = str(Path(project) / sys.argv[2])
    args = sys.argv[3:]
    sys.argv = [path, *args]
    runpy.run_path(path, run_name="__main__")
