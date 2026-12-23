# Ticket tracking (`scripts/tracker.py`)

Tickets are GitHub issues, and the state of every ticket lives in its labels, so `gh issue list --label …` and the issue sidebar always show the truth. Every change also leaves a comment on the issue, which serves as the audit trail and the claim lock.

## Config (`config.json` → `tracker`)

| Key | Default | Meaning |
|---|---|---|
| `project` | repo folder name | prefix of the session tags |
| `repo` | `gh repo view` | `owner/name` |
| `session_label` | `{project}-{session}` | session tag, e.g. `acme-03` |
| `coordinator_session` | `00` | the only session that may set merged / staging / deployed / done / cancelled |
| `milestone_mode` | `github` | `github` = native milestones; `label` = `milestone:<name>` labels |
| `close_on` | `done` | first state that closes the issue: `merged`, `staging`, `deployed` or `done` |
| `stale_hours` | `24` | a claim with no issue update for this long shows as stale on the board |
| `sessions` | `12` | how many `<project>-NN` labels `setup` creates (00 to N) |
| `status_prefix` | `status:` | prefix of the status labels |

## Labels

| Label | Meaning |
|---|---|
| `type:epic`, `type:story`, `type:task`, `type:milestone` | hierarchy level |
| `epic:<key>` | the epic the ticket belongs to (keys are slugs or numbers) |
| `feature:<slug>` | optional feature tag |
| `milestone:<name>` | the milestone, in label mode only |
| `queue:NN` | the planned list the ticket is in (`lane:NN` before 0.10; still read) |
| `area:<name>` | a part of the repo the ticket touches; a ticket can have several. Tasks copy their story's unless you pass `--area` |
| `<project>-NN` | the claiming session: present only while the ticket is in-progress, testing, blocked or merging |
| `status:<state>` | exactly one per issue |
| `size:S\|M\|L`, `priority:pN` | scheduling inputs |
| `release:vX.Y.Z` | the release a ticket shipped in (set by `release.py staging`) |

The body of each story or task carries `Parent: #N` and `Depends on: …` lines. The DAG reads them, and they also link the issue as a GitHub sub-issue.

## States

| State | Who sets it | Session tag | Issue |
|---|---|---|---|
| todo | creation, release | removed | open (reopened if it was closed) |
| in-progress | claim / session | kept | open |
| testing | session | kept | open |
| blocked | session (`--note` required) | kept | open |
| merging | session (`--pr`) | kept | open |
| merged | coordinator | released | closed if `close_on` = merged |
| staging | coordinator (`release.py staging`) | released | closed if `close_on` ≤ staging |
| deployed | coordinator (`release.py prod`, or `tracker.py deployed`) | released | closed if `close_on` ≤ deployed |
| done | coordinator, after review | released | closed |
| cancelled | coordinator | released | closed as not planned |

Allowed moves are defined in `TRANSITIONS` in `tracker.py`. A move outside them is refused unless you pass `--force`, which doesn't lift the coordinator-only rule. An issue with no status label counts as todo while it is open, and done once it is closed.

How the DAG reads these states:
- merged, staging, deployed, done and cancelled count as **done**;
- in-progress, testing and merging, or any claim, count as **in progress**;
- blocked means **not ready**.

## Only the coordinator's machine

Session numbers come from a folder name or `LANE_SESSION`, and a session with neither counts as 00. So the number alone can't stop a second machine's session from acting as the coordinator. The machine is checked too:

- `coordinator --take` records this machine, as `Coordinator machine: <id>` in the description of the `<project>-00` label. The ID is a hash of the hardware's own ID, so it doesn't show the computer's name, and copying your home folder to a new Mac doesn't copy the role.
- `coordinator` lists every machine's role and says which one this machine has. `coordinator --check` fails unless this session may merge.
- `coordinator --join` records this machine as a sub-coordinator's, in the description of its lead session's label (`<project>-20`, say). This is a record for people and tools to read; it grants nothing.
- `coordinator --leave` gives up this machine's role. Only the session that leads the machine can run it. It doesn't stop lanes, so finish or release them first.
- **Refused anywhere else:** the coordinator-only states, `relabel --apply`, any claim or ticket move as session 00, `decision.py status`, `adr.py status`, `release.py promote|staging|prod` and `roadmap.py sync --apply`. `--force` doesn't get around it.
- **Nothing recorded yet:** the same commands are refused everywhere, so an update from before 0.10 needs one `coordinator --take`.
- **Moving the coordinator,** once the owner agrees: `--leave` on the old machine, then `--take` on the new one. Between the two, nobody can do coordinator work, and `claim` and `next` are refused for every session. Lanes already running save their work in a PR and wait. If the old machine can't be reached, `--take --force` on the new one; the old one is refused from then on. A sub-coordinator that takes the role stops being listed as one, and the old coordinator can `--join`.

This stops mistakes, not a determined session: anyone who can edit the repo's labels can change the record, and `gh pr merge` run directly isn't covered. Branch protection on GitHub is the way to enforce that.

## Claims are race-safe

1. `claim` refuses if another session's tag is on the issue, if the status isn't todo, or if this session already holds an active ticket.
2. Otherwise it posts `<!-- lane:claim <tag> <nonce> -->`, adds its tag and `status:in-progress`, and re-reads the comments.
3. Since the last release or reset, the earliest claim comment wins. A session that loses removes its tag and posts a release comment.
4. Two sessions racing for one ticket therefore always agree on a single owner.

## Changing `lane:NN` to `queue:NN`

Version 0.10 writes `queue:NN`. It reads both names, and `queue:NN` wins when a ticket has both, so nothing breaks before you change a repo over. Versions before 0.10 don't see `queue:NN`, so the order matters:

1. Update the plugin on **every** machine that works on the repo, and restart its sessions. Run `tracker.py coordinator --take` on the coordinator's machine. From then on, new tickets get `queue:NN`.
2. `tracker.py relabel` is a dry run. It lists every label and issue it would change.
3. `tracker.py relabel --apply` does it (coordinator only). Where `queue:NN` doesn't exist yet, the label is renamed, which keeps it on every issue and PR and doesn't touch their update times. Where it does, issues move one at a time and the old label stays in the repo, unused.

Running it again is safe. `Lane:` lines in `docs/roadmap.md`, the `--lane` and `--lanes` flags and `queue.lane_label` in `config.json` still work. The `<!-- lane:claim … -->` comment markers keep their name: they mark a session taking a piece of work, which is what a lane is.

## Worktree cleanup

`cleanup [--worktree PATH] [--remove] [--force]`:
1. Refuses if the worktree has uncommitted changes, or if its branch has no merged PR (`gh pr list --head <branch> --state merged`). `--force` skips the PR check.
2. Fetches.
3. Then either detaches the worktree at `origin/<integration_branch>` and deletes the local branch, which suits long-lived lane worktrees, or with `--remove` deletes the worktree entirely.
4. It never removes the main checkout.
