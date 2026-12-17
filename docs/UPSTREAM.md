# Upstream

This repository is based on [sharkusmanch/romm-mcp](https://github.com/sharkusmanch/romm-mcp) (MIT),
imported with its full history so that upstream fixes can be merged later.

| | |
|---|---|
| Upstream repository | https://github.com/sharkusmanch/romm-mcp |
| Imported commit | `2b2eebc56800e3794b42d3133342fa676f76d280` (2026-10-10, upstream version 0.3.0) |
| Imported on | 2026-12-17 |

## Merging upstream later

```sh
git remote add upstream https://github.com/sharkusmanch/romm-mcp   # once per clone
git fetch upstream
git switch -c merge-upstream-<short-sha> main
git merge upstream/main          # a merge commit, never a squash or rebase: it keeps the shared history
```

Open the result as a pull request, merge it with a merge commit, and update the table above in the
same pull request. Upstream's LICENSE copyright notice stays in `LICENSE`.
