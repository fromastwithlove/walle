import pytest

from walle.cells import cut, fits, skip, width, wrap

FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"


@pytest.mark.parametrize("text, cells", [
    ("Fix login", 9), ("", 0), ("Fix…", 4), ("ダーク", 6), ("深色模式", 8), ("한국어", 6), ("\uff21\uff76", 3), ("🚀", 2), ("🇯🇵", 2),
    ("e\u0301", 1), ("か\u3099", 2), ("\u1112\u1161\u11ab", 2), ("a\u200bb", 2),
    # Drawn without what curses and tmux count differently.
    ("❤\ufe0f", 1), ("1\ufe0f\u20e3", 1), ("👍\U0001f3fd", 2), (FAMILY, 6), ("a\u00adb", 2), ("a\ud800b", 2),
    ("a\tb\nc", 5), ("✌\ufe0f☝✍\U0001f3fd⛹", 8), ("☰", 2),  # one cell by some or all Unicode tables, two in tmux
    ("\U0001fae9", 2), ("\U0001faff", 2),  # newer than some Pythons' Unicode tables, or than all of them
])
def test_width_counts_the_cells_the_text_is_drawn_in(text, cells):
    assert width(text) == cells == width(cut(text, 99))


@pytest.mark.parametrize("text, room, shown", [
    ("Fix login", 3, "Fix"), ("Fix", 0, ""), ("ダーク", -1, ""), ("ダーク", 4, "ダー"), ("ダーク", 3, "ダ"), ("aダ", 2, "a"),
    ("か\u3099く", 2, "か\u3099"), ("❤\ufe0f ok", 9, "❤ ok"), ("👍\U0001f3fd ok", 9, "👍 ok"),
    (FAMILY, 9, "\U0001f468\U0001f469\U0001f467"), ("❤\ufe0f\u200d🔥", 9, "❤🔥"),
    ("क\u094d\u200dष", 9, "क\u094d\u200dष"),  # a joiner inside a word stays
    ("a\tb\nc\x1b\u2028", 9, "a b c  "), ("a\ud800b", 9, "ab"),
])
def test_cut_keeps_whole_characters_and_draws_no_control_characters(text, room, shown):
    assert cut(text, room) == shown


@pytest.mark.parametrize("text, cells, rest", [
    ("Fix login", 4, "login"), ("ダーク", 0, "ダーク"), ("ダーク", 2, "ーク"), ("ダーク", 3, " ク"), ("か\u3099く", 1, " く"), ("ダ", 9, ""),
])
def test_skip_leaves_a_space_for_half_a_character_so_the_rest_keeps_its_place(text, cells, rest):
    assert skip(text, cells).rstrip() == rest.rstrip()


def test_fits_counts_the_characters_with_the_marks_on_the_last_one():
    assert [fits("か\u3099く", room) for room in (0, 1, 2, 3, 4)] == [0, 0, 2, 2, 3]


@pytest.mark.parametrize("text, room, most, lines", [
    ("Close it? y/n", 9, 4, ["Close it?", "y/n"]),
    ("Close “ダークモード”? y/n", 10, 4, ["Close “ダ", "ークモード", "”? y/n"]),
    ("see /a/long/path here", 8, 4, ["see /a/l", "ong/path", "here"]), ("no room /a/long/path", 7, 4, ["no room", "/a/long", "/path"]),
    ("one two three four", 5, 2, ["one", "two…"]),
    ("ダーク", 1, 4, ["ダ", "ー", "ク"]),
    ("", 9, 4, []),
])
def test_wrap_breaks_at_spaces_and_inside_what_is_wider_than_a_line(text, room, most, lines):
    assert wrap(text, room, most) == lines
