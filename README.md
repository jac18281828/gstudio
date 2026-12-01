# gstudio

gstudio animates a RenderMan render project. A shot template, a `.ribt` file, holds RIB with
`${NAME}` placeholders; a channel file says how each placeholder changes over time. gstudio writes
one plain RIB per frame, renders each with [gman](https://github.com/jac18281828/gman) and joins the
frames into an H.264 movie with ffmpeg. The project's assets stay untouched: the template reads them
with `ReadArchive`.
