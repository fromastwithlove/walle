# Programs in sight may set the clipboard

**Context**: A copy in a walle reached over SSH went to the clipboard of the machine walle runs on, and "Copied" was shown whether or not it reached yours (#53). tmux also sends the text to the terminal as an escape code (OSC 52), but Apple's Terminal is reported to ignore it, and a local walle around the `ssh` dropped it: tmux takes that code from a program in a pane only with `set-clipboard on`.

**Decision**: From tmux 3.7, walle sets `set-clipboard on` and `get-clipboard off`: a program in a pane in sight can set your clipboard, and none can read it. Every copy, by any key or program, runs the hook `pane-set-clipboard`, and only that hook runs the clipboard command. It skips it when the terminal used last came over SSH, so the other machine's clipboard stays as it was, and when nobody is attached; `client-attached` notes which terminals came over SSH, from their `SSH_CONNECTION`. Over SSH the message says the text went to the terminal, which has to allow it.

**Why**: `ssh` in a local walle then works in every terminal, with nothing to install on either side. Ghostty, kitty and Alacritty have the same default: programs may write the clipboard, and reading it is off or asks. Turned down:

- Leaving `external` and only documenting it: with Apple's Terminal no copy over SSH would arrive.
- `set-clipboard on` before tmux 3.7 as well: tmux then answers any program that asks with the last text you copied.
- A walle command that wraps `ssh` and picks out the escape codes: a terminal filter to maintain, for what a local walle does now.
- `SSH_CONNECTION` from the tmux server or the session: a server outlives the connection it was started from, and can have local and SSH clients at once.
- Leaving the command to tmux's `copy-command` as well: the hook runs for tmux's own copies too, so it would run twice, and tmux's default keys (a double-click, `M-w`) would still run it over SSH. So walle takes the command out of `copy-command`, after your settings.

**Consequences**: A program on a machine you reached with `ssh` can replace what's in your clipboard, so look before you paste a command; `set -s set-clipboard external` in `~/.config/walle/tmux.conf` goes back. `ssh` straight from a terminal that ignores OSC 52 still can't reach your clipboard. A `copy-command` of your own, in that file, runs over SSH too, as it may be what brings the text back to you; `tmux show copy-command` is empty while walle runs. walle's own is kept in `@walle_clipboard` to tell the two apart, so a clipboard command for Linux (#44) has to set both. walle's hooks have an index of their own (53), so yours don't replace them. A terminal that was attached over SSH before `walle update` counts as local until it attaches again, and so does one inside another tmux that was started without SSH.
