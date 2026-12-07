<!--
First pull request? Unless exempt under the CLA checker’s policy, sign the
Contributor License Agreement once, before or after
opening it: https://github.com/VoiceStudio-Labs/VoiceStudio/issues/2586
Your signature covers your future contributions. Every other non-exempt human commit
author and co-author must also sign before merge. If this pull request contains
`Supersedes #N`, that also includes the non-exempt human opener, commit authors
and co-authors of pull request #N. Until the opener signs, the CLA check keeps
the pull request a draft and its heavy CI waits. Signing restarts CI and marks
the pull request ready for review, except one you made a draft yourself: that
stays a draft until you mark it ready.
-->

<details>
<summary>Using an AI agent? Give it this</summary>

```text
Before changing anything, read https://github.com/VoiceStudio-Labs/VoiceStudio/blob/main/.github/AGENT_PR_GUIDE.md and follow every step in it. Finish every step before you ask for review.
```

</details>

## Summary

<!-- Brief description of what this PR does. -->

## Changes

<!-- List the key changes made in this PR. -->

-

## Type

<!-- Check the one that applies. -->

- [ ] 🐛 Bug fix
- [ ] ✨ New feature
- [ ] ♻️ Refactor
- [ ] 📝 Documentation
- [ ] 🧪 Tests
- [ ] 🔧 CI / Build
- [ ] 🚀 Release prep

## Testing

<!-- How did you test these changes? -->

-

## Checklist

- [ ] I've tested this locally
- [ ] Every non-exempt human commit author has signed the [CLA](https://github.com/VoiceStudio-Labs/VoiceStudio/blob/main/.github/CLA-1.0.md) (the **CLA** check tells you how)
- [ ] I've updated relevant documentation (if applicable)
- [ ] User-visible change: I added a one-line `changelog.d/<PR#>.<type>.md` fragment (not `CHANGELOG.md`)
- [ ] No local machine paths, logs, or personal env details in this PR
- [ ] Maintained version files are in sync (if an owner-requested bump): root `package.json`, `pyproject.toml`, `backend/core/version.py`, and lockfiles
- [ ] If this PR changes runtime behavior, the regression fixture at `tests/fixtures/omnivoice_data/` still loads green on the `smoke-matrix` CI job (macOS + Windows + Linux)

## Release cadence

VoiceStudio ships **continuous-to-main** — no release candidates, no soak windows.
Every merged PR is immediately part of rolling source (`main`) and Docker
`:latest`. Electron artifact rehearsals validate desktop packages without publishing.
Version bumps require owner approval; validated releases are tagged from `main`
and published explicitly under [the release checklist](../docs/RELEASING.md).
Users who want stability install an Electron release or pin Docker `:stable`.
