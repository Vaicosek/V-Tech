"""Run every test in the repo the way it can actually run, and list the reds.

  python run_tests.py            pytest files, one process each (shared module stubs leak between files
                                 in a single run), then the script-style files as scripts
  python run_tests.py -k sales   only files whose path contains "sales"

UTF-8 is forced for every child (cp1250 consoles crash on the scripts' check marks).
Exit code 0 only when everything passed.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from conftest import script_tests, test_files  # noqa: E402


def main(argv) -> int:
    only = argv[argv.index("-k") + 1] if "-k" in argv else ""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH", "")]))}
    scripts = set(script_tests())
    files = [p for p in test_files() if only in str(p.relative_to(ROOT))]
    reds = []
    for p in files:
        rel = str(p.relative_to(ROOT))
        if p in scripts:
            cmd = [sys.executable, rel]
        else:
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", rel]
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        lines = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and "Warning" not in l]
        summary = [l for l in lines if re.search(r"\b(passed|failed|error|FAIL|PASS|Error)\b", l)]
        tail = (summary or lines)[-1:] or [""]
        ok = r.returncode == 0
        if r.returncode == 5:
            ok, tail = False, ["no tests collected (script without sys.exit, or no test functions)"]
        print(f"{'ok ' if ok else 'RED'}  {rel}: {tail[0][:160]}")
        if not ok:
            reds.append(rel)
    print(f"\n{len(files) - len(reds)} of {len(files)} files green")
    for rel in reds:
        print(f"RED {rel}")
    return 1 if reds else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
