# 0.3.1 (2026-12-28)

* `gstudio render --loop NAME` also writes the frames as an animated AVIF that repeats forever, for a web page, beside the movie and with its version number. It needs ffmpeg 6.0 or later with the `libsvtav1` encoder
* what the render command and the steps print stays hidden unless one fails, when all of it is shown. `-v` or `--verbose` on `gstudio render` and `gstudio worker` shows it as it comes
* a movie has the colours of its frames: it is converted to BT.709 and tagged so. Movies from earlier versions were BT.601 with no tag, and players showed red as slightly orange; render again to replace one, which renders no up-to-date frame

# 0.3.0 (2026-12-26)

* a project can name `steps` in `gstudio.json`, commands run before a frame renders, such as posing a figure and then fitting its clothes. Each step says what it `reads`, and runs only when its command or one of those files changes: a turntable around one pose poses once, a walk once per distinct pose
* a channel in `anim.json` can take `keys`, values at given times. Numbers move from key to key; names, such as poses, reach a step as `{POSE.from}`, `{POSE.to}` and `{POSE.mix}`. `"hold": true` keeps each value until the next key
* a project can list the files its template or render command reads in a top-level `reads`; a change to one renders every frame again
* `gstudio render --farm` runs a frame's steps on the machine that renders it. A project with steps needs every worker on this version, with the steps' own tools installed; a project without them still renders on 0.2 workers
* templates can read `${output}`, the frame's PNG path, so `output` is no longer a channel name

# 0.2.1 (2026-12-26)

* `gstudio farm clean`, run in a project on the machine that renders, has every waiting worker remove its copy of that project. It names each worker that answers and exits 1 if none does or a copy stays. Workers need this version; an older one is named and left alone
* `gstudio worker clean` empties the whole cache, carries on past a copy it cannot remove and names each one that stays
* each command has its own `--help`, `gstudio --version` prints the version and a mistake on the command line says what is wrong
* `gstudio worker -j N clean` is refused, where it used to empty the cache
* `gstudio render --farm` refuses a project directory whose name a worker cannot use, such as one with a space, where it used to stop the workers

# 0.2.0 (2026-12-26)

* `gstudio render --farm NAME` shares the frames with other machines on the network; on each, run `gstudio worker HOST`, HOST being the one that renders. The worker opens no port, copies the project once and then fetches only what changed. Every message is signed with a key you enter once per worker; nothing is encrypted
* a lost, frozen or failing worker's frame renders on another machine
* `gstudio worker clean` removes the project copies a worker keeps
* `gstudio` alone lists the project's animations, each as the command that renders it, with its length or why it cannot render. It exits 0, where it used to exit 2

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
