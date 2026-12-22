"""The new-worktree form: in a tmux popup over the middle of the workspace, or over the list outside tmux."""

import curses
import json
import locale
import os
import threading
import time
from pathlib import Path

from .common import WalleError
from .sessions import SPINNER
from .theme import next_key
from .tui import SafeScreen, make_palette
from .workspace import tmux, tmux_open
from .worktrees import (
    add_worktree, base_of, branch_of, branch_types, clean_branch, clean_name, fetch_origin, has_origin, lookup,
    TICKET_AT_START, parse_spec, session_label, ticket_prompt, valid_branch
)


WIDTH, HEIGHT = 76, 18
NEW = {"name": None}  # the "new branch" entry of the pick list

HINTS = {
    "name": [("⏎", "next"), ("esc", "cancel")],
    "exists": [("⏎", "open Claude there"), ("esc", "back")],
    "pick": [("↑ ↓", "pick"), ("⏎", "use it"), ("esc", "back")],
    "type": [("← →", "or first letter"), ("⏎", "next"), ("esc", "back")],
    "branch": [("⏎", "create"), ("esc", "change the type")],
}


def ticket_upper(text):
    text = clean_name(text)
    m = TICKET_AT_START.match(text)
    return m.group(1).upper() + text[m.end(1):] if m else text


class Field:
    """One line of text with a cursor; filt keeps it to what the field accepts."""

    def __init__(self, filt):
        self.filt, self.text, self.pos = filt, "", 0

    def set(self, text):
        self.text = self.filt(text)
        self.pos = len(self.text)

    def key(self, ch):
        """True when ch was for the field."""
        t, p = self.text, self.pos
        if ch in (curses.KEY_LEFT, "\x02"):
            self.pos = max(0, p - 1)
        elif ch in (curses.KEY_RIGHT, "\x06"):
            self.pos = min(len(t), p + 1)
        elif ch in (curses.KEY_HOME, curses.KEY_UP, "\x01"):
            self.pos = 0
        elif ch in (curses.KEY_END, curses.KEY_DOWN, "\x05"):
            self.pos = len(t)
        elif ch == "\x15":
            self.put("", t[p:])
        elif ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
            if p:
                self.put(t[:p - 1], t[p:])
        elif ch == curses.KEY_DC:
            self.put(t[:p], t[p + 1:])
        elif isinstance(ch, str) and ch.isprintable():
            self.put(t[:p] + ch, t[p:])
        else:
            return False
        return True

    def put(self, head, tail):
        self.text = self.filt(head + tail)
        self.pos = min(len(self.filt(head)), len(self.text))


