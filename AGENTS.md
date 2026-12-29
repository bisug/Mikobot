# AGENTS.md

MikoBot: Telegram group-management bot (Pyrogram/Kurigram) with SQLAlchemy/Postgres.
Layout: `Mikobot/` (app + `plugins/` handlers), `Database/sql/` (models/queries), `tests/` (pytest), `docs/`, `Extra/`.
Python 3.14 (`.python-version`, `pyproject.toml`); deps pinned in `pyproject.toml`, locked in `uv.lock`.

## Tooling
- Use uv for all Python work: `uv add` / `uv remove` for dependencies, `uv run` for commands. Don't use pip directly.
- Install/sync: `uv sync --frozen` (CI does this; keeps `uv.lock` current).
- Before finishing any code change, run:
  - `uv run ruff check --fix .`
  - `uv run ruff format .`
- Fix any remaining lint errors. Don't silence them with `# noqa` or config changes unless there's a clear reason, and state that reason.
- Tests: `uv run pytest -q` (or `-v`). Pytest config lives in `pyproject.toml` (`pythonpath=.`, `testpaths=tests`, `asyncio_mode=auto`).

## Verify, don't assume
- Read the relevant code before changing it.
- Use up-to-date docs and methods: check library APIs against the installed version or current official docs; prefer current supported APIs over deprecated ones.
- Run the code or tests to confirm a change works. If you can't verify something, say so.
- Question decisions when required: if a request is unclear, risky, or conflicts with a correct/root-cause fix, ask before guessing.

## Fix root causes
- Find out why a problem happens before fixing it.
- No monkey patching, hacks or workarounds that hide the problem.
- If a proper fix is blocked (for example, by a bug in a third-party library), stop, explain the options and ask.

## Keep it simple
- Make the smallest change that fully solves the problem.
- No speculative features, unnecessary abstractions or unrelated refactoring.
- Follow the project's existing patterns.
