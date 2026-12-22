"""Dark or light: which colours suit the terminal's background."""

import curses
import json
import os
import re
import select
import termios
import time
from pathlib import Path

from .common import HOME


DATA = Path(__file__).resolve().parent / "data"
ASK = b"\033]11;?\033\\"
# The same question from a pane to the terminal itself: tmux keeps the answer, and tells panes that ASK from then on.
ASK_PAST_TMUX = b"\033Ptmux;" + ASK.replace(b"\033", b"\033\033") + b"\033\\"
ANSWER_GAP = 25  # ms the rest of an answer may take after its Esc


def ask_terminal(timeout=1.0):
    """The terminal's answer to "what's your background colour?" (OSC 11), or b"" without one. The device
    attributes query after it gets an answer from every terminal, so one that ignores OSC 11 costs no wait."""
    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return b""
    buf = b""
    try:
        old = termios.tcgetattr(fd)
        raw = termios.tcgetattr(fd)
        raw[3] &= ~(termios.ICANON | termios.ECHO)
        termios.tcsetattr(fd, termios.TCSANOW, raw)
        try:
            os.write(fd, ASK + b"\033[c")
            end = time.time() + timeout
            while not re.search(rb"\033\[\?[\d;]*c", buf) and time.time() < end:
                if not select.select([fd], [], [], max(0, end - time.time()))[0]:
                    break
                buf += os.read(fd, 256)
        finally:
            termios.tcsetattr(fd, termios.TCSAFLUSH, old)
    except (OSError, termios.error):
        pass
    finally:
        os.close(fd)
    return buf


def theme_of(reply):
    """"light" or "dark" from an OSC 11 answer like rgb:ffff/ffff/ffff, or None without a colour in it."""
    m = re.search(rb"rgb:([0-9a-f]+)/([0-9a-f]+)/([0-9a-f]+)", reply, re.I)
    if not m:
        return None
    r, g, b = (int(x, 16) / (16 ** len(x) - 1) for x in m.groups())
    return "light" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "dark"


def claude_theme():
    """Claude Code's own /theme choice, as a hint when the terminal doesn't say."""
    try:
        theme = json.loads((HOME / ".claude.json").read_text()).get("theme") or ""
    except (OSError, ValueError, AttributeError):
        return None
    return "light" if theme.startswith("light") else "dark" if theme else None


def chosen():
    """$WALLE_THEME when it says dark or light, else None."""
    want = os.environ.get("WALLE_THEME", "auto").lower()
    return want if want in ("dark", "light") else None


def detect():
    """$WALLE_THEME (dark or light), else the terminal's background, else Claude Code's theme, else dark."""
    return chosen() or theme_of(ask_terminal()) or claude_theme() or "dark"


class Questions:
    """When the running list asks for the background: once each time looks, tmux.conf's count of your returns to the
    terminal, moves."""

    def __init__(self, past_tmux):
        self.past_tmux, self.looks, self.left = past_tmux, None, []

    def due(self, looks, now):
        """What to write now: the question to the terminal, then the ones to tmux for what it heard, the last for a slow
        connection."""
        if looks != self.looks:
            self.looks = looks
            self.left = [(now, ASK_PAST_TMUX)] * self.past_tmux + [(now + 0.3, ASK), (now + 2, ASK)]
        out = b"".join(text for at, text in self.left if at <= now)
        self.left = [(at, text) for at, text in self.left if at > now]
        return out


def next_key(scr, wait, answers):
    """The next key within wait ms (-1: no limit), or curses.error. An answer to ASK goes to answers and also
    raises curses.error, so it never counts as keys."""
    scr.timeout(wait)
    key = scr.get_wch()
    if key != "\033":
        return key
    scr.timeout(ANSWER_GAP)
    read, text, whole = [], "", False
    while not whole and "]11;".startswith(text[:4]):
        try:
            read.append(scr.get_wch())
        except curses.error:
            break
        text = "".join(k for k in read if isinstance(k, str))
        whole = text.startswith("]11;") and text.endswith(("\a", "\033\\"))
    for k in reversed(read):
        if isinstance(k, int):
            curses.ungetch(k)
        elif not whole:
            curses.unget_wch(k)
    if whole:
        answers.append(text)
        raise curses.error("the terminal's answer, not a key")
    return key