class Form:
    def __init__(self, scr, root, palette, framed, preset=None):
        """preset fills the form for an issue: {"name", "type", "prompt"}."""
        self.scr, self.root, self.C, self.framed = SafeScreen(scr), root, palette, framed
        self.types = branch_types(root)
        self.name = Field(ticket_upper)
        self.branch = Field(lambda t: clean_branch(t, self.spec and self.spec["ticket"]))
        self.stage, self.spec, self.found, self.pick, self.type_i = "name", None, [], 0, 0
        self.error, self.busy, self.result, self.on, self.tail = "", None, None, None, ""
        self.base = base_of(root)
        self.fetch = "running" if has_origin(root) else None
        self.seen_fetch = self.fetch
        if self.fetch:
            threading.Thread(target=self.fetch_origin, daemon=True).start()
        self.preset = preset
        if preset:
            self.name.set(preset["name"])
            self.preview()
            self.type_i = self.types.index(preset["type"]) if preset.get("type") in self.types else 0

    def fetch_origin(self):
        ok = fetch_origin(self.root)
        self.base = base_of(self.root)
        self.fetch = ok

    # ---------- steps ----------

    def preview(self):
        self.spec = parse_spec(self.name.text)
        self.found = lookup(self.root, self.spec) if self.spec else []

    def folder(self):
        return Path(self.root) / ".worktrees" / self.spec["name"]

    def submit_name(self):
        if not self.spec:
            self.error = "Type a ticket (ABC-123) or a name."
        elif self.folder().is_dir():
            self.stage, self.on = "exists", branch_of(self.folder()) or self.spec["branch"]
        elif self.fetch == "running":
            self.busy = {"text": "Looking on origin…", "done": lambda: self.fetch != "running",
                         "then": self.after_lookup, "cancel": True}
        else:
            self.after_lookup()

    def after_lookup(self):
        self.preview()
        if not self.found:
            self.to_type()
        elif len(self.found) == 1 and not self.found[0]["worktree"]:
            self.create(self.found[0])
        else:
            self.stage, self.pick = "pick", 0

    def to_type(self):
        self.tail = self.spec["branch"] + ("-" if self.spec["branch"] == self.spec["ticket"] else "")
        if len(self.types) > 1:
            self.stage = "type"
        else:
            self.to_branch()

    def to_branch(self):
        """The whole name goes in the field, so its type can be changed there too."""
        self.branch.set(f"{self.types[self.type_i]}/{self.tail}")
        self.stage = "branch"

    def submit_branch(self):
        name = self.branch.text.strip("-_/")
        if not name.rsplit("/", 1)[-1].strip("-_"):
            self.error = "Type the rest of the branch name."
        elif not valid_branch(self.root, name):
            self.error = f"{name} isn't a valid branch name."
        else:
            self.create(name)

    def create(self, branch):
        spec, out = self.spec, {}

        def work():
            notes = []
            try:
                out["made"] = add_worktree(self.root, spec, branch, notes)
                out["notes"] = notes
            except WalleError as e:
                out["error"] = str(e)
            except Exception as e:
                out["error"] = f"Couldn't create it: {e}"

        def then():
            if "error" in out:
                self.error = out["error"]
                return
            folder, label = out["made"]
            prompt = self.preset["prompt"] if self.preset else ticket_prompt(spec["ticket"], self.root)
            self.result = {"cwd": folder, "label": label, "prompt": prompt, "notes": out["notes"]}

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.busy = {"text": f"Creating .worktrees/{spec['name']}…", "done": lambda: not thread.is_alive(), "then": then}

    def open_there(self, folder, branch):
        name = Path(folder).name
        self.result = {"cwd": folder, "label": session_label(branch, self.spec["ticket"]), "prompt": None,
                       "notes": [f"{name} already had {branch} checked out."]}

    # ---------- keys ----------

    def key(self, ch):
        if self.busy:
            if ch == "\x1b" and self.busy.get("cancel"):
                self.busy = None
            return
        self.error = ""
        if ch == "\x1b":
            if self.stage == "name":
                return "quit"
            if self.stage == "branch":
                self.tail = self.branch.text.split("/", 1)[-1]
            self.stage = "type" if self.stage == "branch" and len(self.types) > 1 else "name"
        elif self.stage == "name":
            if ch in ("\n", "\r", curses.KEY_ENTER):
                self.submit_name()
            elif self.name.key(ch):
                self.preview()
        elif self.stage == "exists":
            if ch in ("\n", "\r", curses.KEY_ENTER):
                self.open_there(str(self.folder()), self.on)
        elif self.stage == "pick":
            choices = self.found + [NEW]
            if ch in (curses.KEY_UP, "k"):
                self.pick = max(0, self.pick - 1)
            elif ch in (curses.KEY_DOWN, "j"):
                self.pick = min(len(choices) - 1, self.pick + 1)
            elif ch in ("\n", "\r", curses.KEY_ENTER):
                b = choices[self.pick]
                if b is NEW:
                    self.to_type()
                elif b["worktree"]:
                    self.open_there(b["worktree"], b["name"])
                else:
                    self.create(b)
        elif self.stage == "type":
            if ch in (curses.KEY_LEFT, curses.KEY_UP, curses.KEY_BTAB):
                self.type_i = (self.type_i - 1) % len(self.types)
            elif ch in (curses.KEY_RIGHT, curses.KEY_DOWN, "\t"):
                self.type_i = (self.type_i + 1) % len(self.types)
            elif ch in ("\n", "\r", curses.KEY_ENTER):
                self.to_branch()
            elif isinstance(ch, str):
                hit = next((i for i, t in enumerate(self.types) if t[:1] == ch.lower()), None)
                if hit is not None:
                    self.type_i = hit
                    self.to_branch()
        elif self.stage == "branch":
            if ch in ("\n", "\r", curses.KEY_ENTER):
                self.submit_branch()
            else:
                self.branch.key(ch)

    # ---------- drawing ----------

    def branch_line(self):
        """What the branch will be, as far as it's known: [(text, colour)]."""
        C, spec = self.C, self.spec
        if not spec:
            return []
        if self.stage == "pick":
            b = (self.found + [NEW])[self.pick]
            return [("new branch, its type and name next", C["muted"])] if b is NEW else [(b["name"], C["selection"])]
        if self.stage in ("type", "branch"):
            name = self.branch.text if self.stage == "branch" else f"{self.types[self.type_i]}/{self.tail}"
            return [(name, C["selection"]), ("  new", C["success"])]
        if self.stage == "exists":
            return [(self.on, C["selection"])]
        checking = [("  checking origin…", C["muted"])] if self.fetch == "running" else []
        if not self.found:
            return [(f"{self.types[self.type_i]}/{spec['branch']}", C["selection"]), ("  new", C["success"])] + checking
        if len(self.found) > 1:
            return [(f"{len(self.found)} branches have it, ⏎ to pick", C["text"])]
        b = self.found[0]
        where = f"  checked out in {Path(b['worktree']).name}" if b["worktree"] else "  on origin" if b["remote"] else "  exists"
        return [(b["name"], C["selection"]), (where, C["muted"])] + checking

    def draw(self):
        scr, C = self.scr, self.C
        H, W = scr.getmaxyx()
        if self.framed:
            h, w = min(HEIGHT, H), min(WIDTH, W)
            top, left = (H - h) // 2, (W - w) // 2
            for y in range(top, top + h):
                scr.addnstr(y, left, " " * w, w)
            scr.addnstr(top, left, "╭" + "─" * (w - 2) + "╮", w, C["brand"])
            for y in range(top + 1, top + h - 1):
                scr.addnstr(y, left, "│", 1, C["brand"])
                scr.addnstr(y, left + w - 1, "│", 1, C["brand"])
            scr.addnstr(top + h - 1, left, "╰" + "─" * (w - 2) + "╯", w, C["brand"])
            title = f" New worktree in {Path(self.root).name} "
            scr.addnstr(top, left + 2, title, w - 4, C["title"])
            y0, x0, h, w = top + 1, left + 2, h - 2, w - 4
        else:
            scr.erase()
            y0, x0, h, w = 0, 1, H, W - 2

        def put(y, x, text, attr=0):
            if 0 <= y < h and x < w:
                scr.addnstr(y0 + y, x0 + x, text, w - x, attr)
            return x + len(text)

        def parts(y, x, pieces):
            for text, attr in pieces:
                x = put(y, x, text, attr)

        cursor = None

        def field(y, label, f, active, lead=""):
            nonlocal cursor
            put(y - 1, 0, label, C["project"] if active else C["muted"])
            x = put(y, 0, "❯ ", C["accent"] if active else C["muted"])
            x = put(y, x, lead, C["muted"])
            room = max(1, w - x - 1)
            shift = max(0, f.pos - room + 1) if active else max(0, len(f.text) - room)
            put(y, x, f.text[shift:shift + room], C["chosen"] if active else C["text"])
            if active:
                cursor = (y, x + f.pos - shift)

        field(1, "Ticket or name", self.name, self.stage == "name")
        if self.spec:
            exists = self.folder().is_dir()
            parts(3, 0, [("folder  ", C["muted"]), (f".worktrees/{self.spec['name']}", C["text"])]
                  + ([("  exists", C["selection"])] if exists else []))
            parts(4, 0, [("branch  ", C["muted"])] + self.branch_line())
            fetch = {"running": "  fetching origin…", False: "  couldn't fetch origin"}.get(self.fetch, "")
            parts(5, 0, [("base    ", C["muted"]), (self.base, C["text"]), (fetch, C["muted"] if self.fetch else C["error"])])
        else:
            put(3, 0, "A ticket like ABC-123 (a title after it is optional),", C["muted"])
            put(4, 0, "or a name like try-new-parser.", C["muted"])
        body = 7
        if self.stage == "exists":
            put(body, 0, f"{self.spec['name']} already exists.", C["project"])
        elif self.stage == "pick":
            put(body, 0, f"Branches for {self.spec['ticket'] or self.spec['name']}", C["project"])
            choices = self.found + [NEW]
            room = max(1, h - body - 4)
            start = max(0, min(self.pick - room + 1, len(choices) - room))
            for n, b in enumerate(choices[start:start + room]):
                at, picked = start + n, start + n == self.pick
                x = put(body + 1 + n, 0, "❯ " if picked else "  ", C["selection"])
                if b is NEW:
                    put(body + 1 + n, x, "New branch…", C["selected"] if picked else C["text"])
                    continue
                x = put(body + 1 + n, x, b["name"], C["selected"] if picked else C["text"])
                note = (f"  open in {Path(b['worktree']).name}" if b["worktree"] else "  on origin" if b["remote"] else "")
                put(body + 1 + n, x, note, C["muted"])
        elif self.stage == "type":
            put(body, 0, "Branch type", C["project"])
            x = 0
            for i, t in enumerate(self.types):
                picked = i == self.type_i
                x = put(body + 1, x, "❯ " if picked else "  ", C["selection"])
                x = put(body + 1, x, t, C["selected"] if picked else C["text"]) + 2
        elif self.stage == "branch":
            field(body + 1, "Branch name", self.branch, True)
        if self.busy:
            spin = SPINNER[int(time.time() * 8) % len(SPINNER)]
            parts(h - 2, 0, [(spin + " ", C["brand"]), (self.busy["text"], C["brand"])])
            hint = [("esc", "stop waiting")] if self.busy.get("cancel") else []
            cursor = None
        else:
            if self.error:
                put(h - 2, 0, self.error, C["error"])
            hint = HINTS[self.stage] if self.stage != "branch" or len(self.types) > 1 else [("⏎", "create"), ("esc", "back")]
        parts(h - 1, 0, [piece for key, what in hint for piece in ((key, C["soft"]), (f" {what}   ", C["muted"]))])
        if cursor:
            curses.curs_set(1)
            scr.move(y0 + cursor[0], x0 + min(cursor[1], w - 1))
        else:
            curses.curs_set(0)
        scr.refresh()

    def run(self):
        try:
            while True:
                if self.fetch != self.seen_fetch:
                    self.seen_fetch = self.fetch
                    if self.stage == "name":
                        self.preview()
                if self.busy and self.busy["done"]():
                    then, self.busy = self.busy["then"], None
                    then()
                if self.result:
                    return self.result
                self.draw()
                try:
                    ch = next_key(self.scr, 100, [])
                except curses.error:
                    continue
                if self.key(ch) == "quit":
                    return None
        finally:
            curses.curs_set(0)


def worktree_form(stdscr, root, palette, preset=None):
    """The form over the list's own screen; returns {"cwd", "label", "prompt", "notes"} or None."""
    return Form(stdscr, root, palette, framed=True, preset=preset).run()


def popup_main(root, pane, result, preset=None):
    """`walle _worktree`, run by the popup: the form, then Claude beside the list; what happened goes to result."""
    os.environ["TMUX_PANE"] = pane
    os.environ.setdefault("ESCDELAY", "25")
    locale.setlocale(locale.LC_ALL, "")

    def run(scr):
        scr.keypad(True)
        if curses.has_colors():
            curses.use_default_colors()
        theme = tmux("show", "-gv", "@walle_theme").stdout.strip() or "dark"
        return Form(scr, root, make_palette(curses, theme), framed=False, preset=preset).run()

    res = curses.wrapper(run)
    if not res:
        return
    msg = tmux_open(None, new=True, cwd=res["cwd"], label=res["label"], prompt=res["prompt"])
    Path(result).write_text(json.dumps({"msg": msg or " ".join([f"Started “{res['label']}”."] + res["notes"]),
                                        "selref": f"worktree:{res['cwd']}"}))
