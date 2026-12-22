# A finished issue's worktree shows done, unless it shows merged

**Context**: A worktree whose issue is finished can usually go, but the Issues tab's cache holds only open issues, and an issue missing from it may just have left the cycle or be assigned to someone else. A merged branch already shows `merged` (#40), often at the same time.

**Decision**: Each fetch also asks for the issues that worktrees are named after, inside the requests it makes anyway: a second field in Linear's query, and for GitHub a GraphQL query for your login and those issues in place of `GET /user`. The finished ones are kept in the cache. The row shows `done`, but `merged` alone when both are true; `gone` stays beside `done`. The line below the list names the issue and how it ended in every case, and offers `⌫` only when `clean` wouldn't refuse.

**Why**: `merged` says more: the work is in the default branch, so the branch can go too, while an issue can be closed with its commits nowhere else. Showing both was turned down, as they mostly come together and the list is narrow, and so was `done` replacing `merged`, which would hide the stronger of the two. Taking an issue that left the cache as done would mark unfinished work. Listing GitHub's closed issues as well (`state=all`) would page through a repo's whole history, and one request per worktree adds up.

**Consequences**: No extra requests, and it works for issues assigned to others. A canceled issue's row says `done` too; only the line below tells it apart. A mark can be as old as the last fetch, and an issue that moved to another Linear team no longer matches its worktree's name.
