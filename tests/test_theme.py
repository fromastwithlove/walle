import curses

import pytest

from walle import theme


def test_theme_of_reads_the_background_brightness():
    assert theme.theme_of(b"\033]11;rgb:ffff/ffff/ffff\033\\\033[?62;22c") == "light"
    assert theme.theme_of(b"\033]11;rgb:1e1e/1e1e/2e2e\a") == "dark"
    assert theme.theme_of(b"\033]11;rgb:f/f/e\033\\") == "light"
    assert theme.theme_of(b"\033[?1;2c") is None


def test_walle_theme_wins_then_claude_code_theme(monkeypatch, tmp_path):
    monkeypatch.setattr(theme, "ask_terminal", lambda: b"")
    monkeypatch.setattr(theme, "HOME", tmp_path)
    assert theme.detect() == "dark"
    (tmp_path / ".claude.json").write_text('{"theme": "light-daltonized"}')
    assert theme.detect() == "light"
    monkeypatch.setenv("WALLE_THEME", "dark")
    assert theme.detect() == "dark"


class Keys:
    """A curses screen that only reads: the keys, then curses.error as when none comes in time."""

    def __init__(self, monkeypatch, *keys):
        self.keys = list(keys)
        for name in ("ungetch", "unget_wch"):
            monkeypatch.setattr(curses, name, lambda key: self.keys.insert(0, key))

    def timeout(self, wait):
        pass

    def get_wch(self):
        if not self.keys:
            raise curses.error("no input")
        return self.keys.pop(0)


def read_all(scr):
    keys, answers = [], []
    while scr.keys:
        try:
            keys.append(theme.next_key(scr, 100, answers))
        except curses.error:
            pass
    return keys, answers


@pytest.mark.parametrize("end", ["\a", "\033\\"])
def test_next_key_takes_the_colour_answer_out_and_keeps_the_keys_around_it(monkeypatch, end):
    answer = f"]11;rgb:ffff/ffff/ffff{end}"
    assert read_all(Keys(monkeypatch, "j", "\033", *answer, "k")) == (["j", "k"], [answer])


def test_next_key_keeps_a_resize_in_the_middle_of_an_answer(monkeypatch):
    keys = ["\033", *"]11;rgb:0/0", curses.KEY_RESIZE, *"/0\a", "k"]
    assert read_all(Keys(monkeypatch, *keys)) == ([curses.KEY_RESIZE, "k"], ["]11;rgb:0/0/0\a"])


@pytest.mark.parametrize("keys", [["\033"], ["\033", "j", "k"], ["\033", "\033", "q"], ["\033", "]", "1", "x"],
                                  ["\033", curses.KEY_UP, "é"], [curses.KEY_DOWN, "]", "1", "1", ";"]])
def test_next_key_passes_everything_else_on_in_order(monkeypatch, keys):
    assert read_all(Keys(monkeypatch, *keys)) == (keys, [])


def test_questions_go_out_once_for_each_return():
    questions = theme.Questions(True)
    assert questions.due("1", 1000) == theme.ASK_PAST_TMUX
    assert [questions.due("1", t) for t in (1000.1, 1000.4, 1001, 1002.1, 9000)] == [b"", theme.ASK, b"", theme.ASK, b""]
    assert questions.due("2", 9001) == theme.ASK_PAST_TMUX
    assert questions.due("2", 9004) == theme.ASK * 2


def test_questions_never_go_past_a_tmux_that_would_type_the_answer():
    questions = theme.Questions(False)
    assert [questions.due("1", t) for t in (1000, 1000.4, 1003)] == [b"", theme.ASK, theme.ASK]
