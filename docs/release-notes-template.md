# STRR release notes template

Write the release notes once and reuse them in three places: the release's Jira ticket, the GitHub Release, and the PO's updates to the STR Registry Product Team and stakeholders.

[REGBACKLOG-421](https://hous-hpb.atlassian.net/browse/REGBACKLOG-421) (`v2.5.8`) is a worked example.

## Who does what

- **Whoever writes the notes:** builds them with the steps under "How to build each section" and hands them to the developer running the release. Jira is only read, with ACLI. Nothing in Jira is changed, including the release ticket. The one exception is step 10, which links the tickets to the release ticket only when the developer running the release asks for it.
- **The developer running the release:** creates the release ticket, titled "PROD RELEASE - vX.Y.Z", fills in the Jira Release Ticket line, and pastes the notes into the ticket and the GitHub Release.
- **Version bumps:** if a changed component still needs a new version, ask the developer running the release before opening the bump PR. Don't put the release ticket on it.

## Generating the notes with Claude Code

From a clone of this repo, run the `release-notes` skill with the new version, the previous tag and, optionally, the file to write:

```text
/release-notes vX.Y.Z vA.B.C {path}
```

Without a path, Claude asks where to write the notes. The skill, in `.claude/skills/release-notes/SKILL.md`, only points Claude here, so this file stays the one place to change the rules. Claude follows this file: it reads Jira only with ACLI, includes tickets in UAT, Ready for Prod or Closed plus the release ticket, lists the tickets and PRs it left out, flags changed components without a new version, and asks before opening a version bump PR. It links the tickets to the release ticket in Jira only if you ask it to (step 10).

## Writing rules

- Use plain language and no emoji.
- Each item says what the change fixes or enables for users or staff, not how the code changed.
- Each item is one bullet: `**Title:** One short sentence. ([REGBACKLOG-XXX](…))`. Keep the sentence to about 20 words, saying what changed for users or staff. Leave details such as limits, field names, versions and edge cases to the ticket. A Base UI Layer item under a UI can add "This comes from the Base UI Layer." as a second sentence. Deployment Notes keep their full detail.
- Every Summary item links its Jira ticket or tickets, but not its PRs. A change with no ticket has no link in the Summary. PR numbers go in the Tickets Included and Pull Requests Included sections.
- A change that affects several applications appears under each of them. Under each application, describe what that application gains.
- Combine dependency-only and security bumps into one item per application, such as "Python security patches", rather than one item per bump.
- Include tickets in UAT, Ready for Prod or Closed. Leave out tickets in any other status, such as Under Review, In Progress or To Do, from every section, along with their Summary items and any PR that is only for left-out tickets.
- The release ticket is the exception: always list it in Tickets Included with "(no PR)", whatever its status. It has no commits or PRs, so don't put it on any commit or PR, including version bumps. A PR shared by included and left-out tickets stays in, listed under the included tickets only, and its left-out tickets are flagged because their code ships with it.
- Leave changes that don't reach a deployed service out of the Summary: CI workflows, test-only changes, docs, devcontainers, linter settings, and code that only runs when someone starts a service directly on their own machine (such as the `app.run` call in `wsgi.py`; deployed services start through gunicorn). Their tickets and PRs still go in Tickets Included and Pull Requests Included. The exception is a workflow that staff use, such as a test email dispatch, which goes in the Summary under Staff Workflows.
- Versions are the exact target versions on `main` when the release branch is cut. Write them in backticks, such as `v1.2.3`, and the release branch too.

## Template

Copy everything below the line. Replace each `{…}` and delete any application section that has no changes.

---

# Production Release - v{X.Y.Z}

## Release Information

- **Jira Release Ticket:** [REGBACKLOG-{id}](https://hous-hpb.atlassian.net/browse/REGBACKLOG-{id}) _(filled in by the author)_
- **Release Branch:** `release/v{X.Y.Z}`
- **GitHub Release:** [v{X.Y.Z} Release](https://github.com/bcgov/STRR/releases/tag/v{X.Y.Z})
- **Previous Tag:** [`{PREV}`](https://github.com/bcgov/STRR/releases/tag/{PREV})

## Summary of Changes by Application

### Examiner UI (`v{version}`)

- **{Title}:** {What this fixes or enables for examiners.} ([REGBACKLOG-{id}](https://hous-hpb.atlassian.net/browse/REGBACKLOG-{id}))

### Host UI (`v{version}`)

- **{Title}:** {What this fixes or enables for hosts and property managers.} ({ticket links})

### Strata Hotel UI (`v{version}`)

- **{Title}:** {What this fixes or enables for strata hotel applicants.} ({ticket links})

### Platform UI (`v{version}`)

- **{Title}:** {What this fixes or enables for platform applicants.} ({ticket links})

### Base UI Layer (`v{version}`)

- **{Title}:** {The shared component or behaviour and which UIs use it.} ({ticket links})

### STRR API (`v{version}`)

- **{Title}:** {What this fixes or enables, in terms of the users or staff it serves.} ({ticket links})

### Jobs & Queue Services

- **{Service name} (`v{version}`):** {What changed for this job or queue service.} ({ticket links})
- **{Service name with several changes} (`v{version}`):**
  - **{Title}:** {What this change fixes or enables.} ({ticket links})
- **{Group title}:** {Service} (`v{version}`), {Service} (`v{version}`) {shared change, such as patched Python dependencies}. ({ticket links})

### Staff Workflows

- **{Workflow name}:** {What staff can now do with this GitHub Actions workflow, and in which environments.} ({ticket links})

## Services to Deploy

_Delete each line whose component has no changes since the last release._

- **STRR API:** `v{version}`
- **Examiner UI:** `v{version}`
- **Host UI:** `v{version}`
- **Strata UI:** `v{version}`
- **Platform UI:** `v{version}`
- **Base UI Layer:** `v{version}` (ships inside the UIs above; not deployed on its own)
- **STRR Email Service:** `v{version}`
- **STRR Pay Service:** `v{version}`
- **Batch Permit Listener:** `v{version}`
- **Auto Approval Job:** `v{version}`
- **Batch Permit Validator Job:** `v{version}`
- **Interactions Update Job:** `v{version}`
- **NOC Expiry Job:** `v{version}`
- **Provisional Approval Job:** `v{version}`
- **Registration Expiry Job:** `v{version}`
- **Renewal Reminders Job:** `v{version}`
- **Backfiller Job:** `v{version}`

## Deployment Notes

_Delete any subsection with nothing in it._

### Before Deploying

- **{Title}:** {What to check, set or confirm before deploying, and where.} ({ticket links})

### Deploy Order

- {Which component to deploy first, and what goes wrong otherwise.} ({ticket links})

### After Deploying

- **{Title}:** {What to run or check after the deploy, such as a backfill run or a check query, and what to expect.} ({ticket links})

### Database Migrations

The STRR API deploy runs these migrations, in this order:

| Migration | What it does | Ticket |
| --- | --- | --- |
| `{migration file name, without .py or the revision ID}` | {What it changes} | {ticket link} |

{For each migration that changes or deletes data: where it runs, and the line to expect in the `strr-api-db-migration-prod` log.}

### Feature Flags

- `{flag}` (LaunchDarkly): {Its Production setting for this release, and when to change it.} ({ticket links})

## Tickets Included

- [REGBACKLOG-{id}](https://hous-hpb.atlassian.net/browse/REGBACKLOG-{id}): {Jira ticket title, in plain language} (PR [#{pr}](https://github.com/bcgov/STRR/pull/{pr}), PR [#{pr}](https://github.com/bcgov/STRR/pull/{pr}))
- [REGBACKLOG-{id}](https://hous-hpb.atlassian.net/browse/REGBACKLOG-{id}): {Jira ticket title, in plain language} (no PR)

## Pull Requests Included

- PR [#{pr}](https://github.com/bcgov/STRR/pull/{pr}): {PR title, as on GitHub, without its ticket tags} ([REGBACKLOG-{id}](https://hous-hpb.atlassian.net/browse/REGBACKLOG-{id}))
- PR [#{pr}](https://github.com/bcgov/STRR/pull/{pr}): {PR title, as on GitHub, without its ticket tags} (no ticket)

---

## How to build each section

Run these from a clone that has the `bcgov` remote for bcgov/STRR. `PREV` is the last production release tag, which is also the Previous Tag under Release Information. The author fills in the Jira Release Ticket.

```bash
PREV=v2.5.8
git fetch bcgov main --tags
```

### Components and their folders

| Name in the notes | Folder | Version file |
| --- | --- | --- |
| Examiner UI | `strr-examiner-web` | `package.json` |
| Host UI | `strr-host-pm-web` | `package.json` |
| Strata Hotel UI (Strata UI) | `strr-strata-web` | `package.json` |
| Platform UI | `strr-platform-web` | `package.json` |
| Base UI Layer | `strr-base-web` | `package.json` |
| STRR API | `strr-api` | `pyproject.toml` |
| STRR Email Service | `queue_services/strr-email` | `pyproject.toml` |
| STRR Pay Service | `queue_services/strr-pay` | `pyproject.toml` |
| Batch Permit Listener | `queue_services/batch-permit-validator` | `pyproject.toml` |
| Auto Approval Job | `jobs/auto-approval` | `pyproject.toml` |
| Batch Permit Validator Job | `jobs/batch-permit-validator` | `pyproject.toml` |
| Interactions Update Job | `jobs/interactions-update` | `pyproject.toml` |
| NOC Expiry Job | `jobs/noc_expiry` | `pyproject.toml` |
| Provisional Approval Job | `jobs/provisional-approval` | `pyproject.toml` |
| Registration Expiry Job | `jobs/registration_expiry` | `pyproject.toml` |
| Renewal Reminders Job | `jobs/renewal-reminders` | `pyproject.toml` |
| Backfiller Job | `jobs/strr-backfiller` | `pyproject.toml` |

Check `jobs/` and `queue_services/` for new folders before each release. Add any you find to this table and to the Services to Deploy list in the template.

### 1. Find what changed in each component

List the components from `bcgov/main`, not the working tree, so a folder that's only on `main` isn't missed. Steps 1 and 2 both use this list:

```bash
COMPONENTS=$( { git ls-tree -d --name-only bcgov/main | grep -E '^strr-(api|.+-web)$'; git ls-tree -d --name-only bcgov/main queue_services/ jobs/; } )
```

```bash
for d in $COMPONENTS; do
  n=$(git log --oneline $PREV..bcgov/main -- "$d" | wc -l)
  [ "$n" -gt 0 ] && { echo "== $d"; git log --no-merges --format='  %h %s' $PREV..bcgov/main -- "$d"; }
done
```

A component with no commits is left out of the notes and isn't deployed.

Then list the commits that touch none of those folders, such as CI workflows, `CODEOWNERS` and docs. They don't change what deploys, but their tickets and PRs go in Tickets Included and Pull Requests Included:

```bash
git log --no-merges --format='%h %s' $PREV..bcgov/main -- . ':!strr-*-web' ':!strr-api' ':!queue_services' ':!jobs'
```

### 2. Check that every changed component has a new version

```bash
for d in $COMPONENTS; do
  [ -z "$(git log -1 --format=%h $PREV..bcgov/main -- "$d")" ] && continue
  f=$d/package.json; git cat-file -e bcgov/main:$f 2>/dev/null || f=$d/pyproject.toml
  old=$(git show $PREV:$f 2>/dev/null | grep -m1 -E '^version *=|"version"' | sed -E 's/.*"([^"]+)".*/\1/')
  new=$(git show bcgov/main:$f | grep -m1 -E '^version *=|"version"' | sed -E 's/.*"([^"]+)".*/\1/')
  echo "$d $old -> $new"
done
```

Then check for changes merged after each component's last version bump:

```bash
for d in $COMPONENTS; do
  [ -z "$(git log -1 --format=%h $PREV..bcgov/main -- "$d")" ] && continue
  f=$d/package.json; git cat-file -e bcgov/main:$f 2>/dev/null || f=$d/pyproject.toml
  bump=$(git log -1 --format=%H -G'^version *=|"version":' $PREV..bcgov/main -- "$f")
  [ -n "$bump" ] && git log --no-merges --format="$d: %h %s" $bump..bcgov/main -- "$d"
done
```

A change listed here ships under a version number that an earlier build already used. Ignore changes that don't reach the deployed service, such as tests or devcontainers.

Each UI builds in `strr-base-web` from `main`, so for each UI also list the base layer changes merged after that UI's last version bump, or since `PREV` if it has none:

```bash
for ui in $(echo "$COMPONENTS" | grep -E '^strr-.+-web$' | grep -vx 'strr-base-web'); do
  bump=$(git log -1 --format=%H -G'"version":' $PREV..bcgov/main -- "$ui/package.json")
  git log --no-merges --format="$ui: %h %s" ${bump:-$PREV}..bcgov/main -- strr-base-web
done
```

If one of them reaches the UI, checked the same way as in step 5, and changes what the UI ships, the UI needs a patch bump too.

If a component changed but its version didn't, or it has changes after its last bump that reach the deployed service, it needs a patch bump before the release branch is cut. Ask the developer running the release first, then open the bump PR. Don't put the release ticket on it, because the release ticket has no commits or PRs. The new versions go into the Summary and Services to Deploy sections.

### 3. Get the tickets and PRs for each commit

Do this for every commit from step 1, in the component folders and outside them.

- **Ticket:** look for `REGBACKLOG-{id}` in the commit subject, the commit body (`git log -1 --format=%b {sha}`) and the PR description (`gh pr view {pr} --repo bcgov/STRR --json body --jq .body`). The PR description is the only place some tickets are named, and a PR can cover more than one ticket.
- **PR:** the `(#{pr})` at the end of a squash-merged subject. If there isn't one, run `gh api repos/bcgov/STRR/commits/{full sha}/pulls --jq '.[].number'`.
- **Ticket title and status:** run `acli jira workitem view REGBACKLOG-{id} --fields summary,status`. This only reads from Jira and changes nothing.

Keep tickets in UAT, Ready for Prod or Closed, and flag the UAT ones to the developer running the release, because they aren't through testing yet. Leave out tickets in any other status, such as Under Review, In Progress or To Do. Always keep the release ticket ("PROD RELEASE - vX.Y.Z"), whatever its status; find it by searching Jira with ACLI, and don't create it.

Left-out tickets whose code is on `main` still ship when the release branch is cut, so give the developer running the release a list of them, grouped by status, with the PRs and Summary items that were dropped. They decide whether to hold or revert the code, or to wait for the tickets to move on and rebuild the notes. Versions stay as they are on `main`, because that's what deploys.

### 4. Check Jira for links the commits don't show

Commits and PR descriptions don't name every ticket. A ticket can name a PR that doesn't name it back, and some tickets have no PR of their own.

First, read every ticket from step 3 with `acli jira workitem view REGBACKLOG-{id} --fields description,comment`. Look for its PRs, written as links (`/pull/{pr}`) or as numbers (`#{pr}`), even when other text comes right before the `#`. Check that each number is a bcgov/STRR PR merged into `main` (`gh pr view {pr} --repo bcgov/STRR --json baseRefName,mergedAt`). Ignore a PR merged into a feature branch: its changes reach `main` through the feature branch's own PR, which step 3 already found. If the PR merged after `PREV` and was done for the ticket, add it to the ticket's PRs and the ticket to the PR's, even if the PR was "no ticket" in step 3. A PR that still has no ticket also goes to a ticket whose own work fixes or finishes that PR, such as a ticket for fixes to a PR that had none. A PR that only builds on a ticket's finished work, such as a dependency update to settings the ticket put in place, stays "no ticket". Leave out a PR the ticket only mentions in passing, for example as the cause of a bug when that PR already has its own ticket, as an earlier attempt, or in a note about which build a fix was deployed in.

Then search Jira for every ticket in Ready for Prod or UAT:

```bash
acli jira workitem search --jql 'project = REGBACKLOG AND status in ("Ready for Prod", "UAT") ORDER BY key DESC' \
  --fields "key,status,summary" --csv --paginate
```

For each ticket that step 3 didn't find:

- **Read the ticket:** run `acli jira workitem view REGBACKLOG-{id} --fields summary,status,description,comment,issuelinks,parent`. Its description often lists its PRs.
- **PR since `PREV`:** if a listed PR merged into `main` after `PREV`, the ticket is in this release. Assign the PR to it, even if the PR was "no ticket" in step 3. Ignore listed PRs that were closed without merging, merged into a feature branch, or shipped in an earlier release.
- **Epic:** if the ticket is an epic whose child tickets are in this release, list it in Tickets Included with "(no PR)".
- **No match, Ready for Prod:** list it in Tickets Included with "(no PR)". Ready for Prod means it's waiting for this release, even when no PR in it names the ticket. Flag it to the developer running the release, who can take it out if it shipped earlier.
- **No match, UAT:** don't add it. List it for the developer running the release, who decides whether it ships with "(no PR)" or isn't done.

The same status rules apply: tickets in UAT, Ready for Prod or Closed go in the notes.

### 5. Write the Summary of Changes items

1. Group the commits for each application by ticket. One ticket becomes one item, even if it took several PRs.
2. Write the title as the outcome, such as "Email Confirmation Flow". Avoid the commit's wording, such as "feat(ui): add confirm email".
3. Write the description from the ticket, the PR description and the PR's code. Read the diff for each application folder the PR touches, because a PR can change an application its description doesn't mention, such as a new error message. Say who benefits and what they can now do, or what no longer goes wrong.
4. Combine changes with no ticket that only bump dependencies or pins into one security-and-dependency item for that application. A change with no ticket that users or staff would notice gets its own item, with no link.
5. Check each change in `strr-base-web` for the UIs it reaches. The other UIs extend the base layer, so a change to a shared component, layout, store or composable ships in every UI that uses it, even when no commit touches that UI's folder. Search each UI's `app` folder for what changed, for example:

   ```bash
   grep -rln -E "connect-form|useConnectFeeStore" strr-*-web/app
   ```

   Add an item under each UI that uses it, describe what users of that UI will see, and end the item with "This comes from the Base UI Layer." In the Base UI Layer item, name the UIs that use it. Leave out a UI whose own code turns off or replaces the change.
6. State only what the code, a PR or a ticket shows, and give exact numbers, such as 6,399 rather than "about 6,400". Don't carry wording over from earlier notes without checking it.
7. Check that every ticket in Tickets Included appears in at least one Summary item, unless it only changes CI, tests, docs, devcontainers, linter settings or local-only run code. A ticket that another ticket's PR fixed goes on that item. Also check that every change to a workflow staff use, such as the test email dispatch, has an item under Staff Workflows.
8. Check that every changed source file is covered. List the files each deployed component changed since `PREV`, leaving out tests:

   ```bash
   git diff --name-only $PREV bcgov/main -- $COMPONENTS ':!*/tests/*' ':!*.spec.ts' ':!*/test_*.py' ':!*.lock' ':!*pnpm-lock.yaml'
   ```

   Read the change to each file. A change that users or staff would notice needs a Summary item, even when no PR description or ticket mentions it, such as a new redirect after sign-in.

### 6. Build the Services to Deploy list

Fill in the version on `main` for every component that has commits since `PREV`, and delete the lines for components with none. The list follows the order of the table above: the API and UIs, then the queue services, then the jobs.

The Base UI Layer isn't deployed on its own: each UI builds it in. Step 2 gives every UI that a base layer change reaches a new version, so each one is listed the normal way. Keep the Base UI Layer line, with its note that it ships inside the UIs.

### 7. Write the Deployment Notes

Cover everything that ships, including changes for tickets left out of the notes.

- **Migrations:** list the migrations added since `PREV`, in revision order:
  `git diff --name-only --diff-filter=A $PREV bcgov/main -- strr-api/migrations/versions`
  For each one that changes or deletes data, copy the lines it prints from the migration's own code (its `print` calls), and check them against its PR description. Leave out a line that can't appear, such as one for a value the migration already sets.
- **Settings:** list the deploy settings that changed, then read each diff:
  `git diff --stat $PREV bcgov/main -- '*/devops/*'`
- **Rollout notes:** search each PR description, and each ticket's Jira description and comments from step 4, for vault values, LaunchDarkly flags, deploy order, "before merge" or "before deploy" steps, and anything done by hand in DEV or TEST, such as a backfill run or access setup. A step done by hand in DEV and TEST usually has to be done in Production too, so add it to the Deployment Notes. Read tickets with no PR too: they can hold rollout steps that no PR mentions. Also read the release ticket's description and comments: they can hold release-day checks, such as a query to re-run before a delete migration and the count it expects.
- **After deploying:** put steps to run after the deploy, such as a backfill run or a check query after a migration, under After Deploying, with what to expect.
- **Migration image:** always include the note that the Production migration job's image comes from `:dev` by way of `:test`, so `:test` must be a build of `main`.

### 8. Build the Tickets Included list

List every ticket, one per line, newest first. Each line starts with the ticket number and its Jira title, with only small edits: drop prefixes such as `BUG:`, `CR -`, `[STRR]`, `[Security]`, `Tech Debt: M3:` or `feat(api):`, and fix spelling and capitalization. Keep the rest of the wording, so the title matches what people see in Jira. It ends with the ticket's PRs in parentheses, across all components. A ticket that shipped without a PR of its own ends with "(no PR)".

Include the tickets left out of the Summary, such as CI, test or docs work, so the developer can close them with the release.

### 9. Build the Pull Requests Included list

List every PR from steps 3 and 4, newest first, including PRs with no ticket and PRs outside the component folders. Each line starts with the PR number and its title as on GitHub, minus any ticket tags, such as a trailing `(REGBACKLOG-503)` or a `REGBACKLOG-434` right after the prefix, because the linked tickets at the end replace them. Keep a ticket number that is part of the title's sentence, such as "print the REGBACKLOG-494 migration's result". The line ends with the tickets the PR is for in parentheses, or "(no ticket)". Mark a PR that hasn't merged yet with "(open)" after its number.

```bash
gh pr view {pr} --repo bcgov/STRR --json number,state,title,body \
  --jq '[.number, .state, .title, ([(.title+" "+.body)|scan("REGBACKLOG-[0-9]+")]|unique|join(","))]|@tsv'
```

A PR description sometimes mentions a ticket only in passing, such as "this runs after REGBACKLOG-494's migration". Check any PR that comes back with more than one ticket, and keep only the tickets it was done for.

### Check the notes before handing them over

- Every PR from step 1 is in Pull Requests Included, and every ticket from steps 3 and 4 is in Tickets Included.
- The two lists agree: each PR's tickets match the PRs listed under those tickets.
- Every ticket in Tickets Included that reaches a deployed service has a Summary item.
- Every changed source file from step 5 is covered by a Summary item, or changes nothing users or staff would notice.
- Every number and log line in the notes matches the code, a PR or a ticket.
- The Deployment Notes include every step found in step 7, including steps done by hand in DEV and TEST.

Then give the developer running the release the lists from steps 3 and 4: UAT tickets, left-out tickets, Ready for Prod tickets added with "(no PR)", and PRs left as "no ticket" that a ticket mentions in passing.

### 10. Optional: link the tickets to the release ticket

Do this only when the developer running the release asks for it. It's the only step that changes Jira. Link each ticket in Tickets Included to the release ticket with the "Relates" type, as on [REGBACKLOG-421](https://hous-hpb.atlassian.net/browse/REGBACKLOG-421). Don't link the release ticket to itself, and change nothing else on any ticket.

1. List the release ticket's current links, so you don't add a ticket that's already linked:

   ```bash
   acli jira workitem view REGBACKLOG-{release} --fields issuelinks --json > links-before.json
   ```

2. Link one ticket as a test, then check it on both tickets in Jira before going on:

   ```bash
   acli jira workitem link create --out REGBACKLOG-{release} --in REGBACKLOG-{id} --type Relates --yes
   ```

3. Link the rest in one batch from a JSON file, one entry per ticket. Use JSON, not CSV: with ticket keys, `--from-csv` fails with "Issue does not exist", and `--type` can't be combined with either file option.

   ```json
   [{"inwardIssue": "REGBACKLOG-{id}", "outwardIssue": "REGBACKLOG-{release}", "type": "Relates"}]
   ```

   ```bash
   acli jira workitem link create --from-json links.json --yes --ignore-errors
   ```

4. Check the result: the release ticket should have one "Relates" link for each other ticket in Tickets Included, with none missing, extra or duplicated. Save the output to a file before parsing it, because a slow reply can come back empty.

   ```bash
   acli jira workitem view REGBACKLOG-{release} --fields issuelinks --json > links-after.json
   ```
