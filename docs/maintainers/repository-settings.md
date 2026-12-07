# Repository settings

GitHub stores these settings outside the repository, so no file or CI check can
enforce them. Apply them once as a repository admin, then re-check them after
changing workflow or job names. The `gh api` commands below assume an
authenticated `gh` with admin access to `VoiceStudio-Labs/VoiceStudio`.

## Rolling out the CLA check

Do these in order, after the pull request that adds `.github/workflows/cla.yml`
is merged:

1. Create the labels `cla` (signing issues), `cla-override` (maintainer review)
   and `cla-signed`: `gh label create cla`, `gh label create cla-override` and
   `gh label create cla-signed`. The check adds and removes `cla-signed` itself,
   so it is on a pull request only while signatures clear it, not on one cleared
   by `cla-override` or by exemptions alone. Do not apply it by hand or require
   it: the `CLA` status is the merge gate. Pull requests it clears also get a
   comment linking the agreement and each signature.
2. Open the public signing issue, label it `cla`, and pin it.
3. Run the **CLA backfill** workflow (below), so each open pull request gets a
   `CLA` status, and run **commit-identity** for each one you mean to merge
   (see [Running the pull request checks](#running-the-pull-request-checks)).
4. Then apply the `main` ruleset below. A required check that never reported
   blocks the merge with "Expected — waiting for status".
5. Apply the `cla-signatures` ruleset once the first signature creates the
   branch, or before; the ruleset can exist first.

To re-run the check on every open pull request, for example after changing its
label or comment, run the **CLA backfill** workflow from `main`:
`gh workflow run cla-backfill.yml --ref main`. It is safe to run again. Any pull
request it lists as failed stays pending until you comment `recheck` on it.

When you fold other people's pull requests into one, write `Supersedes #N` in
the description: the check then asks their authors to sign too.

## Running the pull request checks

The CLA, commit identity, open pull request limit and closed pull request
cleanup checks run from `main` every 15 minutes, and when an owner starts them.
GitHub blocks `pull_request_target`, the event that used to start them, on
public repositories by default since 2026-12-02 ([changelog](https://github.blog/changelog/2026-11-02-pull_request_target-blocked-by-default-december-2/)):
such runs fail before they start. That event also hands a job holding a write
token to anyone who opens a pull request, so it is not allowed back through an
Actions policy. A timer starts the checks instead: nobody outside can trigger a
scheduled run or change the code it runs. `tests/test_cla_workflow.py` fails if
any workflow uses `pull_request_target` again.

| Workflow | Every 15 minutes |
| --- | --- |
| `cla-backfill.yml` | CLA on each open pull request that changed since its last `CLA` result |
| `commit-identity.yml` | identities on each open pull request that changed since its last result |
| `pr-limit.yml` | every outside contributor keeps their two oldest open pull requests; newer ones close |
| `cancel-closed-pr-runs.yml` | cancels the CI of merged or closed pull requests |

"Changed" means the pull request's `updated_at` is newer than the status, so a
push, a description edit, a label or a comment earns a fresh check. A `pending`
or `error` result is also checked again, so an API outage clears by itself; a
change that lands while a check runs sets its result back to `pending`. GitHub may
start a scheduled run late when Actions is busy.

To skip the wait, or right before merging, run both gates on the current head:

```bash
gh workflow run cla.yml -f pr=<number>
gh workflow run commit-identity.yml -f pr=<number>
```

The UI equivalent is **Actions → CLA** (or **commit-identity**) **→ Run
workflow**, with the pull request number. Each run reads the pull request as it
is now. A change in the last 15 minutes may not be checked yet, so after the
last commit or description edit (the identity policy also checks the
description), wait for the next sweep or run both by hand. Merge only when the `CLA` and
`Commit identity policy` statuses both pass on the current head, both were
written after that last edit, and no CLA, CLA backfill or commit-identity run
is still in progress (a run can still reset its result to `pending`). Each
`Commit identity policy` status links to the run that wrote it; the `CLA`
status links to the agreement, so use its time (`gh api
repos/VoiceStudio-Labs/VoiceStudio/commits/<sha>/statuses`). A successful run is not
enough on its own, since it also succeeds when it records a failing status. A failed run, for
example a status write GitHub refused, can leave an older result on the commit,
so a green status alone is not enough. `pr-limit.yml` takes a pull request
number the same way. **cancel-closed-pr-runs** takes no number: run
`gh workflow run cancel-closed-pr-runs.yml -f dry_run=false` to cancel for real
(by hand it defaults to a dry run that only lists what it would cancel).

A signing comment (the sign phrase, or `recheck` on a pull request) still runs
the CLA check by itself, so contributors are recorded and released without
waiting. CI still holds an unsigned opener's heavy jobs: `ci_scope.py` reads the
signatures itself.

## Ruleset: `main`

Requires a pull request, the backend/frontend test job, the commit identity
policy status, the CLA signature status, and blocks force-push and deletion. Without the pull request rule, a direct push
whose commit already carries passing checks would be accepted. The rule needs
no approving review, because `@debpalash` is the only maintainer and GitHub
does not let authors approve their own pull requests.

Each CLA recheck marks the head pending before looking up contributors and
signatures. Once GitHub accepts that transition, later lookup failures leave it
pending instead of retaining an older approval. Failed lookups of superseded
PRs are not treated as absent contributors. Status-write failures fail the
owner's run even if GitHub cannot replace an older `CLA` status; run it again
after GitHub recovers.

Commit statuses belong to a SHA, not a particular PR. Both eligibility checkers therefore
reject every head shared by multiple open PRs, including CLA maintainer overrides;
one PR cannot overwrite another's obligations with a passing result. It scans
all open PRs, fails closed on listing errors or the 1,000-PR safety cap, and
checks again before normal success. Closing a duplicate re-evaluates CLA for a remaining
PR at that SHA. If a duplicate instead moves to another commit, comment `recheck`
on the surviving old-head PR. After removing duplicates, rerun the survivor's
trusted identity workflow: duplicate heads leave its status blocked until that
fresh evaluation succeeds, so a sibling's description result is not reused.

These checks are asynchronous, not an atomic lock on GitHub metadata at merge
time. Wait for the newest head and metadata checks after edits, including
closing duplicates. A metadata change detected during evaluation leaves the
status pending and fails the run; run the workflow again. Initial
rollout is deliberately manual: land the trusted workflows before making their
contexts required. Repository writers who can publish commit statuses remain
inside the administrative trust boundary.

The `context` values must match the check names shown on a pull request:

- `Tests (backend + frontend)`: the `name:` of the `test` job in `.github/workflows/ci.yml`. It is a gate that waits for the `test-python` and `test-electron` jobs, so keep this name when changing either.
- `Commit identity policy`: the privileged commit status written by
  `.github/scripts/identity_check.py` when an owner runs commit-identity. It
  runs `main`'s policy (never the pull request's files; PR commits are fetched
  as git objects only) and fails on API, fetch, or policy-execution errors. An
  unprivileged fork workflow cannot overwrite this status with its read-only
  token. The policy reads current PR metadata and checks the head, base and
  description again before publishing, so a stale run cannot approve a newer
  head.
- `CLA`: the commit status that `.github/scripts/cla_check.py` sets on the
  pull request's head commit. It checks signature eligibility. The run also
  holds a pull request whose opener has not signed: it converts it to a draft
  and, once they sign, marks it ready and re-runs the CI that skipped. Its
  `GITHUB_TOKEN` does this with `pull-requests: write` and `actions: write`; no
  setting or extra token is needed.

The workflow jobs themselves (`CLA gate`, `Commit identities`) are not
required: a run an owner starts reports on `main`'s commit, never the pull
request's, so requiring them would block every pull request.

`integration_id` 15368 is GitHub Actions, so only workflow runs can satisfy the
test check. The `CLA` and `Commit identity policy` entries omit it, so the
statuses count whichever token the trusted workflows use. `strict_required_status_checks_policy` requires branches to be up
to date with `main` before merging.

```bash
gh api --method POST repos/VoiceStudio-Labs/VoiceStudio/rulesets --input - <<'JSON'
{
  "name": "main",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "bypass_actors": [
    { "actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request" }
  ],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews_on_push": false,
        "require_code_owner_review": false,
        "require_last_push_approval": false,
        "required_review_thread_resolution": false
      }
    },
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [
          { "context": "Tests (backend + frontend)", "integration_id": 15368 },
          { "context": "Commit identity policy" },
          { "context": "CLA" }
        ]
      }
    }
  ]
}
JSON
```

The bypass lets repository admins merge a pull request whose checks are not
green, for example to land an urgent fix, but never to push to `main` directly.
For the CLA, prefer the `cla-override` label: it records that a maintainer
reviewed the pull request by hand. Remove the bypass entry for a stricter
setup. Do not enable "Require review from
Code Owners" while `@debpalash` is the only code owner, because GitHub does not
let authors approve their own pull requests.

UI: **Settings → Rules → Rulesets → New ruleset → New branch ruleset**. Set the
target to the default branch, enable **Restrict deletions**, **Require a pull
request before merging** (required approvals: 0, all other options off),
**Block force pushes** and **Require status checks to pass**, then add
`Tests (backend + frontend)` with source **GitHub Actions**, plus the `CLA` and
`Commit identity policy` commit statuses.

## Ruleset: `cla-signatures`

`.github/scripts/cla_check.py` creates this branch on the first signature and
commits signatures to it with the workflow's `GITHUB_TOKEN`. The ruleset blocks deletion and force-push only. It
does not restrict updates or require checks, so the workflow can keep committing.
You can create the ruleset before the branch exists.

```bash
gh api --method POST repos/VoiceStudio-Labs/VoiceStudio/rulesets --input - <<'JSON'
{
  "name": "cla-signatures",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["refs/heads/cla-signatures"], "exclude": [] } },
  "bypass_actors": [],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" }
  ]
}
JSON
```

Check both rulesets with `gh api repos/VoiceStudio-Labs/VoiceStudio/rulesets`.

## Secret scanning and push protection

UI: **Settings → Code security → Secret Protection**. Enable **Secret scanning**
and **Push protection**.

```bash
gh api --method PATCH repos/VoiceStudio-Labs/VoiceStudio --input - <<'JSON'
{ "security_and_analysis": {
    "secret_scanning": { "status": "enabled" },
    "secret_scanning_push_protection": { "status": "enabled" } } }
JSON
```

The Supermetry site id in `config/analytics.json` is public by design and is not
a credential (see `tests/test_no_committed_analytics_token.py`, which bans any
dashboard or API key). If an alert flags it, close it as "false positive".

## Private vulnerability reporting

`.github/SECURITY.md` names GitHub Security Advisories as the preferred channel,
and that link only works while this setting is on.

UI: **Settings → Code security → Private vulnerability reporting → Enable**.

```bash
gh api --method PUT repos/VoiceStudio-Labs/VoiceStudio/private-vulnerability-reporting
```

## Dependabot alerts

UI: **Settings → Code security → Dependabot alerts → Enable**. This setting
turns on security alerts. Version updates for GitHub Actions are configured
separately in `.github/dependabot.yml`.

```bash
gh api --method PUT repos/VoiceStudio-Labs/VoiceStudio/vulnerability-alerts
```

## Maintainer commit email

Each maintainer should go to **GitHub → Settings → Emails** and enable **Keep my
email addresses private** and **Block command line pushes that expose my
email**. Then set the no-reply address shown on that page as the commit
identity:

```bash
git config --global user.email "ID+USERNAME@users.noreply.github.com"
```

Commits keep their GitHub attribution, and `scripts/cla_audit.py` maps no-reply
addresses to GitHub logins without an API lookup. Commits already pushed
keep their old address.

The contributor audit inventories text blobs in `HEAD`, independent of staged
changes. Submodule gitlinks are excluded: their repositories require separate
licence and contributor audits. A failed blame of an included file stops the
audit rather than understating unsigned contributions.
