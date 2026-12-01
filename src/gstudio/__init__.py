"""Animate a RenderMan project: render a shot template once per frame and join the frames.

usage: gstudio render|clean NAME

Run from a project's root, which holds anims/NAME/ with two files:

  shot.ribt   a shot template: RIB written as a shots/<shot>/shot.rib is, "../../" paths
              included and no Display, plus the dialect below
  anim.json   the frame rate, the length and the named values that move over time

For each frame the command writes build/frames/NAME_fNNNN.rib, a Display line, a
"# renderer RENDERER" line and the rendered template, and has gman render it to
renders/NAME/frames/NAME_fNNNN.png. Frames number from 1 and pad to four digits, or to the width
of the frame count if wider. After every frame exists it writes renders/NAME/NAME_vNNN.mp4, the
next free version, H.264 in yuv420p at the animation's frame rate, from exactly the N frames of
the animation. A movie is never overwritten. Each frame is composited over opaque black honouring
gman's straight alpha, and the frame size must be even.

gstudio clean NAME removes what NAME's renders left per frame, so the next render renders every
frame: build/frames/NAME_f<digits>.rib and NAME_f<digits>.pending.rib, the frames
renders/NAME/frames/NAME_f<digits>.png at any digit width and an interrupted encode's
renders/NAME/.NAME_v<digits>.partial.mp4. It removes renders/NAME/frames/ once empty and leaves
every movie, build/frames/ and any other animation's files. It prints "NAME: removed N files" and
needs no anims/NAME/.

GMAN names gman (default gman) and RENDERER the renderer (default gmanpathtracer). One gman runs
at a time. A gman that exits non-zero stops the run and leaves the frames already rendered. A
frame is skipped when its PNG exists and its RIB is byte for byte the RIB on record in
build/frames/, which exists only for a frame whose gman exited 0. Rendering a frame removes its
old record and PNG first. A change to a file the template reads, an asset or a light, is not
detected: run gstudio clean NAME after one.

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
  <channel>   each channel's value at this frame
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

"description" and "channels" are optional; any other key, at either level, is an error. "fps" is a
positive integer and "seconds" a positive finite number; fps times seconds must be a whole number
N, computed exactly from the JSON decimal, so 30 times 0.1 is 3. Frame k, for k from 1 to N, takes
a channel's from + (to - from) * (k - 1) / N: frame 1 is from and the last frame stops one step
short of to, so a turn from 0 to 360 loops without repeating a frame. A move that must land on to
adds one frame's time to seconds.

A channel name must be a Python identifier, must not be one of the names above or a Jinja2 global
(range, dict, namespace, cycler, joiner, lipsum) and must be read by the template: a channel the
template never names is an error before any frame renders, and so is an undefined name.

The command exits 0 on success. On any error it exits 1 with one line on stderr; any other
command line prints usage and exits 2.
"""

from gstudio.cli import main

__all__ = ["main"]
