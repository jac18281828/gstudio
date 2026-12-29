# gstudio

gstudio animates a render project. A shot template is the scene in a Jinja2 dialect whose values
and conditions read the timeline; a channel file says how named values change over time. gstudio
writes one plain frame file per frame, runs the steps the project names, such as posing a figure,
renders each frame with the project's command and joins the frames into an H.264 movie with ffmpeg.
The project's assets stay untouched: the template reads them. RenderMan is the example throughout:
the template is RIB, the frame file a RIB and the renderer
[gman](https://github.com/jac18281828/gman).

The boundary: the project owns how a step runs and how one frame renders, gstudio owns when, in
what order and what happens to the output. gstudio knows no renderer, pose or bone.

## Install

gstudio needs `python3` 3.12 or later and `ffmpeg` and `ffprobe` on `PATH` with the `libx264`
encoder; `--loop` needs ffmpeg 6.0 or later with `libsvtav1` too. Jinja2 is the one Python
dependency. The project's render command and steps bring their own tools: gman, for a RenderMan
project.

```sh
uv tool install gstudio                    # the released version, from PyPI
uv tool install --editable ~/src/gstudio   # a clone, for working on gstudio
```

## A project

A project's root holds `gstudio.json` and, for each animation, a directory `anims/<name>/` with
two files:

- the shot template, named by `gstudio.json`: the scene as the renderer reads it, `../../` paths
  included, plus the dialect below. A RenderMan template is RIB whose `Display` names
  `${output}`, or has none when the render command adds it.
- `anim.json`, its channels: the frame rate, the length and the named values that move over time.

The examples here share one made-up project, a robot that turns in one animation and walks in
another:

```
robot/
  gstudio.json
  anims/turntable/    anim.json and shot.ribt
  anims/walk/         anim.json and shot.ribt
  assets/robot/       robot.rib, the whole figure, and the parts it reads
  lights/             studio.rib
```

Its `anims/turntable/shot.ribt` turns the robot by a value that [`anim.json`](#animjson) moves:

```
Display "${output}" "file" "rgba"
Format 1280 720 1
Projection "perspective" "fov" [30]
Translate 0 0 10
WorldBegin
ReadArchive "../../lights/studio.rib"
AttributeBegin
Rotate ${BODY_Y_ROTATION} 0 1 0
ReadArchive "../../assets/robot/robot.rib"
AttributeEnd
WorldEnd
```

Run `gstudio render <name>` from the project's root. It renders the template for each frame, runs
the frame's [steps](#steps), writes the frame file, runs the project's command and joins the frames
into a movie. The template holds no geometry: the geometry stays in the asset, which the template
reads unchanged, so a conditional drops only what the template itself reads.

```sh
gstudio                                            # the commands, and what this project can render
gstudio render --help                              # one command's options
gstudio render turntable
RENDERER=gmanpathtracer gstudio render turntable   # another renderer, see Parameters
gstudio render --loop turntable                    # the movie, and an AVIF that repeats
gstudio render turntable --frame 60                # one frame, no movie
gstudio summary turntable                          # frames, and a guess at time and size
gstudio clean turntable                            # remove its frames; the next render renders all
```

## gstudio.json

`gstudio.json` is a JSON object with these keys; any other key is an error.

| Key | Holds |
|---|---|
| `render` | required, a non-blank string: the command line that renders one frame |
| `template` | required, a non-blank string: the template's file name in `anims/<name>/`, one path component with no `/`, never `.` or `..` |
| `parameters` | optional, an object from a name matching `[A-Z][A-Z0-9_]*` to a string default |
| `steps` | optional, a list of [steps](#steps) run in order before a frame renders |
| `reads` | optional, a list of the files the template or the render command reads, see [what is read](#what-a-step-or-the-project-reads) |

There is no default command and no built-in renderer. A project without `gstudio.json` cannot
render. `gstudio clean` reads no `gstudio.json`.

The robot's runs gman on the frame file and lets the environment choose the renderer:

```json
{
  "render": "gman -r {RENDERER} {input}",
  "template": "shot.ribt",
  "parameters": {"RENDERER": "gmanraytracer"}
}
```

### The command

`render` is a template. It runs through the shell (`/bin/sh -c`), from the project's root, once per
frame, with the environment gstudio inherited; `-v` shows [what it prints](#output). These
placeholders expand before it runs:

| Placeholder | Value |
|---|---|
| `{input}` | `build/frames/<name>_f<k>.pending.rib`, the frame file |
| `{output}` | `renders/<name>/frames/<name>_f<k>.png`, where the command leaves the PNG |
| `{frame}` | the frame's number in decimal, without padding |
| `{name}` | the animation's name |
| `{PARAM}` | each declared parameter |
| `{step}` | each step's output path, by the step's name |

The paths are relative to the project's root. The command's contract: exit 0 and leave a PNG at
`{output}`. The robot's command need not name it, since the template's `Display` does.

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
environment variable. A declared parameter that neither `render` nor a step names is an error. A
project that wants an environment variable to steer its command declares it, as the robot
declares `RENDERER`.

### Errors

Every error is one line, `gstudio: <message>`, on stderr, with exit 1, after whatever a failed
command printed; a wrong command line prints the usage and the reason and exits 2. A `gstudio.json` problem
names the file and the key, placeholder or parameter at fault. A non-zero exit from the command
stops the run, names the frame and the exit code, and leaves the frames already rendered; a missing
PNG stops it naming the frame and the path. A step that fails stops the run in the same way:
`frame 3: the pose step exited 2`, or `frame 3: the pose step wrote no <path>`. `render` checks the
animation name, then `gstudio.json`, then `anims/<name>/`, then the template and `anim.json`, all
before any command runs.

## Steps

A step is work done before a frame renders, such as posing a figure or fitting what it wears to
the pose. The project defines the steps and an animation supplies the [keys](#keys) they read, so
nobody says how often a step runs: a turntable around one pose poses once, a walk poses once per
distinct pose and a held pose is reused for the whole hold.

To walk, the robot is posed and then its clothes adjusted, by two scripts of the project's own in
`tools/`. The pose script blends two poses from `poses/`:

```json
{
  "template": "shot.ribt",
  "parameters": {"RENDERER": "gmanraytracer"},
  "reads": ["lights"],
  "steps": [
    {
      "name": "pose",
      "run": "python3 tools/pose.py assets/robot poses/{POSE.from}.json poses/{POSE.to}.json {POSE.mix} {output}",
      "reads": ["assets/robot", "tools/pose.py", "poses/{POSE.from}.json", "poses/{POSE.to}.json"]
    },
    {"name": "adjust", "run": "python3 tools/adjust.py {pose} {output}", "reads": ["tools/adjust.py"]}
  ],
  "render": "gman -r {RENDERER} {input}"
}
```

Its walk, with six poses a fifth of a second apart, in `anims/walk/anim.json`:

```json
{"fps": 20, "seconds": 1.2, "channels": {
  "POSE": {"keys": {"0": "walk_a", "0.2": "walk_b", "0.4": "walk_c",
                    "0.6": "walk_d", "0.8": "walk_e", "1": "walk_f", "1.2": "walk_a"}}}}
```

and its template, the turntable's but for reading what `adjust` made:

```
ReadArchive "../../${adjust}/robot.rib"
```

The steps belong to the whole project, so its turntable now reads that path too, and holds one pose
with `"POSE": {"keys": {"0": "walk_a"}}` among its channels.

A step has a `name`, a `run` command and optionally `reads`; any other key is an error. A name
matches `[a-z][a-z0-9_]*`, is unique and is not a name the dialect already uses, `input`,
`output`, `frame` or `name`.

`run` follows the grammar of `render`: it runs through `/bin/sh -c` from the project's root, every
value is shell-quoted and `{{` and `}}` are literal braces. It must name `{output}`, and may name:

| Placeholder | Value |
|---|---|
| `{output}` | where the step leaves its result, a file or a directory |
| `{frame}`, `{name}` | the frame's number and the animation's name |
| `{PARAM}` | each declared parameter |
| `{CHANNEL}` | a number channel's value, written as the template writes a number |
| `{CHANNEL.from}`, `{CHANNEL.to}`, `{CHANNEL.mix}` | a channel of names: the two keys around the frame and the way from one to the other |
| `{step}` | an earlier step's output path, by its name |

A step that names a channel the animation lacks, a number channel as `{X.from}`, a channel of
names as `{X}` or a name that is both a channel and a parameter is an error. So is a step whose
output no later step, template or `render` reads.

### What a step or the project reads

gstudio does not watch a step run: a step reads what its `reads` declares. An entry is a path
relative to the project's root, a file or a directory, with the placeholders of `run` except
`{output}` and an earlier step, whose output is already part of the step's name. A directory stands
for every file beneath it that travels to a worker: hidden files, `__pycache__`, `renders/`,
`build/frames/`, `build/steps/` and links to directories are left out. A path outside the project,
or one that matches no file, is an error. There are no globs.

The top-level `reads` names the files the template or the render command reads, assets and lights
among them. It takes the declared parameters only. When any of those files changes, every frame of
the project renders again. A change to a file nothing declares is not detected: run
`gstudio clean <name>` after one, or declare it.

### When a step runs

A step's output is `build/steps/<animation>/<step>/<16 hex digits>`. The digits hash the expanded
command and the path and content of each file the step reads, so a changed pose, script or
parameter names a new output, and a frame that reads it renders again. A step runs only for a frame
about to render and only when its output is missing: a frame that is up to date runs none, and
`render --frame N` renders its frame always and its steps only when their outputs are missing.

Frames rendering at once that need the same output run its step once, and the others wait. A step
sees only its own frame, never the previous frame's output, so frames render in any order and on
any machine; simulation over time is therefore out of reach.

`{output}` is a temporary path beside the final one, whose parent exists. When the command exits 0
and the path exists, gstudio renames it to the final path, so nothing reads an unfinished output,
whatever stopped the command. A script therefore cannot record its own output path: write what the
output reads relative to itself.

gstudio reads the declared files once, as a render starts. Edit none of them while it runs: a step
made from the edit keeps the name of the file as it was.

A full render first removes everything under `build/steps/<animation>/` that none of its frames
names. Two animations that share a pose each build it, so pruning or cleaning one never takes from
the other.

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
ReadArchive "../../assets/robot/torso.rib"
% if time < 2.5
ReadArchive "../../assets/robot/coat.rib"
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
| each number channel | its value at this frame |
| each step | its output path, relative to the project's root |
| `output` | the frame's PNG path, relative to the project's root |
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

`description` and `channels` are optional, since a template may compute every value from `time`; any
other key, at either level, is an error. A channel is `{"from", "to"}` or `{"keys"}`. `fps` is a
positive integer and `seconds` a positive finite number; `fps × seconds` must be a whole number N,
the frame count, computed exactly from the JSON decimal, so 30 × 0.1 is 3.

Frame k, for k from 1 to N, takes a channel's `from + (to − from) · (k − 1) / N`: frame 1 is
`from` and the last frame stops one step short of `to`, so a turn from 0 to 360 loops without
repeating a frame. A move that must land on `to` adds one frame's time to `seconds`.

A channel name must be a Python identifier, must not be a name in the table above, a step's name
or a Jinja2 global (`range`, `dict`, `namespace`, `cycler`, `joiner`, `lipsum`), and must be read
by the template or a step. In a project with steps it is not `name` either. A channel nothing reads
is an error, and so is an undefined name, both before any frame renders.

### Keys

A channel with `keys` moves from key to key, so an animation can go from pose to pose:

```json
"POSE": {"keys": {"0": "walk_a", "0.2": "walk_b"}, "hold": false}
```

`keys` is an object with at least one entry. Each name is a time in seconds, a plain decimal number
written as a string, from 0 to `seconds`; `"1"` and `"1.0"` are one time, and a time given twice is
an error. Entries come in any order. A channel's values are all numbers or all non-blank strings.

Frame k is at time (k − 1) / `fps`. Before the first key the channel holds the first value, after
the last the last, and between two keys it moves linearly in time from one to the next. With
`"hold": true`, false by default, it keeps the earlier key's value until the next.

A channel of numbers is one number, read like any other channel. A channel of names is read by
steps only, as `{POSE.from}`, `{POSE.to}` and `{POSE.mix}`, the fraction of the way from one to the
other. When the mix is 0 or both keys name the same value, `to` equals `from` and the mix is 0, so
a pose reached exactly, held or repeated is always the same command.

## Output

For animation `<name>`, frame k of N:

| Path | Holds |
|---|---|
| `build/frames/<name>_f<k>.pending.rib` | the frame file while its command runs: the rendered template and nothing else |
| `build/frames/<name>_f<k>.rib` | the record: the frame file of a frame whose command succeeded |
| `build/frames/<name>_f<k>.cmd` | the command record: that frame's expanded command line |
| `build/frames/<name>_f<k>.reads` | the record of the files in `reads`, for a project that declares them |
| `build/frames/<name>_f<k>.time` | the seconds that frame took, steps included, for `summary`'s guess |
| `build/steps/<name>/<step>/<16 hex>` | a step's output |
| `renders/<name>/frames/<name>_f<k>.png` | the command's render |
| `renders/<name>/<name>_vNNN.mp4` | the movie: H.264, `yuv420p`, BT.709 colour, at the animation's frame rate |
| `renders/<name>/<name>_vNNN.avif` | with `--loop`, the same frames as an animated AVIF that repeats forever |

gstudio adds no `Display` line and no header of any kind to the frame file: the template writes one
with `${output}`, or the project's command adds what its renderer needs. It keeps its `.rib` suffix
whatever the renderer. Frames number from 1, zero-padded to four digits or to the width of N if
wider. Each frame is composited over opaque black honouring straight alpha, and the frame size must
be even. The movie takes the next free version, counting from 001 across every extension; a movie is
never overwritten.

The run starts with `<name>: N frames, R to render, C up to date`. Each rendered frame then prints a
line when it finishes:

```
frame 374  374/480 done  2.7 s  elapsed 0:03  left 2:23  ETA Fri 14:32
```

`left` and `ETA` average the frames rendered in this run over the frames still to render, shared
among the frames rendering at once. `ETA` appears only while a minute or more is left. The run
ends with `<name>: N frames, R rendered, S skipped`, `encoding N frames`, the movie's path and, with
`--loop`, the loop's.

What the render command and the steps print stays hidden while they succeed, warnings included.
When one fails, everything it printed goes to stderr before gstudio's error. `gstudio render -v`,
or `--verbose`, shows it all as it comes. `gstudio worker` takes `-v` too, and each machine hides or
shows the commands it runs.

## A loop

`gstudio render --loop <name>` also writes the frames as an animated AVIF, beside the movie and with
its version number. When every frame is up to date it only encodes. An AVIF repeats in a web page
with no player and no script:

```html
<img src="turntable_v001.avif" alt="The robot turning">
```

Current browsers play one; many chat and mail programs do not, so send those the movie. A turn whose
channel goes from 0 to 360 repeats without a jump, because its last frame stops one step short of
360.

`--loop` needs ffmpeg 6.0 or later with the `libsvtav1` encoder, and stops before the first frame
when that encoder is missing.
Versions of that encoder before 3.0 refuse frames smaller than 64x64.

## Frames at once

`gstudio render <name>` keeps two frames rendering at once; `-j N`, from 1 to 4, changes that.
Frame 1 renders alone first, since every other frame must match its size. Frames start in order and
may finish in any order, and with `-v` their commands' output interleaves. A command must not share
a scratch file between frames; use `-j 1` for one that does. A failed frame starts no more frames,
and those already rendering finish and are kept.

## A render farm

`gstudio render --farm <name>` shares the frames with every machine that runs a worker for this one.
`-j` counts the frames rendering here; a worker's own `-j`, two by default, counts its frames.

```sh
gstudio worker -j 1 my-mac         # on the other machine: the name of the one that renders
gstudio render -j 1 --farm turntable   # here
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
  files, `renders/`, `build/frames/`, `build/steps/`, `__pycache__` and symbolic links to
  directories. The copy
  stays until `gstudio worker clean`, run on the worker, empties the cache. The cache is gstudio's
  own: keep nothing there. The clean leaves a copy that a running render is using, the key and
  whatever a link in the cache points to. `gstudio farm clean`, run in the project on the machine
  that renders, has the workers waiting for it remove their copies of that project. It listens for
  10 seconds, prints each worker that answers and cannot run during a farm render. An older
  worker is only named: clean it there. Both name each copy that stays and then exit 1. A host
  really named `clean` is `clean.local`.
- **Project name.** The project directory's name holds only `a-z`, `A-Z`, `0-9`, `_`, `-` and `.`,
  and does not start with `.`.
- **Steps.** A worker runs the steps of the frames it renders, once per output across its slots,
  and starts each render with none. Each machine builds its own, since sending a posed figure costs
  more than posing it. A render with steps refuses a worker too old to run them.
- **Tools.** The worker needs what the render command and the steps run, at the same version:
  gman 1.4.0 or later for the robot. gstudio does not check the version.
- **Failures.** A worker that is lost, or silent for 20 seconds, gives its frame to another machine.
  A worker whose step or render command fails stops, and its frame renders elsewhere. One worker
  process per machine serves a project; use `-j` for more frames.

## One frame

`gstudio render <name> --frame N` renders only frame N, to the PNG a full render would write, and
makes no movie. It renders even an up-to-date frame, so a preview shows a changed file, and runs
the steps whose outputs are missing. It prints `<png> (<seconds> s)`. A full render renders the
other frames again when the file is declared in `reads`; otherwise they keep the old one, so run
`gstudio clean <name>` before the next full render.

## Summary

`gstudio summary <name>` renders, runs no step and writes nothing:

```
turntable: 120 frames, 24 fps, 5 s
render: 6 up to date, 114 to render
time: 1.6 s a frame, about 1:31 for the 114 left, 2 at once
size: about 240 MB of frames
```

Both guesses come from the up-to-date frames, so they need one: the time from their recorded
seconds, the size from their PNGs.

## When a frame is skipped

A full render skips a frame when its PNG exists, its record is byte for byte the frame file just
generated, its command record equals the expanded command line and, in a project with `reads`, its
record of the files read matches them. The records exist only for a frame whose command exited 0 and
left its PNG: rendering a frame removes its records and PNG first, so a frame whose render failed or
was interrupted renders again on the next run. Changing the template, a channel, the frame count,
the command or a parameter re-renders every frame whose frame file or expanded command it changes. A
record left by an older gstudio has no command record, so its frame renders once more. A step's
output path is in every frame file or command line that reads it, so a new output renders its frames
again.

A change to a file the template or the render command reads, an asset or a light, renders every
frame again once the file is declared in `reads`. A step detects a change to the files in its own
`reads`. A change to an undeclared file is not detected: run `gstudio clean <name>` after one.

## Clean

`gstudio clean <name>` removes what `render` wrote for the animation: the records, the command
records, records of files read, times and pending frame files in `build/frames/`, the PNGs in
`renders/<name>/frames/` at any digit width, the step outputs in `build/steps/<name>/` and the
partial movie or loop an interrupted encode leaves. It follows no symbolic link there and removes
`renders/<name>/frames/` once that is empty. Movies and loops stay, and so do the files of every
other animation. It prints `<name>: removed N files` and needs neither `anims/<name>/` nor
`gstudio.json`, so it also cleans up after a deleted animation.

## Contributing

Bug reports, fixes and features are welcome.
[CONTRIBUTING.md](https://github.com/jac18281828/gstudio/blob/main/CONTRIBUTING.md) covers setup,
the checks to run and pull requests.

## License

BSD-3-Clause; see `LICENSE`.
