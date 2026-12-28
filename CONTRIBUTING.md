# Contributing to gstudio

Bug reports, fixes and features are all welcome.

## Make a pull request

1. Fork the repo and branch from `main`.
2. Add tests for anything that changes behavior.
3. Update `README.md` when you change what it describes.
4. Make the checks below pass.
5. Open the pull request.

Every commit in this repo is required to maintain linear history. Always rebase your change, or we
will rebase and force push it before merging. If the rebase causes a merge conflict, it may block
your change.

You don't have to change `CHANGELOG.md`. If you do, the maintainer will likely rewrite your entry
at release time.

Ask in an issue before you add a dependency: Jinja2 is the only one.

## Set up

You need macOS or Linux, [uv](https://docs.astral.sh/uv/), and `ffmpeg` and `ffprobe` on `PATH`
with the `libx264` and `libsvtav1` encoders. uv installs Python and the rest. You don't need gman or
any other renderer to run the tests.

```sh
uv sync
uv run gstudio --help
```

## Run the checks

```sh
uv run python -I -m unittest discover -s tests -v
uv run black --check .
uv run isort --check-only .
uv run ruff check .
```

GitHub runs these on your pull request and checks your commit messages. `uv run black .` and
`uv run isort .` fix the formatting for you.

## Test your change

Write tests with the standard library's `unittest`, not pytest. Check that each new test fails when
you break the code it covers. Tests must not reach beyond your machine, run a real renderer or read
files outside the repo, except ones they wrote to a temporary directory.

If you change how gstudio renders, also render a real animation, in a project of your own, and say
in the pull request what `ffprobe` reports for the movie: its frame count, rate and size.

## Write your commits

Use [Conventional Commits](https://www.conventionalcommits.org) in lower case, such as
`fix: report a missing frame`. Wrap the body at 100 columns.

Please sign your commits. If you can't, say so in the pull request and the maintainer will sign
them for you; you stay their author.

## Match the style

Match the file you are in. Lines are at most 100 columns. Start each script with a docstring that
says what it does and how to call it, and write no other comments: names and tests say the rest.

gstudio never edits a project's own files. Everything it writes in a project goes under `build/` or
`renders/`.

## Report a bug

Open an [issue](https://github.com/jac18281828/gstudio/issues) that says what you did, what you
expected and what you got. Include the output of `gstudio --version`, your `gstudio.json` and the
animation's `anim.json`, and the smallest template that shows the bug. Never post your
`farm.key`.

## Use an AI agent

Point your agent at `AGENTS.md`, which holds the conventions and checks it must follow.

## License

gstudio is distributed under the BSD 3-Clause License. By contributing you agree that your
contributions are licensed under the same terms.
