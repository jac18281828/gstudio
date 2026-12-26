"""The one exception gstudio raises for a problem it can name, and an error put on one line."""


class GstudioError(Exception):
    pass


def one_line(error: Exception) -> str:
    return " ".join(str(error).split()) or type(error).__name__
