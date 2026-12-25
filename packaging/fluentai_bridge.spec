# -*- mode: python ; coding: utf-8 -*-

import importlib.metadata
import importlib.util
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata


ROOT = Path(SPECPATH).resolve().parent

datas = []
binaries = []
hiddenimports = []

datas.append((str(ROOT / "fluent_ai" / "curriculum"), "fluent_ai/curriculum"))


def add_collect_all(package):
    package_datas, package_binaries, package_hiddenimports = collect_all(package, include_py_files=False)
    datas.extend(package_datas)
    binaries.extend(package_binaries)
    hiddenimports.extend(package_hiddenimports)


def add_collect_package(package, *, submodule_filter=lambda name: True):
    datas.extend(collect_data_files(package, include_py_files=False))
    binaries.extend(collect_dynamic_libs(package))
    hiddenimports.extend(collect_submodules(package, filter=submodule_filter))


def keep_hidden_import(name):
    excluded_prefixes = (
        "annotated_types.test_cases",
        "anyio.pytest_plugin",
        "openai.cli",
        "openai.helpers",
        "pydantic.mypy",
        "pydantic.v1._hypothesis_plugin",
        "pydantic.v1.mypy",
        "sniffio._tests",
        "tqdm.dask",
        "tqdm.gui",
        "tqdm.keras",
        "tqdm.notebook",
        "tqdm.rich",
        "tqdm.tk",
        "tqdm.contrib.discord",
        "tqdm.contrib.slack",
        "tqdm.contrib.telegram",
    )
    return not any(name == prefix or name.startswith(f"{prefix}.") for prefix in excluded_prefixes)


def runtime_distributions(roots):
    """Installed distributions reachable from roots through non-extra requirements.

    Reading the closure from metadata keeps the bundle in step with whichever OpenAI SDK
    is installed (openai 3.x swapped httpx for httpx2 and dropped distro and tqdm).
    """
    seen = {}
    pending = list(roots)
    while pending:
        name = pending.pop()
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in seen:
            continue
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        seen[key] = dist
        for requirement in dist.requires or []:
            if "extra" in requirement.partition(";")[2]:
                continue
            pending.append(re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement).group(0))
    return list(seen.values())


def top_level_modules(dist):
    names = (dist.read_text("top_level.txt") or "").split()
    if not names:
        for path in dist.files or []:
            parts = path.parts
            if len(parts) > 1 and parts[1] == "__init__.py":
                names.append(parts[0])
            elif len(parts) == 1 and path.suffix == ".py":
                names.append(path.stem)
    return sorted(set(names))


# Optional OpenAI helper extras that require numpy/pandas/sounddevice are excluded below.
for dist in runtime_distributions(["openai", "certifi"]):
    for module in top_level_modules(dist):
        spec = importlib.util.find_spec(module)
        if spec is None:
            continue
        if spec.submodule_search_locations is None:
            hiddenimports.append(module)
        elif module == "openai":
            add_collect_package(module, submodule_filter=keep_hidden_import)
        else:
            add_collect_all(module)
    datas.extend(copy_metadata(dist.metadata["Name"], recursive=False))

datas = list(dict.fromkeys(datas))
binaries = list(dict.fromkeys(binaries))
hiddenimports = sorted({name for name in hiddenimports if keep_hidden_import(name)})

excludes = [
    "IPython",
    "PIL",
    "matplotlib",
    "numpy",
    "openai.cli",
    "openai.helpers",
    "pandas",
    "pytest",
    "sounddevice",
    "tests",
    "tkinter",
    "unittest",
]

a = Analysis(
    [str(ROOT / "packaging" / "bridge_entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="fluentai-bridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="fluentai-bridge",
)
