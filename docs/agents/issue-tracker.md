# Issue tracker: GitHub

Issues and PRDs for this repo live as GitHub issues on
[`VoiceStudio-Labs/VoiceStudio`](https://github.com/VoiceStudio-Labs/VoiceStudio). Use the `gh`
CLI for all operations.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --comments`, filtering comments by `jq` and also fetching labels.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: `gh issue close <number> --comment "..."`

Infer the repo from `git remote -v` — `gh` does this automatically when run inside a clone.

## Crash recurrence reports

Run `uv run python scripts/crash_class_report.py --since YYYY-MM-DD --version X.Y.Z`
to count reports for a particular release. Use the full beta version when
reviewing a beta. The script reads current Electron `App` fields and historical
`Version` fields; a current-format report without a freshness stamp remains
unknown unless an explicit target version establishes its bucket.

## Install problems

Track each unique install problem in [`docs/install/issue-tracker.md`](../install/issue-tracker.md). Add each new report to its row and give it the `install` label and its `install:<category>` label.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number> --comments` and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh pr list --state open --json number,title,body,labels,author,authorAssociation,comments` then keep only `authorAssociation` of `CONTRIBUTOR`, `FIRST_TIME_CONTRIBUTOR`, or `NONE` (drop `OWNER`/`MEMBER`/`COLLABORATOR`).
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either — resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## Repo rules that override the generic flow

These come from `CLAUDE.md` and apply to anything a skill opens or merges here:

- **Harvest bot reviews before merging.** CodeRabbit and Greptile auto-review every
  PR. Read their inline comments — `gh api repos/VoiceStudio-Labs/VoiceStudio/pulls/<n>/comments`
  filtered by bot login — and triage them before merge. Never merge with an unread
  Critical/P1. This applies to PRs a skill opened, not just human ones.
- **Never merge with known findings outstanding.** Fix them on the PR branch; don't
  merge-then-fix and don't leave them as comments for someone else.
- **Gate every merge** on the "Tests (backend + frontend)" check passing and the PR
  being `MERGEABLE`.
- **Always pass an explicit `--body` to `gh pr merge --squash`.** Letting it
  auto-generate copies every commit message, including any agent
  `Co-authored-by:` or "Generated with" lines, which this repo forbids (see
  the attribution rule in `CLAUDE.md`).
- **Check the open-PR queue** before implementing any community-reported fix — a
  contributor may already have submitted one.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (`gh api` on the sub-issues endpoint). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: GitHub's **native issue dependencies** — the canonical, UI-visible representation. Add an edge with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only — the live gate). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's sub-issues / task list), drop any with an open blocker (`issue_dependencies_summary.blocked_by > 0`, or an open issue in the `Blocked by` line) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me` — the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then append a context pointer (gist + link) to the map's Decisions-so-far.
