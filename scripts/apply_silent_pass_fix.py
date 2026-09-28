"""
apply_silent_pass_fix.py — execute BLUEPRINT item C-NO-SILENT-PASS
=============================================================================
AST-driven rewrite of `except Exception: pass` -> instrumented logging.

Safety rules this script obeys, each because violating one has cost before:
  1. NEVER `git checkout` the target. The core dispatch file carries large
     uncommitted work between commits; reverting it destroys stages that exist
     in no commit and no reflog entry.
  2. Assert one anchor per rewrite. A partial/garbled write must be impossible.
  3. Back up to /tmp BEFORE editing, and report the md5 of the result.
  4. py_compile after. A source file that stops parsing is worse than one that
     silently swallows errors.

Run:  python3 apply_silent_pass_fix.py [--dry-run]
"""
import argparse
import ast
import hashlib
import shutil
import sys
import time
from pathlib import Path

REPO = Path("/home/sudoshellz/Documents/hybrid-agi")
TARGETS = ["core/no_llm_core.py", "core/no_llm_server.py", "no_llm_server.py"]
BACKUP = Path("/tmp/silent_pass_backup")


def find_bare_pass(tree: ast.AST):
    out = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.ExceptHandler)
                and isinstance(n.type, ast.Name)
                and n.type.id == "Exception"
                and len(n.body) == 1
                and isinstance(n.body[0], ast.Pass)):
            out.append(n)
    return out


def stage_name(src: str, node: ast.ExceptHandler) -> str:
    """Best-effort label for the site so the log line names the stage."""
    lines = src.splitlines()
    # walk back up to 12 lines for a def/class or an assignment to self
    for back in range(node.lineno - 2, max(0, node.lineno - 14), -1):
        s = lines[back].strip()
        if s.startswith("def ") or s.startswith("class "):
            return s.split("(")[0].replace("def ", "").replace("class ", "").strip()
    return f"line{node.lineno}"


def rewrite(path: Path, dry: bool = False):
    src = path.read_text()
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)
    hits = find_bare_pass(tree)
    if not hits:
        return {"file": str(path), "changed": 0, "skipped": "no bare-pass"}

    edits = []
    for n in hits:
        stage = stage_name(src, n)
        # Preserve the handler's own indentation.
        indent = " " * n.col_offset
        replacement = [
            f"{indent}except Exception as e:\n",
            f"{indent}    logging.warning("
            f"\"{stage}: {{e}}\")\n",
        ]
        edits.append((n.lineno, n.end_lineno, replacement, stage))

    # apply bottom-up so earlier line numbers stay valid
    for lineno, end_lineno, replacement, stage in sorted(edits, reverse=True):
        assert lines[lineno - 1].strip().startswith("except"), (
            f"anchor lost at {path}:{lineno}: "
            f"{lines[lineno-1]!r} — refusing to write")
        lines[lineno - 1:end_lineno] = replacement

    new = "".join(lines)
    if not dry:
        # ASSERTION: the new source must parse and must have zero bare passes
        new_tree = ast.parse(new)
        assert not find_bare_pass(new_tree), "rewrite left bare-pass handlers"
        BACKUP.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, BACKUP / path.name)
        path.write_text(new)

    return {
        "file": str(path),
        "changed": len(edits),
        "stages": sorted({s for *_, s in edits})[:12],
        "md5_before": hashlib.md5(src.encode()).hexdigest()[:12],
        "md5_after": hashlib.md5(new.encode()).hexdigest()[:12],
        "backup": str(BACKUP / path.name),
    }


def ensure_logging_import(path: Path, dry: bool = False) -> dict:
    """Insert `import logging` if absent.

    This is a REAL bug being fixed, not a convenience: core/no_llm_core.py
    already calls logging.warning() at 3 sites (lines ~953, 1106, 1138) but
    never imports the module, so every one of those handlers raises NameError
    the moment it catches anything — the instrumentation is itself broken.
    """
    src = path.read_text()
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            if any((a.asname or a.name).split(".")[0] == "logging"
                   for a in n.names):
                return {"file": str(path), "added": False}
        if isinstance(n, ast.ImportFrom) and n.module == "logging":
            return {"file": str(path), "added": False}

    lines = src.splitlines(keepends=True)
    # insert after the LAST top-level import, never inside a function
    last_import_end = 0
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            last_import_end = max(last_import_end, n.end_lineno or 0)
    if last_import_end == 0:
        return {"file": str(path), "added": False, "skipped": "no top-level import"}
    lines.insert(last_import_end, "import logging  # noqa: E402\n")
    new = "".join(lines)
    if not dry:
        ast.parse(new)                      # must parse before writing
        BACKUP.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, BACKUP / path.name)
        path.write_text(new)
    return {"file": str(path), "added": True, "at_line": last_import_end + 1}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    print("BLUEPRINT C-NO-SILENT-PASS — AST-driven rewrite")
    print(f"mode: {'DRY RUN' if a.dry_run else 'APPLYING'}\n")

    for rel in TARGETS:
        p = REPO / rel
        if not p.exists():
            print(f"  skip     {rel} (not present)")
            continue
        imp = ensure_logging_import(p, dry=a.dry_run)
        if imp.get("added"):
            print(f"  import   {rel}: added 'import logging' at line "
                  f"{imp['at_line']}")
        elif imp.get("skipped"):
            print(f"  SKIP     {rel}: {imp['skipped']}")
        res = rewrite(p, dry=a.dry_run)
        if res.get("skipped"):
            print(f"  skip     {rel} ({res['skipped']})")
        else:
            print(f"  rewrote  {rel}: {res['changed']} handlers "
                  f"({res['md5_before']} -> {res['md5_after']})")
            print(f"           backup: {res['backup']}")

    if not a.dry_run:
        print("\nverifying...")
        ok = True
        for rel in TARGETS:
            p = REPO / rel
            if not p.exists():
                continue
            import py_compile
            try:
                py_compile.compile(str(p), doraise=True)
            except Exception as e:
                ok = False
                print(f"  COMPILE FAIL {rel}: {e}")
                continue
            n = len(find_bare_pass(ast.parse(p.read_text())))
            print(f"  {rel}: compiles, {n} bare-pass remaining")
            ok = ok and n == 0
        print(f"\n{'CLEAN' if ok else 'INCOMPLETE'} — "
              f"backups in {BACKUP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
