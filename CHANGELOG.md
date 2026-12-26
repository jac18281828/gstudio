# 0.1.1 (2026-12-26)

* from this version on, each version has a GitHub release, with its changelog, the wheel and the source archive
* the `gstudio` command is unchanged since 0.1.0

# 0.1.0 (2026-12-26)

First release.

* `gstudio render NAME` renders a Jinja2 shot template once per frame through the command the project names in `gstudio.json`, then joins the frames into an H.264 movie with ffmpeg
* templates read the timeline, channels from `anim.json`, `lerp`, `clamp`, `smoothstep` and trigonometry; a misspelled name or a nan is an error, never a silent blank
* two frames render at once, or 1 to 4 with `-j`; each finished frame reports its time and an ETA
* frames whose frame file and command are unchanged are skipped on the next run
* `gstudio render --frame N NAME` renders one frame and makes no movie
* `gstudio summary NAME` reports what is left to render and guesses the time left and the size of all the frames
* `gstudio clean NAME` removes an animation's frames and keeps its movies
