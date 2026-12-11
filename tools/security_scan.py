# SPDX-License-Identifier: GPL-3.0-or-later
"""Fail if the shipped add-on contains anything it should never need.

Scans every file that goes into the extension (tools/ and dist/ are skipped,
matching the manifest's build excludes). Exit code 1 on any finding.

    python tools/security_scan.py            (any Python 3.11+)
    blender --background --python tools/security_scan.py

Checks:
- only plain text file types (no bundled binaries, wheels, .blend files)
- no imports of process, native-code, network, serialisation or dynamic
  import modules, and no `os` at all (use pathlib for reading data files)
- no exec/eval/compile/__import__ and friends
- no driver creation, text-block modules or app handlers (nothing that puts
  or runs code inside .blend files)
- files are only ever opened for reading; no pathlib write/delete calls
- no long string or bytes literals (a common way to hide payloads)
- blender_manifest.toml declares no [permissions]
"""

import ast
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Same folders the manifest's [build] section leaves out of the zip.
SKIP_DIRS = {"tools", "dist", "branding", "__pycache__", ".git"}
ALLOWED_SUFFIXES = {".py", ".json", ".toml", ".md", ".txt"}
ALLOWED_NAMES = {"LICENSE"}
SKIP_FILES = {".gitignore", ".gitattributes"}   # excluded from the zip by the manifest's [build] section

BANNED_MODULES = {
    "os", "subprocess", "ctypes", "cffi", "socket", "ssl", "urllib", "http", "requests",
    "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc", "webbrowser",
    "asyncio", "multiprocessing", "threading", "concurrent", "importlib", "runpy",
    "pickle", "marshal", "shelve", "shutil", "base64", "binascii", "codecs", "zlib",
    "lzma", "bz2", "zipfile", "tarfile", "tempfile", "pty", "signal", "winreg",
    "_winapi", "msvcrt", "code", "codeop",
}
BANNED_CALLS = {"exec", "eval", "compile", "__import__", "breakpoint", "input",
                "globals", "locals", "vars", "getattr", "setattr", "delattr"}
BANNED_ATTRIBUTES = {
    "system", "popen", "startfile", "spawn", "execfile",     # process / script running
    "driver_add", "drivers", "use_module", "texts", "handlers",  # code inside .blend
    "write_text", "write_bytes", "unlink", "rmdir", "rename", "replace", "touch",
    "mkdir", "chmod",                                         # filesystem changes
}
MAX_STRING = 2000
MAX_BYTES = 64


def shipped_files(root=ROOT):
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or path.is_dir() or rel.name in SKIP_FILES:
            continue
        yield path, rel


def scan_python(path, rel):
    findings = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))
    except (SyntaxError, UnicodeDecodeError) as err:
        return [f"{rel}: cannot parse ({err})"]

    def report(node, message):
        findings.append(f"{rel}:{getattr(node, 'lineno', 0)}: {message}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in BANNED_MODULES:
                    report(node, f"banned import '{alias.name}'")
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module and node.module.split(".")[0] in BANNED_MODULES:
                report(node, f"banned import from '{node.module}'")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in BANNED_CALLS:
                report(node, f"banned call '{func.id}()'")
            if isinstance(func, ast.Name) and func.id == "open":
                mode = node.args[1] if len(node.args) > 1 else next(
                    (k.value for k in node.keywords if k.arg == "mode"), None)
                if mode is None or not isinstance(mode, ast.Constant) or not isinstance(mode.value, str):
                    report(node, "open() must pass an explicit read mode")
                elif set(mode.value) & set("wax+"):
                    report(node, f"open() with write mode {mode.value!r}")
        elif isinstance(node, ast.Attribute):
            if node.attr in BANNED_ATTRIBUTES:
                report(node, f"banned attribute '.{node.attr}'")
        elif isinstance(node, ast.Name):
            if node.id in {"__builtins__", "__loader__"}:
                report(node, f"banned name '{node.id}'")
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, str) and len(node.value) > MAX_STRING:
                report(node, f"string literal of {len(node.value)} characters")
            elif isinstance(node.value, bytes) and len(node.value) > MAX_BYTES:
                report(node, f"bytes literal of {len(node.value)} bytes")
    return findings


def scan(root=ROOT):
    findings = []
    for path, rel in shipped_files(root):
        if path.suffix not in ALLOWED_SUFFIXES and path.name not in ALLOWED_NAMES:
            findings.append(f"{rel}: file type not allowed in the add-on")
        elif path.suffix == ".py":
            findings.extend(scan_python(path, rel))
    manifest = root / "blender_manifest.toml"
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        findings.append(f"blender_manifest.toml: cannot read ({err})")
    else:
        if "permissions" in data:
            findings.append("blender_manifest.toml: declares [permissions]; the add-on needs none")
    return findings


def main():
    findings = scan()
    for line in findings:
        print("SECURITY:", line)
    print(f"security scan: {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    code = main()
    if code:
        sys.exit(code)
