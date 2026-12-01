# gstudio

gstudio animates a RenderMan render project. A shot template, a `.ribt` file, is RIB written in a
Jinja2 dialect whose values and conditions read the timeline; a channel file says how named values
change over time. gstudio writes
one plain RIB per frame, renders each with [gman](https://github.com/jac18281828/gman) and joins the
frames into an H.264 movie with ffmpeg. The project's assets stay untouched: the template reads them
with `ReadArchive`.

## Install

gstudio needs `python3` 3.12 or later, [gman](https://github.com/jac18281828/gman) 1.4.0 or later
on `PATH` (`GMAN=<path>` overrides it) and `ffmpeg` and `ffprobe` on `PATH` with the `libx264`
encoder. Jinja2 is the one Python dependency.

```sh
uv tool install --editable ~/src/gstudio
```

## An animation

An animation is a directory `anims/<name>/` in the project, holding two files:

- `shot.ribt`, a shot template: RIB written exactly as a `shots/<shot>/shot.rib` is, `../../`
  paths included and with no `Display`, plus the dialect below.
- `anim.json`, its channels: the frame rate, the length and the named values that move over time.

Run `gstudio render <name>` from the project's root. It renders the template for each frame,
writes that frame's RIB, renders it with gman and joins the frames into a movie. The template
holds no geometry: the geometry stays in the asset, which the template reads unchanged, so a
conditional drops only what the template itself reads.

```sh
gstudio render turntable                  # gmanraytracer by default
RENDERER=gmanpathtracer gstudio render turntable
GMAN=/path/to/gman gstudio render turntable
gstudio clean turntable                   # remove its frames, so the next render renders them all
```

`gstudio clean <name>` removes the files that `render` wrote per frame: the records and the RIBs
of interrupted frames in `build/frames/`, the PNGs in `renders/<name>/frames/` at any digit width
and the partial movie an interrupted encode leaves. It removes `renders/<name>/frames/` once that
is empty. Movies stay, and so do the files of every other animation. It prints
`<name>: removed N files` and needs no `anims/<name>/`, so it also cleans up after a deleted
animation.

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
| `build/frames/<name>_f<k>.rib` | the frame's `Display` line, a `# renderer <renderer>` line, then the rendered template |
| `renders/<name>/frames/<name>_f<k>.png` | gman's render of that RIB |
| `renders/<name>/<name>_vNNN.mp4` | the movie: H.264, `yuv420p`, at the animation's frame rate |

Frames number from 1, zero-padded to four digits or to the width of N if wider. Each frame is
composited over opaque black honouring gman's straight alpha, and the frame size must be even.
The movie takes the next free version, counting from 001 across every extension; a movie is never
overwritten.

gman runs once per frame, one at a time. A gman that exits non-zero stops the run, names the frame
and leaves the frames already rendered.

## When a frame is skipped

A frame is skipped when its PNG exists and the RIB just generated is byte for byte the RIB on
record in `build/frames/`. That record exists only for a frame whose gman exited 0: rendering a
frame removes its old record and PNG first, so a frame whose render failed or was interrupted
renders again on the next run. Changing the template, a channel, the frame count or the renderer
re-renders every frame whose RIB it changes.

A change to a file the template reads, an asset or a light, is not detected. Run
`gstudio clean <name>` after one.

## License

BSD-3-Clause; see `LICENSE`.
