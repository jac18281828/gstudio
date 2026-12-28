"""The exception gstudio raises for a problem it can name, its interrupted kind and one_line."""


class GstudioError(Exception):
    pass


class Interrupted(GstudioError):
    """What a command did does not matter: Ctrl-C stopped it."""


def one_line(error: Exception) -> str:
    return " ".join(str(error).split()) or type(error).__name__
