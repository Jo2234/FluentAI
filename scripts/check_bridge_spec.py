#!/usr/bin/env python3
"""Check the bridge spec statically, in well under a second and without PyInstaller.

    python scripts/check_bridge_spec.py

Catches the two ways the frozen bridge has broken at startup:
  * package data declared in pyproject.toml (e.g. fluent_ai/curriculum/*.json) that
    the spec doesn't add to `datas` -> FileNotFoundError in the packaged app;
  * OpenAI SDK runtime dependencies missing from a hand-written package list
    -> ModuleNotFoundError (the spec now derives them with runtime_distributions()).
Run it after editing packaging/fluentai_bridge.spec, pyproject.toml or the openai
version, then build the bridge once with `npm run package:bridge`.
"""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "packaging" / "fluentai_bridge.spec"
PYPROJECT = ROOT / "pyproject.toml"


def strip_comments(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def package_data_dirs(pyproject_text: str) -> list[str]:
    """Directories named by [tool.setuptools.package-data], e.g. ['fluent_ai/curriculum']."""
    section = re.search(r"\[tool\.setuptools\.package-data\](.*?)(\n\[|\Z)", pyproject_text, re.S)
    dirs = []
    for package, globs in re.findall(r"^(\w+)\s*=\s*\[(.*?)\]", section.group(1) if section else "", re.M):
        for pattern in re.findall(r'"([^"]+)"', globs):
            folder = pattern.rsplit("/", 1)[0] if "/" in pattern else ""
            dirs.append(f"{package}/{folder}".rstrip("/"))
    return sorted(set(dirs))


def missing_data(spec_text: str, dirs: list[str]) -> list[str]:
    code = strip_comments(spec_text)
    missing = []
    for folder in dirs:
        package, _, leaf = folder.partition("/")
        added = re.search(rf"datas\.(append|extend)\([^\n]*{re.escape(leaf or package)}", code)
        collected = re.search(rf"collect_(data_files|all)\(\s*[\"']{re.escape(package)}[\"']", code)
        if not (added or collected):
            missing.append(folder)
    return missing


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def runtime_closure(root: str) -> set[str]:
    seen: set[str] = set()
    todo = [root]
    while todo:
        name = todo.pop()
        if normalize(name) in seen:
            continue
        seen.add(normalize(name))
        try:
            requires = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue
        todo.extend(re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", r).group(0) for r in requires if "extra" not in r.partition(";")[2])
    return seen


def missing_packages(spec_text: str, closure: set[str]) -> list[str]:
    """Packages from closure that a hand-written collect list leaves out. Empty when the spec derives them."""
    code = strip_comments(spec_text)
    if "runtime_distributions(" in code:
        return []
    block = re.search(r"for package in \((.*?)\):", code, re.S)
    have = {normalize(n) for n in re.findall(r'"([\w.-]+)"', block.group(1))} if block else set()
    have |= {"openai", "typing_extensions"}
    return sorted(n for n in closure if n not in have)


def main() -> int:
    spec = SPEC.read_text(encoding="utf-8")
    problems = []
    for folder in missing_data(spec, package_data_dirs(PYPROJECT.read_text(encoding="utf-8"))):
        problems.append(f"package data {folder}/ is not added to datas (frozen bridge raises FileNotFoundError)")
    try:
        closure = runtime_closure("openai")
    except Exception:  # noqa: BLE001
        closure = set()
    for name in missing_packages(spec, closure):
        problems.append(f"OpenAI runtime dependency {name} is not bundled (frozen bridge raises ModuleNotFoundError)")
    if problems:
        print(f"{SPEC.relative_to(ROOT)}:")
        print("\n".join(f"  - {p}" for p in problems))
        return 1
    print("Bridge spec bundles the package data and OpenAI runtime dependencies. Build once: npm run package:bridge")
    return 0


if __name__ == "__main__":
    sys.exit(main())
