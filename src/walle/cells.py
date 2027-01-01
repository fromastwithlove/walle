"""Text by the cells it takes in a terminal: some characters take two, others none."""

import re
from functools import lru_cache
from unicodedata import category, east_asian_width

# Left out when drawn: curses and tmux count these differently, or curses refuses them (surrogates). A joiner goes only
# after an emoji, as Hindi and other scripts use it inside words.
LEFT_OUT = re.compile("[\u00ad\ufe0e\ufe0f\ufeff\ud800-\udfff\U0001f3fb-\U0001f3ff]"
                      "|(?<=[\u2190-\u2bff\ufe0f\U0001f000-\U0001faff])\u200d")
# Two cells in tmux: emoji that take a skin tone but are narrow on their own, and symbols that are wide since Unicode 16,
# which older Pythons don't know.
WIDE = re.compile("[\u261d\u26f9\u270c\u270d\U0001f1ae\U0001f3cb\U0001f3cc\U0001f574\U0001f575\U0001f590"
                  "\u2630-\u2637\u268a-\u268f\U0001d300-\U0001d356\U0001d360-\U0001d376]")
CONTROL = {c: " " for c in (*range(32), *range(127, 160), 0x2028, 0x2029)}  # a tab or newline would move the cursor


def char_width(c):
    kind = category(c)
    if (kind in ("Mn", "Me", "Cf", "Cs") or "\U0001f3fb" <= c <= "\U0001f3ff"
            or "\u1160" <= c <= "\u11ff"):  # vowels and finals of decomposed Korean
        return 0
    # An emoji newer than this Python's tables is unassigned there.
    return 2 if east_asian_width(c) in "WF" or WIDE.match(c) or kind == "Cn" and "\U0001f300" <= c <= "\U0001faff" else 1


# Cached, as the list asks for the same texts on every key.
@lru_cache(4096)
def width(text):
    return len(text) if text.isascii() else sum(map(char_width, text))


def fits(text, room):
    """How many characters of text fit in room cells, with the marks on the last one."""
    if text.isascii():
        return max(0, min(len(text), room))
    for n, c in enumerate(text):
        room -= char_width(c)
        if room < 0:
            return n
    return len(text)


@lru_cache(4096)
def cut(text, room):
    """What to draw of text in room cells."""
    return LEFT_OUT.sub("", text[:fits(text, room)].translate(CONTROL))


def skip(text, cells):
    """Text from that cell on; half of a wide character becomes a space."""
    n = fits(text, cells)
    if n < len(text) and width(text[:n]) < cells:
        return " " + text[fits(text, cells + 1):]
    return text[n:]


def wrap(text, room, most):
    """At most `most` lines of room cells, broken at spaces; a word wider than a line starts on the one before."""
    lines = []
    for word in text.split():
        left = room - width(lines[-1]) - 1 if lines else 0
        if 0 < left and (width(word) <= left or width(word) > room):
            n = fits(word, left)
            lines[-1] += " " * (n > 0) + word[:n]
            word = word[n:]
        while word:
            n = max(1, fits(word, room))
            lines.append(word[:n])
            word = word[n:]
    return lines if len(lines) <= most else lines[:most - 1] + [cut(lines[most - 1], room - 1) + "…"]
