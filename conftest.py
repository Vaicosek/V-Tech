"""Repo-wide pytest setup.

Script-style test files (they run their checks at import and end in a top-level `sys.exit(...)`) cannot be
collected: one of them stops the whole run with "INTERNALERROR SystemExit". They are skipped here and run as
scripts by run_tests.py, which also sets UTF-8 so their check marks don't crash a cp1250 console.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _exits_at_import(path: Path) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return False
    if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")
               or isinstance(n, ast.ClassDef) and n.name.startswith("Test") for n in tree.body):
        return True  # no pytest tests in it: it is a script (its checks run from main)
    uses_pytest = any(isinstance(n, (ast.Import, ast.ImportFrom)) and "pytest" in ast.unparse(n) for n in ast.walk(tree))
    takes_args = any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test") and n.args.args
                     for n in tree.body)
    if takes_args and not uses_pytest:
        return True  # test_x(ctx) with no pytest import: its own runner passes ctx, pytest would say "fixture not found"
    for node in tree.body:
        # code that runs at import: everything but defs, classes and the `if __name__ == "__main__":` block
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test):
            continue
        for sub in ast.walk(node):
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(sub, ast.Call):
                f = sub.func
                if isinstance(f, ast.Attribute) and f.attr in ("exit", "_exit") and getattr(f.value, "id", "") in ("sys", "os"):
                    return True
            if isinstance(sub, ast.Raise) and sub.exc is not None and "SystemExit" in ast.unparse(sub.exc):
                return True
    return False


SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "build", ".gradle"}


def test_files() -> list:
    return sorted(p for p in ROOT.rglob("test_*.py")
                  if not SKIP_DIRS.intersection(p.relative_to(ROOT).parts))


def script_tests() -> list:
    return [p for p in test_files() if _exits_at_import(p)]


collect_ignore = [str(p.relative_to(ROOT)) for p in script_tests()]


def pytest_configure(config):
    # a file that can't import (a test-only path missing on this PC) is reported as an ERROR, it doesn't stop the run
    config.option.continue_on_collection_errors = True

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ── each test file sees the database path IT set, not the last file's ────────────────────────────
# Several files point Restocker_db.DB_PATH at a throwaway file while they are imported (collection
# time), so by the time the run starts the path belongs to whichever file was collected last and
# every later file that reads the real restocker.db read someone else's tmp file instead ("No such
# market."). Record the path each file leaves behind, start every file's import from the original,
# and put the recorded one back around each of its tests.
import pytest  # noqa: E402

_DB_ORIGINAL = {}
try:                      # import it now, so its own default is the one we restore
    sys.path.insert(0, str(ROOT))
    import Restocker_db as _first_core
    _DB_ORIGINAL["path"] = _first_core.DB_PATH
except Exception:
    pass
_DB_BY_FILE = {}


def _core_db():
    return sys.modules.get("Restocker_db")


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    if not isinstance(collector, pytest.Module):
        yield
        return
    core = _core_db()
    if core is not None and "path" not in _DB_ORIGINAL:
        _DB_ORIGINAL["path"] = core.DB_PATH
    if core is not None:
        core.DB_PATH = _DB_ORIGINAL["path"]
    yield
    core = _core_db()
    if core is not None:
        _DB_ORIGINAL.setdefault("path", core.DB_PATH)
        _DB_BY_FILE[str(collector.path)] = core.DB_PATH


@pytest.fixture(autouse=True)
def _db_path_of_this_file(request):
    core = _core_db()
    want = _DB_BY_FILE.get(str(request.node.path))
    if core is None or want is None or core.DB_PATH == want:
        yield
        return
    before = core.DB_PATH
    core.DB_PATH = want
    try:
        yield
    finally:
        core.DB_PATH = before
