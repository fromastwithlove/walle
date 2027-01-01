"""The new-worktree form: in a tmux popup over the middle of the workspace, or over the list outside tmux."""

import curses
import json
import locale
import os
import queue
import re
import threading
import time
from pathlib import Path

from .cells import cut, skip, width
from .common import WalleError
from .issues import ISSUE_KEY, branch_type, github_titled, load_cache, titled, worktree_name
from .sessions import SPINNER
from .theme import next_key
from .tui import SafeScreen, make_palette
from .workspace import tmux, tmux_open
from .worktrees import (
    TICKET_AT_START, add_worktree, branch_entry, branch_types, clean_branch, clean_name, fetch_origin, has_origin,
    matching, parse_spec, read_refs, session_label, ticket_prompt, valid_branch
)


WIDTH, HEIGHT = 76, 18
COLUMN = 18  # where the fields start, after their labels
PAUSE = 0.4  # seconds without a key before GitHub is asked, so GH-1 isn't on the way to GH-12
NEW = {"name": None}  # the "new branch" entry of the pick list
ENTER = ("\n", "\r", curses.KEY_ENTER)
BACKSPACE = ("\x7f", "\b", curses.KEY_BACKSPACE)

CREATE, NEXT, CANCEL = ("⏎", "create"), ("tab", "next field"), ("esc", "cancel")
HINTS = {
    "empty": [CREATE, CANCEL],
    "name": [CREATE, NEXT, CANCEL],
    "type": [("← →", "or first letter"), CREATE, NEXT, CANCEL],
    "branch": [CREATE, NEXT, CANCEL],
    "base": [("↑ ↓", "branches"), ("^U", "clear"), CREATE, NEXT, CANCEL],
    "exists": [("⏎", "open Claude there"), CANCEL],
    "pick": [("↑ ↓", "pick"), ("⏎", "use it"), ("esc", "back")],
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
        elif ch in BACKSPACE:
            if p:
                self.put(t[:p - 1], t[p:])
        elif ch == curses.KEY_DC:
            self.put(t[:p], t[p + 1:])
        elif isinstance(ch, str) and ch.isprintable():
            self.put(t[:p] + ch, t[p:])
        else:
            return False
        return True

    def follow(self, text):
        """Shows text as it is, for a field that isn't edited; the cursor stays when it's the same."""
        if text != self.text:
            self.text, self.pos = text, len(text)

    def put(self, head, tail):
        text = self.filt(head + tail)
        if text == self.filt(self.text) != self.text:
            return  # nothing typed or deleted: a branch that exists keeps the letters the filter would change
        self.text = text
        self.pos = min(len(self.filt(head)), len(self.text))


class Form:
    """Threads read git, the issues and GitHub; what they find goes through `arrived`, so only the key loop changes the form."""

    def __init__(self, scr, root, palette, framed, preset=None, repo=None):
        """repo is the name in the frame's title; preset fills the form for an issue: {"name", "type", "prompt"}."""
        self.scr, self.root, self.C, self.framed = SafeScreen(scr), root, palette, framed
        self.arrived, self.repo = queue.SimpleQueue(), repo
        self.types, self.refs, self.fetch, self.issues = [], None, "running", {}
        self.name = Field(ticket_upper)
        self.branch = Field(lambda t: clean_branch(t, self.spec and self.spec["ticket"]))
        self.base = Field(lambda t: re.sub(r"\s", "", t).lstrip("-"))
        self.at, self.picking, self.pick = "name", False, 0
        # The branch and the base follow the name and origin until they're edited.
        self.kind, self.own_branch, self.own_base = None, False, False
        self.new = False  # a new branch is wanted, even when the name has one
        self.bases, self.query = [], ""  # the branches ↑ ↓ go through in the base, and the text they have
        self.ask_at, self.asked = None, set()
        self.error, self.busy, self.result = "", None, None
        if preset:
            self.name.set(preset["name"])
            self.kind = preset.get("type")
        self.preview()
        self.preset = {"ticket": self.spec["ticket"], "prompt": preset["prompt"]} if preset and self.spec else None
        self.start(self.load)

    # ---------- background ----------

    def start(self, work):
        threading.Thread(target=work, daemon=True).start()

    def load(self):
        try:
            types = branch_types(self.root)
            self.arrived.put(lambda: self.learn(types=types))
            refs, issues, origin = read_refs(self.root), titled(load_cache(), self.root), has_origin(self.root)
            self.arrived.put(lambda: self.learn(refs=refs, issues=issues, fetch="running" if origin else None))
            if origin:
                fetched = fetch_origin(self.root)
                fresh = read_refs(self.root)
                self.arrived.put(lambda: self.learn(refs=fresh, fetch=fetched))
        except Exception as e:
            error = f"Couldn't read the branches: {e}"
            self.arrived.put(lambda: self.learn(fetch=False, error=error))

    def learn(self, **news):
        for name, value in news.items():
            setattr(self, name, value)
        self.preview()
        if "refs" in news:
            self.find_bases()
        if self.busy and self.busy.get("cancel") and self.fetch != "running":
            self.busy = None
            if not self.error:
                self.submit()

    def tick(self):
        while True:
            try:
                news = self.arrived.get_nowait()
            except queue.Empty:
                break
            news()
        if self.ask_at is not None and time.monotonic() >= self.ask_at:
            self.ask_title()

    def ask_title(self):
        key, self.ask_at = self.spec["ticket"], None
        self.asked.add(key)

        def work():
            issue = github_titled(self.root, int(key[3:]))
            if issue:
                self.arrived.put(lambda: self.learn(issues={**self.issues, key: issue}))

        self.start(work)

    # ---------- what the fields say ----------

    def folder(self):
        return Path(self.root) / ".worktrees" / self.spec["name"]

    def preview(self):
        """After the name or what's known changed: the branches and folder it has, and the fields that follow it."""
        spec = self.spec = parse_spec(self.name.text)
        self.found = matching(self.refs, spec) if self.refs and spec else []
        self.there = None  # the branch in the name's folder, when that exists
        if self.refs and spec and self.folder().is_dir():
            real = os.path.realpath(self.folder())
            self.there = next((b for b, f in self.refs["where"].items() if os.path.realpath(f) == real), spec["branch"])
        if not spec or self.there is not None:
            self.at = "name"
        if not self.own_branch:
            hit = self.hit()
            self.branch.follow(hit["name"] if hit else self.default_branch())
        if not self.own_base and self.refs:
            self.base.follow(self.refs["base"])
        self.ask_at = time.monotonic() + PAUSE if self.wants_title() else None

    def issue(self):
        return self.issues.get(self.spec["ticket"]) if self.spec else None

    def default_branch(self):
        """A new branch's name after its type; a ticket on its own takes the issue's title along."""
        if not self.spec:
            return ""
        issue = self.issue()
        spec = parse_spec(worktree_name(issue)) if issue and self.spec["branch"] == self.spec["ticket"] else self.spec
        return spec["branch"]

    def wants_title(self):
        spec = self.spec
        key = ISSUE_KEY.fullmatch(spec["ticket"] or "") if spec and spec["branch"] == spec["ticket"] else None
        return bool(key and key.group(1) == "GH" and self.refs and not self.issue() and spec["ticket"] not in self.asked
                    and not self.found and self.there is None)

    def type(self):
        """The new branch's type: the one picked ("" for none), else the issue's, else the first."""
        if self.kind == "" or self.kind in self.types:
            return self.kind
        issue = self.issue()
        return branch_type(issue, self.types) if issue and self.types else (self.types or [""])[0]

    def hit(self):
        """The one branch that belongs to the name, unless another is wanted."""
        return self.found[0] if len(self.found) == 1 and not (self.own_branch or self.new) else None

    def lead(self):
        """The type as shown before the branch; a branch that exists or was typed with a / has its own."""
        return "" if self.hit() or "/" in self.branch.text or not self.type() else self.type() + "/"

    def branch_name(self):
        return self.lead() + (self.branch.text if self.hit() else self.branch.text.strip("-_/"))

    def entry(self):
        """The branch ⏎ would use when it exists, else None."""
        return self.hit() or (branch_entry(self.refs, self.branch_name()) if self.refs else None)

    def find_bases(self, query=None):
        self.query = self.query if query is None else query
        refs, text = self.refs or {"local": [], "remote": []}, self.query.lower()
        self.bases = [b for b in [f"origin/{r}" for r in refs["remote"]] + refs["local"] if text in b.lower()]

    # ---------- ⏎ ----------

    def submit(self):
        if not self.spec:
            self.error, self.at = "Type a ticket (ABC-123) or a name.", "name"
        elif self.there is not None:
            self.open_there(str(self.folder()), self.there)
        elif self.fetch == "running":
            self.busy = {"text": "Looking on origin…", "cancel": True}
        elif not self.branch.text.strip("-_/"):
            self.error, self.at = "Type the rest of the branch name.", "branch"
        elif not (self.own_branch or self.new) and (len(self.found) > 1 or self.found and self.found[0]["worktree"]):
            self.picking, self.pick = True, 0
        else:
            self.use(self.entry() or self.branch_name())

    def use(self, branch):
        """branch: a branch_entry, or a new one's name."""
        if not isinstance(branch, str) and branch["worktree"]:
            self.open_there(branch["worktree"], branch["name"])
            return
        spec, issue, base, notes = self.spec, self.issue(), self.base.text if self.own_base else None, []

        def work():
            try:
                if isinstance(branch, str) and not valid_branch(self.root, branch):
                    raise WalleError(f"{branch} isn't a valid branch name.")
                folder, label = add_worktree(self.root, spec, branch, notes, base)
                made = {"cwd": folder, "label": label, "prompt": self.prompt(spec["ticket"], issue), "notes": notes}
                self.arrived.put(lambda: self.finish(made))
            except WalleError as e:
                error = str(e)
                self.arrived.put(lambda: self.finish(None, error))
            except Exception as e:
                error = f"Couldn't create it: {e}"
                self.arrived.put(lambda: self.finish(None, error))

        self.busy = {"text": f"Creating .worktrees/{spec['name']}…"}
        self.start(work)

    def finish(self, made, error=""):
        self.busy, self.result, self.error = None, made, error

    def prompt(self, ticket, issue):
        if self.preset and self.preset["ticket"] == ticket:
            return self.preset["prompt"]
        if issue and issue.get("number"):
            return ticket_prompt(issue["url"], self.root, issue["number"])
        return ticket_prompt(ticket, self.root)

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
        if self.picking:
            self.pick_key(ch)
        elif ch == "\x1b":
            return "quit"
        elif ch in ENTER:
            self.submit()
        elif ch in ("\t", curses.KEY_BTAB):
            self.move(1 if ch == "\t" else -1)
        elif self.at == "name":
            before = self.name.text
            if self.name.key(ch) and self.name.text != before:
                self.new = False
                self.preview()
        elif self.at == "type":
            self.type_key(ch)
        elif self.at == "branch":
            self.branch_key(ch)
        else:
            self.base_key(ch)

    def stops(self):
        if not self.spec or self.there is not None:
            return ["name"]
        out = ["name"] + (["type"] if len(self.types) > 1 else []) + ["branch"] + ([] if self.entry() else ["base"])
        return out if self.at in out else out + [self.at]

    def move(self, step):
        if not self.branch.text:
            self.own_branch, self.kind = False, self.kind or None
        if not self.base.text:
            self.own_base = False
            self.find_bases("")
        self.preview()
        stops = self.stops()
        self.at = stops[(stops.index(self.at) + step) % len(stops)]

    def type_key(self, ch):
        types, now = self.types, self.types.index(self.type()) if self.type() in self.types else -1
        if ch in (curses.KEY_LEFT, curses.KEY_UP):
            pick = types[max(now, 0) - 1]
        elif ch in (curses.KEY_RIGHT, curses.KEY_DOWN):
            pick = types[(now + 1) % len(types)]
        else:
            pick = next((t for t in types[now + 1:] + types[:now + 1] if isinstance(ch, str) and t[:1].lower() == ch.lower()), None)
        if pick is None:
            return
        self.kind, self.new = pick, True
        if self.own_branch and "/" in self.branch.text:
            self.branch.set(self.branch.text.split("/", 1)[1])
        self.preview()

    def branch_key(self, ch):
        before = self.branch.text
        if ch in BACKSPACE and not self.branch.pos and self.lead():
            self.kind, self.new = "", True
        elif self.branch.key(ch) and self.branch.text != before:
            self.own_branch = True

    def base_key(self, ch):
        before = self.base.text
        if ch in (curses.KEY_UP, curses.KEY_DOWN):
            if self.bases:
                now = self.bases.index(before) if before in self.bases else -1
                self.base.set(self.bases[min(max(now + (1 if ch == curses.KEY_DOWN else -1), 0), len(self.bases) - 1)])
                self.own_base = True
        elif self.base.key(ch) and self.base.text != before:
            self.own_base = True
            self.find_bases(self.base.text)

    def pick_key(self, ch):
        choices = self.found + [NEW]
        if ch == "\x1b":
            self.picking = False
        elif ch in (curses.KEY_UP, "k"):
            self.pick = max(0, self.pick - 1)
        elif ch in (curses.KEY_DOWN, "j"):
            self.pick = min(len(choices) - 1, self.pick + 1)
        elif ch in ENTER:
            self.picking = False
            if choices[self.pick] is NEW:
                self.new, self.at = True, "branch"
                self.preview()
            else:
                self.use(choices[self.pick])

    # ---------- drawing ----------

    def branch_note(self):
        C, entry = self.C, self.entry()
        checking = [("  checking origin…", C["muted"])] if self.fetch == "running" else []
        if not self.refs or not self.branch.text:
            return []
        if len(self.found) > 1 and not (self.own_branch or self.new):
            return [(f"{len(self.found)} branches have it, ⏎ to pick", C["selection"])] + checking
        if not entry:
            return [("new", C["success"])] + checking
        where = f"checked out in {Path(entry['worktree']).name}" if entry["worktree"] else "on origin" if entry["remote"] else "exists"
        return [(where, C["selection"])] + checking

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
            title = f" New worktree in {self.repo} "
            scr.addnstr(top, left + 2, title, w - 4, C["title"])
            y0, x0, h, w = top + 1, left + 2, h - 2, w - 4
        else:
            scr.erase()
            y0, x0, h, w = 0, 1, H, W - 2

        def put(y, x, text, attr=0):
            if 0 <= y < h and x < w:
                scr.addnstr(y0 + y, x0 + x, text, w - x, attr)
            return x + width(text)

        def parts(y, x, pieces):
            for text, attr in pieces:
                x = put(y, x, text, attr)

        cursor = None

        def label(y, text, active):
            put(y, 0, "❯ " if active else "  ", C["accent"])
            put(y, 2, text, C["project"] if active else C["muted"])

        def field(y, name, f, stop, lead=""):
            nonlocal cursor
            active = self.at == stop and not self.picking
            label(y, name, active or bool(lead) and self.at == "type" and not self.picking)
            x = put(y, COLUMN, lead, C["selected"] if self.at == "type" else C["muted"])
            room = max(1, w - x - 1)
            at = width(f.text[:f.pos])
            shift = max(0, at + width(f.text[f.pos:f.pos + 1] or " ") - room) if active else 0
            put(y, x, cut(skip(f.text, shift), room), C["chosen"] if active else C["text"])
            if active:
                cursor = (y, x + at - shift)

        def choices(y, rows, at):
            """rows: [(text, note)], scrolled to keep the one at `at` in sight, down to the message's line."""
            room = max(1, h - 2 - y)
            for n in range(room):
                put(y + n, 0, " " * w)
            start = max(0, min(at - room + 1, len(rows) - room))
            for n, (text, note) in enumerate(rows[start:start + room]):
                picked = start + n == at
                x = put(y + n, 0, "❯ " if picked else "  ", C["selection"])
                put(y + n, put(y + n, x, text, C["selected"] if picked else C["text"]), note, C["muted"])

        exists = self.there is not None
        # In a short window the lists go over the lines below the fields they're about.
        body = min(8, max(5 if self.at == "base" else 3, h - 5))
        field(0, "Ticket or name", self.name, "name")
        if exists:
            label(2, "Branch", False)
            put(2, COLUMN, self.there, C["text"])
            put(body, 0, f"{self.spec['name']} already exists.", C["project"])
        elif self.spec:
            field(2, "Branch", self.branch, "branch", self.lead())
            if self.at == "type" and not self.picking:
                self.draw_types(put, w)
            else:
                parts(3, COLUMN, self.branch_note())
            field(4, "Base", self.base, "base")
            fetch = {"running": ("fetching origin…", C["muted"]), False: ("couldn't fetch origin", C["error"])}.get(self.fetch)
            if self.entry():
                put(5, COLUMN, "not used, the branch exists", C["muted"])
            elif self.refs and fetch:
                put(5, COLUMN, *fetch)
        else:
            put(2, 2, "A ticket like ABC-123 (a title after it is optional),", C["muted"])
            put(3, 2, "or a name like try-new-parser.", C["muted"])
        if self.spec:
            label(6, "Folder", False)
            put(6, COLUMN, f".worktrees/{self.spec['name']}", C["text"])
        if self.picking:
            put(body, 0, f"Branches for {self.spec['ticket'] or self.spec['name']}".ljust(w), C["project"])
            choices(body + 1, [(b["name"], f"  open in {Path(b['worktree']).name}" if b["worktree"] else "  on origin" if b["remote"] else "")
                               for b in self.found] + [("New branch…", "")], self.pick)
        elif self.at == "base" and not exists:
            choices(body, [(b, "") for b in self.bases], self.bases.index(self.base.text) if self.base.text in self.bases else -1)
        hint = HINTS["pick" if self.picking else "exists" if exists else self.at if self.spec else "empty"]
        if self.busy:
            spin = SPINNER[int(time.time() * 8) % len(SPINNER)]
            parts(h - 2, 0, [(spin + " ", C["brand"]), (self.busy["text"], C["brand"])])
            hint = [("esc", "stop waiting")] if self.busy.get("cancel") else []
            cursor = None
        elif self.error:
            put(h - 2, 0, self.error, C["error"])
        parts(h - 1, 0, [piece for key, what in hint for piece in ((key, C["soft"]), (f" {what}   ", C["muted"]))])
        if cursor and cursor[0] < h:
            curses.curs_set(1)
            scr.move(y0 + cursor[0], x0 + min(cursor[1], w - 1))
        else:
            curses.curs_set(0)
        scr.refresh()

    def draw_types(self, put, w):
        """The types on the line below the branch, from the first that leaves room for the one picked."""
        now = self.types.index(self.type()) if self.lead() else -1
        start = 0
        while start < now and COLUMN + sum(width(t) + 4 for t in self.types[start:now + 1]) > w:
            start += 1
        x = COLUMN - 2
        for i, t in enumerate(self.types[start:], start):
            x = put(3, x, "❯ " if i == now else "  ", self.C["selection"])
            x = put(3, x, t, self.C["selected"] if i == now else self.C["text"]) + 2

    def run(self):
        try:
            while True:
                self.tick()
                if self.result:
                    return self.result
                self.draw()
                try:
                    ch = next_key(self.scr, 20 if self.fetch == "running" and not self.refs else 100, [])
                except curses.error:
                    continue
                if self.key(ch) == "quit":
                    return None
        finally:
            curses.curs_set(0)


def worktree_form(stdscr, root, name, palette, preset=None):
    """The form for the repo root, called name, over the list's own screen; returns {"cwd", "label", "prompt", "notes"} or None."""
    return Form(stdscr, root, palette, framed=True, preset=preset, repo=name).run()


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
