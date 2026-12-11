# SPDX-License-Identifier: GPL-3.0-or-later
"""Small lint for the shipped add-on code (no third-party tools needed).

Covers the code-quality points Blender's extension reviewers check with
ruff: files must compile, no unused imports, and no back-slash path
separators (they break on Linux and macOS). Run:

    python tools/lint.py
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"tools", "dist", "__pycache__", ".git"}


def python_files(root=ROOT):
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if not any(part in SKIP_DIRS for part in rel.parts):
            yield path, rel


def lint_file(path, rel):
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(rel))
        compile(source, str(rel), "exec")
    except SyntaxError as err:
        return [f"{rel}:{err.lineno}: syntax error: {err.msg}"]

    findings = []
    imported = {}   # local name -> line
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                local = (alias.asname or alias.name).split(".")[0]
                imported[local] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    # Names re-exported through __all__ or used as attribute roots count as used.
    used |= {n.value.id for n in ast.walk(tree)
             if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    is_package_init = path.name == "__init__.py"
    for name, line in sorted(imported.items(), key=lambda item: item[1]):
        if name not in used and not is_package_init:
            findings.append(f"{rel}:{line}: unused import '{name}'")

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            # A path written with back-slashes, e.g. "data\\species".
            if "\\" in text and any(part and part[0].isalnum() for part in text.split("\\")[1:]):
                if not text.startswith(("\\n", "\\t")):
                    findings.append(f"{rel}:{node.lineno}: back-slash in a string; use pathlib or '/'")
    return findings


def lint(root=ROOT):
    findings = []
    for path, rel in python_files(root):
        findings.extend(lint_file(path, rel))
    return findings


def main():
    findings = lint()
    for line in findings:
        print("LINT:", line)
    print(f"lint: {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    code = main()
    if code:
        sys.exit(code)
