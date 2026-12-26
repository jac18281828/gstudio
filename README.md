# gstudio

gstudio animates a render project. A shot template is the scene in a Jinja2 dialect whose values
and conditions read the timeline; a channel file says how named values change over time. gstudio
writes one plain frame file per frame, renders each with the command the project names, and joins
the frames into an H.264 movie with ffmpeg. The project's assets stay untouched: the template
reads them. RenderMan is the example throughout: the template is RIB, the frame file a RIB and the
renderer [gman](https://github.com/jac18281828/gman).

The boundary: the project owns how one frame renders, gstudio owns when, in what order and what
happens to the output. gstudio knows no renderer.

## Install

gstudio needs `python3` 3.12 or later and `ffmpeg` and `ffprobe` on `PATH` with the `libx264`
encoder. Jinja2 is the one Python dependency. The project's render command brings its own tools:
gman, for a RenderMan project.

```sh
uv tool install gstudio                    # the released version, from PyPI
uv tool install --editable ~/src/gstudio   # a clone, for working on gstudio
```

## A project

A project's root holds `gstudio.json` and, for each animation, a directory `anims/<name>/` with
two files:

- the shot template, named by `gstudio.json`: the scene as the renderer reads it, `../../` paths
  included, plus the dialect below. A RenderMan template is RIB written as a
  `shots/<shot>/shot.rib` is, with no `Display`.
- `anim.json`, its channels: the frame rate, the length and the named values that move over time.

Run `gstudio render <name>` from the project's root. It renders the template for each frame,
writes the frame file, runs the project's command and joins the frames into a movie. The template
holds no geometry: the geometry stays in the asset, which the template reads unchanged, so a
conditional drops only what the template itself reads.

```sh
gstudio                                            # the commands, and what this project can render
gstudio render --help                              # one command's options
gstudio render turntable
RENDERER=gmanpathtracer gstudio render turntable   # f3 declares RENDERER, see below
gstudio render turntable --frame 60                # one frame, no movie
gstudio summary turntable                          # frames, and a guess at time and size
gstudio clean turntable                            # remove its frames; the next render renders all
```

## gstudio.json

`gstudio.json` is a JSON object with exactly these keys; any other key is an error.

| Key | Holds |
|---|---|
| `render` | required, a non-blank string: the command line that renders one frame |
| `template` | required, a non-blank string: the template's file name in `anims/<name>/`, one path component with no `/`, never `.` or `..` |
| `parameters` | optional, an object from a name matching `[A-Z][A-Z0-9_]*` to a string default |

There is no default command and no built-in renderer. A project without `gstudio.json` cannot
render. `gstudio clean` reads no `gstudio.json`.

This is f3's, a RenderMan project, as an example. Its `make frame` target writes a RIB that starts
with `Display "<output>" "file" "rgba"`, holds the frame file's content and runs `gman` on it:

```json
{
  "render": "make frame RIB={input} OUT={output} RENDERER={RENDERER}",
  "template": "shot.ribt",
  "parameters": {"RENDERER": "gmanraytracer"}
}
```

### The command

`render` is a template. It runs through the shell (`/bin/sh -c`), from the project's root, once per
frame, with the environment gstudio inherited; its stdout and stderr pass through. These
placeholders expand before it runs:

| Placeholder | Value |
|---|---|
| `{input}` | `build/frames/<name>_f<k>.pending.rib`, the frame file |
| `{output}` | `renders/<name>/frames/<name>_f<k>.png`, where the command leaves the PNG |
| `{frame}` | the frame's number in decimal, without padding |
| `{name}` | the animation's name |
| `{PARAM}` | each declared parameter |

The paths are relative to the project's root. The command's contract: exit 0 and leave a PNG at
`{output}`.

- Every expanded value is shell-quoted, so write a placeholder bare, never inside quotes of the
  command's own. A value holding a space or a `$` reaches the command as one unaltered argument.
- `{{` and `}}` are literal braces: `${{HOME}}` reaches the shell as `${HOME}`. Any other `{` or
  `}` is an error, and so is an unknown placeholder. gstudio checks them all before the first frame
  renders.
- Shell syntax around placeholders works: `RENDERER={RENDERER} make frame` runs `make` with
  `RENDERER` in its environment.

### Parameters

A declared parameter takes its default from `gstudio.json`. An environment variable of the same
name, set to any value including the empty string, replaces it. gstudio reads no undeclared
environment variable. A declared parameter that `render` never names is an error. A project that
wants an environment variable to steer its command declares it, as the example declares
`RENDERER`.

### Errors

Every error is one line, `gstudio: <message>`, on stderr, with exit 1; a wrong command line prints
the usage and the reason and exits 2. A `gstudio.json` problem
names the file and the key, placeholder or parameter at fault. A non-zero exit from the command
stops the run, names the frame and the exit code, and leaves the frames already rendered; a missing
PNG stops it naming the frame and the path. `render` checks the animation name, then
`gstudio.json`, then `anims/<name>/`, then the template and `anim.json`, all before any command
runs.

## The dialect

A template is Jinja2, configured and never extended. A value is `${ expression }`, and the plain
substitution `${BODY_Y_ROTATION}` is its simplest case; Jinja2's `{{ }}` is not a delimiter.
Blocks are `{% ... %}`; a line whose first non-blank character is `%` is a line statement; and
`{# ... #}` is a template comment. RIB's own `#` and `##` comment lines pass through unchanged,
unless the comment contains a delimiter, which the dialect then reads.

```
AttributeBegin
Rotate ${BODY_Y_ROTATION} 0 1 0
Translate ${ lerp(0, 10, time / seconds) } 0 0
ReadArchive "../../assets/f3/lookdev/torso.rib"
% if time < 2.5
ReadArchive "../../assets/f3/lookdev/coat.rib"
% endif
AttributeEnd
```

- The template renders in Jinja2's immutable sandbox. A misspelled name is an error, never an
  empty string.
- A template is one file: `include`, `import` and `extends` fail.
- Every number the template emits is plain decimal, never an exponent, to 12 significant digits.
  A `nan` or `inf` is an error naming the frame. Strings pass through unchanged.
- Jinja2 reads `${-` and `-}` as whitespace control: `Translate ${-X} 0 0` would render
  `Translate5 0 0` without a word. A template containing either is an error naming its line,
  before any frame renders. Write a negative as `${ -x }`.

### Names a template reads

| Name | Value |
|---|---|
| `frame` | the frame's number, 1 to N, as in its file names |
| `time` | (`frame` − 1) / `fps`, in seconds |
| `fps` | the channel file's frame rate |
| `frames` | N, the frame count |
| `seconds` | the channel file's length |
| each channel | its value at this frame |
| `lerp(a, b, u)` | `a + (b − a) · u` |
| `clamp(x, lo, hi)` | `x` bounded to `lo` and `hi` |
| `smoothstep(e0, e1, x)` | the cubic Hermite step: 0 at or below `e0`, 1 at or above `e1` |
| `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `sqrt`, `hypot`, `radians`, `degrees` | Python's `math` functions, bound as they are; angles are radians |
| `pi` | Python's `math.pi` |

RIB's `Rotate` takes degrees, so a template converts:

```
Rotate ${ degrees(atan2(dz, dx)) } 0 1 0
```

A math error, such as `sqrt(-1)`, is a template error that names the frame, the template and the
line.

## anim.json

```json
{
  "description": "One full turn about y in 5 seconds.",
  "fps": 24,
  "seconds": 5,
  "channels": {"BODY_Y_ROTATION": {"from": 0, "to": 360}}
}
```

`description` and `channels` are optional, since a template may compute every value from `time`;
any other key, at either level, is an error. `fps` is a positive integer and `seconds` a positive
finite number; `fps × seconds` must be a whole number N, the frame count, computed exactly from
the JSON decimal, so 30 × 0.1 is 3.

Frame k, for k from 1 to N, takes a channel's `from + (to − from) · (k − 1) / N`: frame 1 is
`from` and the last frame stops one step short of `to`, so a turn from 0 to 360 loops without
repeating a frame. A move that must land on `to` adds one frame's time to `seconds`.

A channel name must be a Python identifier, must not be a name in the table above or a Jinja2
global (`range`, `dict`, `namespace`, `cycler`, `joiner`, `lipsum`), and must be read by the
template. A channel the template never names is an error, and so is an undefined name, both before
any frame renders.

## Output

For animation `<name>`, frame k of N:

| Path | Holds |
|---|---|
| `build/frames/<name>_f<k>.pending.rib` | the frame file while its command runs: the rendered template and nothing else |
| `build/frames/<name>_f<k>.rib` | the record: the frame file of a frame whose command succeeded |
| `build/frames/<name>_f<k>.cmd` | the command record: that frame's expanded command line |
| `build/frames/<name>_f<k>.time` | the seconds that frame took, for `summary`'s guess |
| `renders/<name>/frames/<name>_f<k>.png` | the command's render |
| `renders/<name>/<name>_vNNN.mp4` | the movie: H.264, `yuv420p`, at the animation's frame rate |

The frame file has no `Display` line and no header of any kind: the project's command adds what its
renderer needs. It keeps its `.rib` suffix whatever the renderer. Frames number from 1,
zero-padded to four digits or to the width of N if wider. Each frame is composited over opaque
black honouring straight alpha, and the frame size must be even. The movie takes the next free
version, counting from 001 across every extension; a movie is never overwritten.

The run starts with `<name>: N frames, R to render, C up to date`. Each rendered frame then prints a
line when it finishes:

```
frame 374  374/480 done  2.7 s  elapsed 0:03  left 2:23  ETA Fri 14:32
```

`left` and `ETA` average the frames rendered in this run over the frames still to render, shared
among the frames rendering at once. The run ends with `<name>: N frames, R rendered, S skipped`,
`encoding N frames` and the movie's path.

## Frames at once

`gstudio render <name>` keeps two frames rendering at once; `-j N`, from 1 to 4, changes that.
Frame 1 renders alone first, since every other frame must match its size. Frames start in order and
may finish in any order, and their commands' output interleaves. A command must not share a scratch
file between frames; use `-j 1` for one that does. A failed frame starts no more frames, and those
already rendering finish and are kept.

## A render farm

`gstudio render --farm <name>` shares the frames with every machine that runs a worker for this one.
`-j` counts the frames rendering here; a worker's own `-j`, two by default, counts its frames.

```sh
gstudio worker -j 1 AG-MacBook-Pro      # on the other machine: the host name of the one that renders
gstudio render -j 1 --farm turntable    # here
```

- **Network.** The worker dials out and opens no port. The render listens on TCP 47810 while it
  runs; `GSTUDIO_FARM_PORT` changes that on both. A name without a dot is looked up as `NAME.local`;
  an address or a full name is used as it is.
- **Key.** The first `--farm` render prints a key and the worker asks for it once. Both keep it in
  `~/.config/gstudio/farm.key`; copy the file to a worker nobody sits at. Every message, commands
  and frames alike, is signed with the key, so nobody without it can give a worker a command or a
  render a frame. Nothing is encrypted: anyone on the network can read the project's files. Whoever
  holds the key can run any command on a worker.
- **A new key.** Delete `farm.key` on the machine that renders, render once, replace the file on each
  worker and restart it.
- **Files.** The worker copies the project to its cache, `~/Library/Caches/gstudio/` on macOS and
  `~/.cache/gstudio/` on Linux, and later fetches only what changed. It gets everything but hidden
  files, `renders/`, `build/frames/`, `__pycache__` and symbolic links to directories. The copy
  stays until `gstudio worker clean`, run on the worker, empties the cache. The cache is gstudio's
  own: keep nothing there. The clean leaves a copy that a running render is using, the key and
  whatever a link in the cache points to. `gstudio farm clean`, run in the project on the machine
  that renders, has the workers waiting for it remove their copies of that project. It listens for
  10 seconds, prints each worker that answers and cannot run during a farm render. An older
  worker is only named: clean it there. Both name each copy that stays and then exit 1. A host really named
  `clean` is `clean.local`.
- **Project name.** The project directory's name holds only `a-z`, `A-Z`, `0-9`, `_`, `-` and `.`,
  and does not start with `.`.
- **Tools.** The worker needs what the render command runs, at the same version: `make` and gman
  1.4.0 or later for f3. gstudio does not check the version.
- **Failures.** A worker that is lost, or silent for 20 seconds, gives its frame to another machine.
  A worker whose command fails stops, and its frame renders elsewhere. One worker process per
  machine serves a project; use `-j` for more frames.

## One frame

`gstudio render <name> --frame N` renders only frame N, to the PNG a full render would write, and
makes no movie. It renders even an up-to-date frame, so a preview shows changed assets and lights,
and prints `<png> (<seconds> s)`. The other frames keep the old asset, so run `gstudio clean <name>`
before the next full render.

## Summary

`gstudio summary <name>` renders and writes nothing:

```
turntable: 120 frames, 24 fps, 5 s
render: 6 up to date, 114 to render
time: 1.6 s a frame, about 1:31 for the 114 left, 2 at once
size: about 240 MB of frames
```

Both guesses come from the up-to-date frames, so they need one: the time from their recorded
seconds, the size from their PNGs.

## When a frame is skipped

A full render skips a frame when all three hold: its PNG exists; its record is byte for byte the
frame file just generated; and its command record equals the expanded command line. The records
exist only for a frame whose command exited 0 and left its PNG: rendering a frame removes its
record, command record and PNG first, so a frame whose render failed or was interrupted renders
again on the next run. Changing the template, a channel, the frame count, the command or a parameter
re-renders every frame whose frame file or expanded command it changes. A record left by an older
gstudio has no command record, so its frame renders once more.

A change to a file the template reads, an asset or a light, is not detected. Run
`gstudio clean <name>` after one.

## Clean

`gstudio clean <name>` removes the files that `render` wrote per frame: the records, the command
records, times and pending frame files in `build/frames/`, the PNGs in `renders/<name>/frames/` at
any digit width and the partial movie an interrupted encode leaves. It removes
`renders/<name>/frames/` once that is empty. Movies stay, and so do the files of every other
animation. It prints `<name>: removed N files` and needs neither `anims/<name>/` nor
`gstudio.json`, so it also cleans up after a deleted animation.

## License

BSD-3-Clause; see `LICENSE`.
