# ! goes down the list to the next session that needs you

**Context**: With several Claudes running, more than one can show `!` at once, and finding each in the list or the status bar takes a look and a few keys. A key that opens the next one has to say what "next" is, and pressing it again has to reach the others too, also the ones you open but don't answer yet.

**Decision**: `!` opens the first session marked `!` below the selected row, going round to the top, and selects it, so pressing it again goes on to the one after. On the Issues tab it starts from the row selected on the sessions tab. A search that hides the session is cleared.

**Why**: The order is the one on screen, so you can see where the key goes, and starting from the selection needs no state of its own: opening a session selects it. Going by how long each has waited was turned down: that order changes as sessions get and lose their marks, so pressing the key again could land on one already seen, and it needs a list of the ones visited to go on.

**Consequences**: It works the same with or without walle's hooks, as it reads the marks the list already shows. Opening moves the focus to Claude like `⏎`, so going on takes `⇧←` first; a tmux key that works from any pane is left open.
