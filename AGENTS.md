# AGENTS.md

gstudio animates RenderMan render projects such as `~/src/3d/f3` and `~/src/3d/dylan`. It fills a
shot template's placeholders once per frame, renders each frame with
[gman](https://github.com/jac18281828/gman) and joins the frames into a movie with ffmpeg. It
never edits a project's masters: every file it writes goes under the project's `build/` or
`renders/`. POSIX only: macOS and Linux.

## Project facts

- **Docs root:** `GSTUDIO_ROOT="${HOME}/OneDrive/Documents/projects/gstudio"`. Prompts live in
  `${GSTUDIO_ROOT}/prompts/`, executor reports in `${GSTUDIO_ROOT}/reports/<topic>/<RUN_TS>/`, each
  review round's `REVIEW-<N>.md` beside the report it reviews. No arcs.
- **Agenda:** `~/OneDrive/Documents/org/gstudio.org`. The orchestrator owns it; an executor edits
  no agenda.
- **Remote:** `origin` is [jac18281828/gstudio](https://github.com/jac18281828/gstudio), public.
  Executors push an `agent/<topic>` branch and open no pull request.
- **License:** BSD-3-Clause (`LICENSE`).
- **CI:** `.github/workflows/ci.yml` runs the completion gates on Ubuntu on every push and pull
  request; `commit-lint.yml` checks every commit message against `commitlint.config.js`.
  `release.yml` publishes a bare `X.Y.Z` tag on `main` to PyPI, then creates its GitHub release
  from that version's `CHANGELOG.md` section.
- **Machine:** the owner's workstation, where gman, ffmpeg and a CPU for path-traced renders live.
- **gman:** `gman` on `PATH`, release 1.4.0 or later; `GMAN=<path>` overrides it.
- **ffmpeg:** `ffmpeg` and `ffprobe` on `PATH`, with the `libx264` encoder.
- **Python:** a `uv` package, Python 3.12 or later (`.python-version`), source in `src/gstudio/`.
  Jinja2 is its one dependency, locked in `uv.lock`. Run it in the repo with `uv run gstudio`; the
  owner installs the `gstudio` command with `uv tool install --editable ~/src/gstudio`.

## Workflow

1. Summarize current behaviour before proposing edits.
2. **Ask each time:** new dependencies, file deletions.
3. **Always ask:** landing on `main`, opening a pull request, tags, CI workflow changes, force
   operations on any branch but your own `agent/`.

Branches are `agent/<topic>`, rebased onto `main`; `main` only fast-forwards. Every commit is
signed (`--gpg-sign`) and carries no attribution: no `Co-Authored-By`, no `Claude-Session`, no
"Generated with". Conventional Commits, lower-case `type: subject`; bodies are flowing paragraphs
wrapped at 100 columns.

## Python

- A module docstring says what the script does and how to call it. No other comments.
- Tests use the standard library's `unittest`, never pytest. They live in `tests/test_*.py` and
  read only files in the tree, or files they wrote to a temporary directory.
- Tests never run gman: a stub stands in for it. They may run `ffmpeg` and `ffprobe`.

## Completion gates

Run from the repository root; every gate passes before work is complete:

```sh
uv run python -I -m unittest discover -s tests -v
uv run black --check .
uv run isort --check-only .
uv run ruff check .
```

`pyproject.toml` configures all three at 100 columns: black formats, isort sorts imports with the
black profile and ruff lints. Run `uv run black .` and `uv run isort .` before the gates rather than
discovering them red.

CI runs the same four gates. A branch lands on the local gates and a review PASS; CI on `main` is
watched after the fast-forward, and a red `main` is fixed forward.

A change to how gstudio renders also renders a real animation in a project and reports the movie's
`ffprobe` frame count, rate and size. If a gate stays red after a genuine fix attempt, stop and
report the error.
