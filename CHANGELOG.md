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
