"""Text output of the command-line programs."""
import sys


def utf8_output() -> None:
    """Print UTF-8 whatever the computer's legacy encoding is. On Windows a pipe (the desktop app
    reading the engine) or a file gets cp1252 or similar, and printing Chinese would raise."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="backslashreplace")
