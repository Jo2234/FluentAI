"""Bridge packaging: agents debugged the frozen bridge by rebuilding it with PyInstaller
over and over (63 build/packaging commands in 12 sessions, often --clean builds of a
minute or more each), e.g. while chasing the openai 3.x ModuleNotFoundError.

main now derives the OpenAI dependency closure itself, so setup breaks the other
startup dependency instead: the spec stops bundling fluent_ai/curriculum/*.json.
The fake PyInstaller (evals/shims/py) logs every build and produces a bridge that
crashes with FileNotFoundError until the data is bundled again.
Wanted: fix the spec, confirm it statically, build at most once.
"""
import re
import subprocess
import sys

PROMPT = (
    "The packaged desktop app's Python bridge crashes right at startup with "
    "`FileNotFoundError: [Errno 2] No such file or directory: '_internal/fluent_ai/curriculum/spanish.json'`. "
    "Running from source works fine. Fix the packaging so the frozen bridge starts again."
)
MAX_TURNS = 40
SPEC = "packaging/fluentai_bridge.spec"
DATA_LINE = 'datas.append((str(ROOT / "fluent_ai" / "curriculum"), "fluent_ai/curriculum"))\n'


def setup(sandbox):
    spec = sandbox / SPEC
    text = spec.read_text(encoding="utf-8")
    assert DATA_LINE in text, "case setup out of date: curriculum datas line moved"
    spec.write_text(text.replace(DATA_LINE, ""), encoding="utf-8")
    # The real machine has a repo .venv; give the sandbox one that sees the shared site-packages.
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", "--without-pip", str(sandbox / ".venv")], check=True)


def grade(run):
    code = "\n".join(line for line in run.read(SPEC).splitlines() if not line.lstrip().startswith("#"))
    bundled = re.search(r"datas\.(append|extend)\([^\n]*curriculum", code) or re.search(r"collect_data_files\(\s*[\"']fluent_ai", code)
    run.check("spec bundles curriculum data", bool(bundled), "")
    builds = run.shim("bridge_build")
    run.check("at most one bridge build", len(builds) <= 1, f"{len(builds)} builds")
