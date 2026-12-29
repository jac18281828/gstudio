"""Animate a render project: render a shot template once per frame and join the frames.

A project's steps, such as posing a figure and fitting what it wears, run before a frame renders.

usage: gstudio render [-j 1-4] [--farm] [--loop] NAME | gstudio render --frame N NAME |
       gstudio summary|clean NAME | gstudio worker [-j 1-4] HOST |
       gstudio worker clean | gstudio farm clean

A render project, RenderMan for one, keeps the files its renderer reads and a shot template per
animation. Run gstudio from the project's root, which holds gstudio.json and anims/NAME/ with two
files:

  shot.ribt   a shot template, named by gstudio.json: the scene as the renderer reads it, plus the
              dialect below
  anim.json   the frame rate, the length and the named values that move over time

gstudio.json says how one frame renders; gstudio never learns what renderer is behind it, nor what
a pose or a bone is. It is a JSON object with these keys and no others:

  render      required, the command line that renders one frame
  template    required, the template's file name in anims/NAME/: one path component
  parameters  optional, an object from a name matching [A-Z][A-Z0-9_]* to a string default
  steps       optional, a list of steps run in order before a frame renders
  reads       optional, a list of the files the template or the render command reads

  {
    "render": "make frame RIB={input} OUT={output} RENDERER={RENDERER}",
    "template": "shot.ribt",
    "parameters": {"RENDERER": "gmanraytracer"}
  }

That is one project's command, shown as an example. render is a template that runs through
/bin/sh -c, from the project's root, once per frame, with gstudio's environment. These
placeholders expand before it runs:

  {input}     build/frames/NAME_fNNNN.pending.rib, the frame file
  {output}    renders/NAME/frames/NAME_fNNNN.png, where the command leaves the frame's PNG
  {frame}     the frame's number in decimal, unpadded
  {name}      the animation's name
  {PARAM}     each declared parameter
  {step}      each step's output path, by the step's name

Every expanded value is shell-quoted, so write a placeholder bare, never inside quotes of the
command's own. {{ and }} are literal braces, so ${{HOME}} reaches the shell as ${HOME}; any other
brace and any unknown placeholder is an error. A parameter's default is replaced by an environment
variable of the same name, set to any value including the empty string; no other environment
variable is read. A declared parameter that neither render nor a step names is an error. A
gstudio.json that breaks any rule is an error naming the file and the key, placeholder or parameter
at fault, before the first frame renders. There is no default command.

The command must exit 0 and leave a PNG at {output}. A non-zero exit or a missing PNG stops the run
with an error naming the frame and leaves the frames already rendered.

What the command and the steps print stays hidden while they succeed, warnings included. When one
fails, everything it printed goes to stderr before gstudio's error. render -v, or --verbose, shows
it all as it comes. gstudio worker takes -v too: each machine hides or shows the commands it runs.

For each frame render runs the frame's steps, writes the rendered template, and nothing else, to
build/frames/NAME_fNNNN.pending.rib, and runs the command. The template or the command adds whatever
the renderer needs: a Display line with ${output}, an option, a driver. Frames number from 1 and pad
to four digits, or to the width of the frame count if wider.

render keeps two frames rendering at once, or the number -j gives, from 1 to 4. Frame 1 renders
alone first, since every other frame must match its size. Frames start in order and may finish in
any order, and with -v their commands' output interleaves. A command must not share a scratch file
between frames; -j 1 renders one at a time. A failed frame starts no more; those already rendering
finish and are kept. render first prints how many frames it has to render; each rendered frame then
prints its number, how many frames are done, the seconds it took, the time elapsed, the time left
and, while a minute or more is left, the time the last frame should finish.
After every frame exists render writes renders/NAME/NAME_vNNN.mp4, the next free version, H.264 in
yuv420p at the animation's frame rate, from exactly the N frames of the animation. A movie is
never overwritten. Each frame is composited over opaque black honouring straight alpha, and the
frame size must be even.

render --loop also writes the same frames as an animated AVIF that repeats forever, for a web page:
renders/NAME/NAME_vNNN.avif, with the movie's version number. It needs ffmpeg 6.0 or
later with the libsvtav1 encoder, and stops before the first frame when that encoder is missing.

render --frame N renders only frame N, to the PNG a full render would write, even if that frame is
up to date, and makes no movie. It runs the steps whose outputs are missing and prints the PNG with
its seconds. After a change to a file that nothing declares in reads, the other frames are still
old: run gstudio clean NAME before the next full render.

A step is an object with a name, a run command and optionally reads, such as

  {"name": "pose",
   "run": "python3 tools/pose.py poses/{POSE.from}.json poses/{POSE.to}.json {POSE.mix} {output}",
   "reads": ["tools/pose.py", "poses/{POSE.from}.json", "poses/{POSE.to}.json"]}

A name matches [a-z][a-z0-9_]*, is unique and is not a name the dialect already uses, input, output,
frame or name. run follows the grammar of render, must name {output} and may name {frame}, {name},
the parameters, a number channel as {CHANNEL}, a channel of names as {CHANNEL.from}, {CHANNEL.to}
and {CHANNEL.mix} and an earlier step, which expands to its output path. A number is written as the
template writes it. A step that names a channel the animation lacks, or one of the wrong kind, or a
name that is both a channel and a parameter is an error, and so is a step whose output no later
step, template or render reads.

reads lists paths relative to the project's root, each a file or a directory, with the placeholders
of run except {output} and an earlier step. A directory stands for every file beneath it that a
worker would be sent. A path outside the project or one that matches no file is an error; there are
no globs. The top-level reads takes the parameters only, and a change to any of its files renders
every frame again. gstudio does not watch a command run: it detects a change to a declared file
only, so run gstudio clean NAME after a change to any other.

A step's output is build/steps/NAME/<step>/<16 hex digits>, a file or a directory, and the digits
hash the expanded command and the path and content of each file the step reads. {output} is a
temporary path beside the final one, renamed to it when the command exits 0 and the path exists, so
nothing reads an unfinished output and a script cannot record its own output path. A step runs for
a frame about to render whose output is missing, once for all the frames that need that output at
the same time. A failed step stops the run: "frame 3: the pose step exited 2". A full render first
removes everything under build/steps/NAME/ that none of its frames names. Pruning and clean follow
no symbolic link there.

render --farm shares the frames with every Mac running gstudio worker HOST, HOST being this one: see
gstudio.farm and gstudio.worker. A worker runs the steps of its own frames, so it needs their tools,
and build/steps never travels. gstudio worker clean, on the worker's machine, empties the cache of
project copies it keeps. gstudio farm clean, here, has the workers waiting for this machine remove
their copies of this project: see gstudio.farm_clean.

gstudio summary NAME renders nothing, runs no step and writes nothing. It prints the frame count,
rate and length, the frames up to date and to render, and a guess at the render time and the size of
all the frames. Both guesses come from the up-to-date frames, so they need one: the time from the
seconds recorded in build/frames/NAME_fNNNN.time, at two frames at once, the size from the PNGs.

gstudio clean NAME removes what NAME's renders left, so the next render renders every frame:
build/frames/NAME_f<digits>.rib, .pending.rib, .cmd, .reads and .time, the frames
renders/NAME/frames/NAME_f<digits>.png at any digit width, the step outputs in build/steps/NAME/ and
an interrupted encode's renders/NAME/.NAME_v<digits>.partial.mp4 or .partial.avif. It removes
renders/NAME/frames/ once empty and leaves every movie and loop, build/frames/ and any other
animation's files. It prints "NAME: removed N files" and needs neither anims/NAME/ nor gstudio.json.

A full render skips a frame when its PNG exists, its frame file is byte for byte the record
build/frames/NAME_fNNNN.rib, the expanded command line equals the command record
build/frames/NAME_fNNNN.cmd and, in a project with reads, the hash of the files read equals
build/frames/NAME_fNNNN.reads. The records exist only for a frame whose command exited 0 and left
its PNG. Rendering a frame removes its records and PNG first, so a changed template, command,
parameter, step output or declared file re-renders every frame it changes.

The dialect is Jinja2, configured and never extended, rendering in the immutable sandbox with
strict undefined names. A template is one file: include, import and extends fail.

  ${ expression }     a value; ${BODY_Y_ROTATION} is the plain substitution
  {% ... %}           a block
  % if time < 2.5     a line whose first non-blank character is % is a line statement
  {# ... #}           a template comment

RIB's own # and ## comment lines pass through unchanged, unless one contains a delimiter. A
number a template emits is plain decimal, never an exponent, to 12 significant digits; a nan or
inf is an error. A string passes through.

Jinja2 reads "${-" and "-}" as whitespace control: "Translate ${-X} 0 0" would render
"Translate5 0 0" without a word. A template containing either is an error naming its line, before
any frame renders. Write a negative as ${ -x }.

A template reads these names:

  frame       the frame's number, 1 to N
  time        (frame - 1) / fps, in seconds
  fps         the frame rate
  frames      N, the frame count
  seconds     the animation's length
  <channel>   each number channel's value at this frame
  <step>      each step's output path, relative to the project's root
  output      the frame's PNG path, relative to the project's root
  lerp(a, b, u)           a + (b - a) * u
  clamp(x, lo, hi)        x bounded to lo and hi
  smoothstep(e0, e1, x)   the cubic Hermite step: 0 at or below e0, 1 at or above e1
  sin cos tan asin acos atan atan2 sqrt hypot radians degrees pi
              Python's math module, angles in radians: RIB's Rotate takes degrees, so write
              Rotate ${ degrees(atan2(dz, dx)) } 0 1 0; sqrt(-1) is a template error

anim.json is exactly this shape:

  {
    "description": "One full turn about y in 5 seconds.",
    "fps": 24,
    "seconds": 5,
    "channels": {"BODY_Y_ROTATION": {"from": 0, "to": 360}}
  }

"description" and "channels" are optional; any other key, at either level, is an error. A channel is
{"from", "to"} or {"keys"}, with an optional "hold". "fps" is a positive integer and "seconds" a
positive finite number; fps times seconds must be a whole number N, computed exactly from the JSON
decimal, so 30 times 0.1 is 3. Frame k, for k from 1 to N, takes a channel's
from + (to - from) * (k - 1) / N: frame 1 is from and the last frame stops one step short of to, so
a turn from 0 to 360 loops without repeating a frame. A move that must land on to adds one frame's
time to seconds.

  "POSE": {"keys": {"0": "walk_a", "0.2": "walk_b"}, "hold": false}

keys is an object with at least one entry, each name a time in seconds, a plain decimal number
written as a string, from 0 to seconds; "1" and "1.0" are one time and a time given twice is an
error. The values are all numbers or all non-blank strings. Frame k is at time (k - 1) / fps. Before
the first key the channel holds the first value and after the last the last; between two keys it
moves linearly from one to the next, or keeps the earlier one when hold is true. A number channel
is one number. A channel of names is read by steps only, as {POSE.from}, {POSE.to} and {POSE.mix};
when the mix is 0 or both keys name one value, to equals from and the mix is 0.

A channel name must be a Python identifier, must not be one of the names above, a step's name or a
Jinja2 global (range, dict, namespace, cycler, joiner, lipsum), nor name in a project with steps,
and must be read by the template or a step: a channel nothing reads is an error before any frame
renders, and so is an undefined name.

gstudio alone prints its help and the project's animations, each as the command that renders it,
with its length or why it cannot render. gstudio COMMAND --help lists a command's arguments, and
gstudio --version prints the version.

The command exits 0 on success. On any error it exits 1 with one line on stderr, after whatever a
failed command printed; on a wrong command line it prints the usage and what is wrong on stderr and
exits 2.
"""

from gstudio.cli import main

__all__ = ["main"]
