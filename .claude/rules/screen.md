---
paths:
  - "src/walle/tui.py"
  - "src/walle/popup.py"
  - "src/walle/theme.py"
  - "src/walle/cells.py"
  - "src/walle/data/*.conf"
  - "src/walle/data/load.sh"
---

# Colours and the screen

- Every colour comes from one palette, by role: `make_palette()` in `tui.py` for curses, the `@c_*` options in `data/dark.conf` and `data/light.conf` for tmux. Drawing code and tmux formats use the roles (`C["accent"]`, `#{@c_text}`), never a colour number or `curses.COLOR_*`.
- Each role has a value for dark and for light backgrounds; a new role needs both, and the 8-colour fallback.
- Reuse a role before adding one. The look: an orange accent (`accent`, `brand`), lavender for what's selected (`selection`, `selected`, `❯` before it), green `success`, red `error`, grey `muted` text, no background bands.
- Style options in tmux take no formats: set them in `styles.conf` with `set -gF`.
- Separate parts with spaces in logical groups, as the key hints do: one space inside a group, two between groups (`opus 5.5 high  96k ctx ↻1`). No ` · ` dots or other drawn separators between items; words can join parts too (`New worktree in walle`). The `│` bars in the tmux status bar stay.
- In the tmux status bar, `label value` items stay one space apart (`cpu 12% mem 3.4G`, `5h 42% 7d 18%`); the wider gap is only between window names.
- Text is as wide as `width` in `cells.py` says, and `cut` shortens it: never `len` and slices for what's drawn.
