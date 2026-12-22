---
name: release-notes
description: Build the STRR production release notes for a new version, following docs/release-notes-template.md.
argument-hint: <new version> <previous tag> [output path]
disable-model-invocation: true
---

Build the release notes for the release described by these arguments: `$ARGUMENTS`

- The first argument is the new version, such as `2.5.10` or `v2.5.10`.
- The second is the previous release tag, such as `v2.5.9`. It is `PREV` in the template.
- The optional third is the path of the file to write. If it's missing, ask where to write the notes before writing them.

If the new version or the previous tag is missing, ask for it before starting.

Read `docs/release-notes-template.md` in full and follow it. It holds the rules, the format and the build steps; don't work from memory of an earlier version of it. In particular:

- Read Jira only, with ACLI. Change nothing in Jira, including the release ticket, unless the user asks for step 10.
- Ask before opening a version bump PR.
- When you're done, list the tickets and PRs you left out, and anything the developer running the release needs to decide.
