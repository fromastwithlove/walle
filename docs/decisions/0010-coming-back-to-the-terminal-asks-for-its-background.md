# Coming back to the terminal asks for its background

**Context**: walle chose dark or light when the list started, so switching the terminal's colours left the old ones (#11). Terminals can announce a switch (mode 2031: Ghostty, Contour and others), and tmux passes that on from 3.6, but Apple's Terminal has no such notice. tmux answers a pane's question (OSC 11) from the colour it last heard, which it asks for again only when a client attaches, resizes, or gets a notice.

**Decision**: tmux's hooks count each time the terminal gets the focus or a client attaches, and each announced switch. The list sees the count in the pane scan it does anyway, and asks once: the terminal, past tmux (`allow-passthrough`, on the list's pane only), then tmux for what it heard. Every key is read through `next_key()`, which takes the answers out. The list, the tmux bar and the borders switch together. `WALLE_THEME=dark` or `light` turns the asking off.

**Why**: Switching colours by hand mostly means leaving the terminal, so this asks when the answer may have changed and does nothing in between. The count is in tmux's environment because setting an option redraws the whole screen. Turned down:

- A timer in the list, every few seconds or minutes: it catches every switch, but keeps asking all day for something that changes twice.
- Only mode 2031 or tmux's theme hooks: they never fire in Apple's Terminal.
- Asking only tmux: the answer stays the old one.
- Reading the answer from `/dev/tty` as at the start: keys typed meanwhile would be lost.
- Watching macOS's own dark mode: a terminal's profile needn't follow it, and it's one system only.

**Consequences**: Where the terminal announces nothing, a switch while you stay in it, like macOS's at sunset, shows once you leave and come back. Other panes that ask tmux get the fresh colour too. Before tmux 3.4 the terminal isn't asked, because tmux would type its answer into a pane. The new-worktree popup, and a list outside walle's tmux, keep the colours they started with.
