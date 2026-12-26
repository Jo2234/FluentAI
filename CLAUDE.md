# FluentAI: Claude Code instructions

Claude Code does not read `AGENTS.md` by itself; this import loads the shared agent instructions:

@AGENTS.md

Project skills live in `.claude/skills/`. The *Agent Workflow* section above lists the repo's fast checks: use them rather than the full suite, CI polling, repeated PyInstaller builds or Electron relaunches.
