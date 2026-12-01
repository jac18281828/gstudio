# gstudio

gstudio animates a RenderMan render project. A shot template, a `.ribt` file, is RIB written in a
Jinja2 dialect whose values and conditions read the timeline; a channel file says how named values
change over time. gstudio writes
one plain RIB per frame, renders each with [gman](https://github.com/jac18281828/gman) and joins the
frames into an H.264 movie with ffmpeg. The project's assets stay untouched: the template reads them
with `ReadArchive`.

## License

BSD-3-Clause; see `LICENSE`.
