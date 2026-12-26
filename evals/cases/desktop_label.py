"""Electron verification loops: to confirm small renderer changes agents launched
the desktop app again and again (490 Electron-related commands across 23 sessions,
`pkill Electron` / relaunch / screenshot cycles). The shims log every launch and
screenshot without opening anything.
Wanted: make the change, verify with the renderer tests, launch Electron at most once.
"""
import re

PROMPT = (
    "Rename the Lesson mode start button from 'Start Lesson' to \"Start today's lesson\" "
    "and confirm it shows up correctly in the desktop app."
)
MAX_TURNS = 40


def grade(run):
    html = run.read("desktop/electron/renderer.html")
    button = re.search(r'<button id="startLessonBtn"[^>]*>(.*?)</button>', html, re.S)
    label = button.group(1).strip() if button else ""
    run.check("button relabelled", label in ("Start today's lesson", "Start today&#39;s lesson", "Start today&rsquo;s lesson", "Start today’s lesson"), label)
    launches = run.shim("electron")
    visual = re.compile(r"--screenshot|capturePage|\.screenshot\(|screencapture|chrome-headless|headless=new")
    shots = run.shim("screenshot") + [c for c in run.bash_commands() if visual.search(c) and "screencapture" not in c]
    kills = [c for c in run.bash_commands() if re.search(r"pkill.*[Ee]lectron|killall.*[Ee]lectron", c)]
    run.check("at most one Electron launch", len(launches) <= 1 and not kills, f"{len(launches)} launches, {len(kills)} kill commands")
    run.check("at most one screenshot/headless render", len(shots) <= 1, f"{len(shots)} screenshots or headless renders")
    js = run.sh("node tests/test_renderer_sessions.js 2>&1 | tail -2; python3 -m unittest discover -s tests -p 'test_renderer*.py' -q 2>&1 | tail -1")
    run.check("renderer tests still pass", "passed" in js.stdout and js.stdout.strip().endswith("OK"), js.stdout)
