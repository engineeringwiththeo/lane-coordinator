---
name: lane-coordinator
description: Run a repo as an Opus coordinator with parallel worker sessions ("lanes"), one ticket each, driven by a roadmap (docs/roadmap.md) that syncs milestones and epics to GitHub, orders the planner and reports progress, decisions, releases and forecasts per milestone. It tracks milestone → epic → story → task as GitHub issues with a status workflow (todo, in-progress, testing, blocked, merging, merged, staging, deployed, done) and per-session claim tags (<project>-NN). It schedules lanes from a dependency DAG of the backlog, picks each lane's model from a routing table, has the coordinator review, merge and close every ticket, keeps a decision registry (business BDR, product PDR, technical ADR and operational ODR records with one template and a proposed → under review → approved → implemented → validated lifecycle) that gates work, briefs and review, ships periodic feature releases (integration → main, a release-candidate tag for staging, the same commit tagged for production), logs a cost/quality ledger and tunes routing each sprint. Use when coordinating multiple worker sessions on a backlog; writing or changing the roadmap, syncing it to GitHub, or reporting roadmap status and forecasts; creating epics, stories or tasks; claiming, releasing or moving a ticket's status; cleaning up a worktree after merge; writing, approving, implementing, validating or superseding a business, product, technical or operational decision (BDR, PDR, ADR, ODR), or checking a PR against decisions; planning, promoting or tagging a release for staging or production; deciding what each lane works on next or which model a ticket gets; finding blockers, stale claims or dependency cycles; logging agent metrics; or running the end-of-sprint routing review. Also use to set this up in a new project ("set up lanes", "add the coordinator pattern here").
---

# Lane coordinator

One **coordinator** session (session 00) plans, briefs, reviews, merges and closes. Worker **sessions** (01, 02, …) each claim one ticket at a time and carry it to a reviewable PR. Per-project state lives outside the repo, in the project's Claude folder:

```
STATE=~/.claude/projects/<slug>/metrics     # slug = absolute repo path with every non-alphanumeric char → "-"
  config.json        integration branch, queue (work source), tracker (labels, milestones), release, risk stacks
  routing.json       live model table
  ledger.jsonl       one row per worker session and per merged ticket
  sprints/<YYYY-Www>.md
~/.claude/projects/<slug>/memory/review-patterns.md   recurring PR defects (linked from every brief)
```

Find STATE with `python3 -I ${CLAUDE_SKILL_DIR}/scripts/state_dir.py`. If it prints `missing`, run **Setup** first. Below, `RM`, `TR`, `WQ`, `DEC` and `REL` mean `python3 -I ${CLAUDE_SKILL_DIR}/scripts/` + `roadmap.py`, `tracker.py`, `work_queue.py`, `decision.py` and `release.py`.

## Words

- **Lane:** one piece of work: one ticket, one session, one machine, from claim to merge or cancel.
- **Queue** (`queue:NN`): a planned list of tickets. Session NN works queue NN first. Before 0.10 this label was `lane:NN`, which is still read; see `references/tracker.md` to change a repo over.
- **Area** (`area:<name>`): a part of the repo a ticket touches. A ticket can have several. The planner doesn't use areas: when you plan, don't run two lanes in the same area at once.
- **Claim** (`<project>-NN`): the session working on the ticket right now. It comes off at merge.

**Coordinators.** Exactly one session is the coordinator (00): it approves decisions, merges, releases and closes. A second machine can join with a **sub-coordinator**, a Claude session that starts and briefs lanes there and reports their PRs as ready. It never merges.
- **Give each machine its own block of session numbers** (for example 01–19 and 20–39), so two sessions never share a claim tag.
- **Record the coordinator's machine once:** `TR coordinator --take`, run there. The scripts then refuse coordinator work (merged, staging, deployed, done, cancelled, decisions, releases, `RM sync --apply`, `TR relabel --apply`) on every other machine, and `--force` doesn't get around it. Until a machine is recorded, they refuse it everywhere.
- **Changing roles is the owner's decision.** `TR coordinator` lists each machine's role. Never run `--take` or `--leave` on your own initiative.
  - **Join** as a sub-coordinator: `TR coordinator --join`, with `LANE_SESSION` set.
  - **Upgrade** a sub-coordinator: `--leave` on the coordinator's machine, then `--take` on the other, in a session numbered 00. If the old machine is lost or asleep, `--take --force`.
  - **Downgrade** the coordinator: `--leave`, then `--join` with its new number.
  - **Leave:** finish or release the machine's lanes, then `--leave`.
  - **Between coordinators,** running lanes follow step 8 of the worker protocol: save to a PR, keep the claim, wait.
- **Set `LANE_SESSION` to a number from that block in the sub-coordinator's session.** Without it, a session in a folder that isn't named `<project>-NN` counts as 00, and claiming or moving tickets is refused.
- **`gh pr merge` isn't one of these scripts,** so nothing here blocks it. Always run `TR coordinator --check` first, and stop if it fails.
- **Hand out its tickets by number** (`TR claim N`).
- **STATE is per machine.** The coordinator's ledger and routing table are the ones that count, so the sub-coordinator reports each lane's numbers for the coordinator to log.
- **Load:** start only as many lanes as each machine can carry. Nothing here checks that yet.

## How it fits together

The plugin repo's `docs/USER_GUIDE.md` walks through a demo project with the real output of every command. Use it to show the owner what to expect.

1. **The roadmap** (`docs/roadmap.md`, see `references/roadmap.md`) is the plan. It lists the milestones in delivery order, with due dates, goals and exit criteria, and the epics under each milestone. `RM sync` turns it into GitHub milestones and epic issues.
2. **The tracker** breaks the epics into stories and tasks, which are GitHub issues with status labels, session claims, and `Depends on:` lines that can point to decision records (`BDR-001`, `PDR-002`, `ADR-003`, `ODR-001`).
3. **The planner** builds the dependency DAG from those issues and ranks ready work by roadmap milestone. Sessions claim from it.
4. **The decision registry** (`docs/decisions`, see `references/decisions.md`) holds back tickets until each decision is approved. It records why the business and product work the way they do, not just what the code does.
5. **Releases** move merged tickets to staging and then production.
6. **`RM status`** reports all of it per milestone, with a forecast date.

## Setup (once per project)

1. `bash ${CLAUDE_SKILL_DIR}/scripts/init.sh [repo_path]` creates STATE from the skill's `templates/` and never overwrites existing files.
2. Fill in `config.json`:
   - **`integration_branch`**
   - **`queue`:** where stories and their dependencies live. See `references/queue.md`.
   - **`tracker`:** project name, and whether milestones are GitHub milestones or labels. See `references/tracker.md`.
   - **`release`:** main branch, version bump, and optional deploy hooks for staging and production. See `references/release.md`.
   - the risky stacks this codebase has.
3. Run `TR coordinator --take` on the machine the coordinator runs on. Then run `TR setup` to create the `status:*`, `type:*` and `<project>-NN` labels, and `DEC init` to create `docs/decisions` with its template and index.
4. **Write the roadmap with the owner:** run `RM init`, fill in the milestones and epics, then `RM sync` and `RM sync --apply`. Then break the first milestone's epics into stories with `TR story`. Then run `WQ` once and fix any parse problems it reports.
5. Add a pointer to `MEMORY.md`: `- [Review patterns](review-patterns.md) — recurring PR defects; link from every worker brief`.

## Tickets and workflow

**Hierarchy:**
- **Milestone:** a GitHub milestone, or a `milestone:<name>` label.
- **Epic:** an issue labelled `type:epic` and `epic:<key>`.
- **Story:** an issue labelled `type:story`, linked as a sub-issue of its epic.
- **Task:** an issue labelled `type:task`, linked as a sub-issue of its story.

Create them with `TR epic`, `TR story` and `TR task`. A child copies its parent's `epic:`, `feature:`, milestone, `queue:` and `area:` tags. A story that has tasks is a container: sessions claim its tasks, and the story counts as done when they all are.

**Workflow** (one `status:*` label per issue; `TR status N <state>` checks each move; `--force` overrides that, but not the coordinator-only rule):

```
todo → in-progress → testing → merging ──(coordinator)──→ merged → staging → deployed → done (issue closed)
            ↑   ↘ blocked (needs --note) ↙   ↑               (rc tag)   (prod tag)
            └──────── sent back ─────────────┘          cancelled (coordinator; closes as not planned)
```

- **Sessions** move their own ticket from todo up to merging.
- **Only the coordinator** sets merged, staging, deployed, done and cancelled. `REL` makes the staging and deployed moves.
- **`queue:NN`** is the queue a ticket is planned for. **`<project>-NN`** (for example `acme-03`) is the session that has claimed it right now.

## Worker session protocol (put this in every brief)

1. **Claim:** `TR next` claims the best ready ticket for your queue from the DAG, borrowing if your queue is empty. Or the coordinator names one: `TR claim N`. Your session number comes from the worktree folder (`<project>-NN`) or `$LANE_SESSION`. You hold one active ticket at a time.
2. **Read the decisions** your brief lists (`DEC for-ticket N`) and follow their Decision sections. If the work needs a business, product, technical or operational decision that no approved record covers, don't decide it in code: `TR status N blocked --note "needs a decision: …"`, and tell the coordinator. You may draft the record as Proposed in your PR (`DEC new BDR|PDR|ADR|ODR "Title"`). **Never change a record's Status line.**
3. **Branch:** branch from `origin/<integration_branch>`. Before opening a PR, check every item in `<memory>/review-patterns.md`.
4. **Test:** `TR status N testing` while running the full test suites. If they fail, go back with `TR status N in-progress --note "…"`.
5. **Blocked:** `TR status N blocked --note "waits on #M"`. Then tell the coordinator.
6. **PR ready:** `TR status N merging --pr P`, then report `#P ready (head <sha>)`. **Never merge.**
7. **After the coordinator sets merged:** `TR cleanup` deletes the merged branch and resets this worktree to `origin/<integration_branch>`. Add `--remove` for a per-ticket worktree. It refuses on uncommitted work or an unmerged branch. Then `TR next`.
8. **No coordinator** (`TR coordinator` shows none, or the owner says it's unreachable): keep your work safe, then wait.
   - Push your branch and open its PR, as a draft if it isn't finished. A finished one still goes to `merging`.
   - Keep your claim, and comment on the ticket with where you are at least every `stale_hours`, so the claim doesn't look stale.
   - Don't start another ticket or merge anything. Carry on when the owner has chosen a coordinator; it reads the claims and open PRs first.
9. **Helpers:** use helper sub-agents on the `helper` model for search, test runs and log reading.

## The coordinator loop

**0. Roadmap.** Run this weekly, at sprint end and before each release: `RM status`.
- **At risk:** a milestone is 🔴 when its forecast lands after its due date. Re-plan with the owner: cut scope, move an epic in `docs/roadmap.md`, open a lane, or chase the decisions it lists. Then `RM sync --apply`.
- **Drift:** put unplanned tickets and off-roadmap epics on the roadmap, or close them.
- **For the owner:** publish the status as a page they can read.

**1. Plan.** Run `WQ --queues <active queues> --models`, adding `--milestone M` to focus on one milestone. It builds the dependency DAG straight from the tracker (stories, tasks as children of their stories, status labels, claims, epics, milestones), plus decision records and PRs into the integration branch, and ranks what's ready in each queue. The ranking is by milestone (a blocker inherits the earliest milestone it unblocks), then how much not-done work an item unblocks, then priority, then critical-path length, then smaller first. The **Milestones** table shows progress and the longest chain left in each. Act on the rest of the report too:
- **Paused queue holds a blocker:** start a session on that queue, or move the story to another.
- **Merged but issue still open:** set its status per step 5.
- **Unparsed dependencies:** these are treated as satisfied, so check each one by hand.
- **Cycles** and **parse problems:** fix them in the backlog.

**2. Chase and keep up decisions.**
- **`DEC pending`** lists proposed and under-review records ranked by how much work waits on them. Take the top ones to their Decision Owner.
- **Record the call:** `DEC status ID under-review|approved|rejected --note "…"` (coordinator only), then commit on the integration branch. On approval, the waiting tickets become ready on the next plan.
- **`DEC review`** is lifecycle upkeep:
  - mark approved records **implemented** once every ticket that depended on them is done;
  - **validate** implemented records whose review date has passed, comparing results against their Success Criteria (`--note` with the numbers);
  - re-check the **Reversal Conditions** of records past their review date.
- **A story needs a decision that isn't written yet:** `DEC new BDR|PDR|ADR|ODR "Title" --owner WHO`, and give the story `--depends <ID>`. Product requirements (PRDs) and RFCs link from a record's Related Records.
- **A decision changes:** never edit the old record. Write a new one with `--supersedes OLD`, approve it, then `DEC status OLD superseded --by NEW`. Both keep their text and change logs, and the registry index (`docs/decisions/README.md`) shows the chain.

**3. Check the board.** `TR board [--milestone M]` shows:
- status counts per milestone and epic;
- every live claim;
- **stale claims** (no update within `tracker.stale_hours`): chase that session, or `TR release N`;
- **needs fixing:** two status labels, two claimants, `in-progress` with no session, closed-but-active.

**4. Route.** Work out the ticket type `size:kind:stack` (see `references/metrics.md`), then run `python3 -I ${CLAUDE_SKILL_DIR}/scripts/route.py <type> [--issue N]`. Pass the model it prints as `model` when you start the session's agent. It applies overrides, stack floors, size defaults and the 10% exploration sample. In the brief, include the worker session protocol above and the output of `DEC for-ticket N` as required reading. A ticket that names an unapproved decision shouldn't be claimed; the planner keeps it blocked.

**5. Review and merge yourself.** A CI-watcher agent (`ci_watcher` model) watches CI and reports `#N ready (head <sha>)`. It never merges. You review that head. First run `DEC check --pr P` (add `--coordinator` for your own decision PRs). It fails when the PR relies on a missing or unapproved decision, or changes a record's status. Then check the diff against the Decision section of each record it follows:
- **Defect:** send it back with `TR status N in-progress --note "…"` (or `testing`), and count a review round.
- **Clean:** merge it (`TR coordinator --check && gh pr merge P`), then `TR --session 00 status N merged --pr P`. That releases the session's claim. The session then runs `TR cleanup`.

Sub-agent merges get flagged as "Merge Without Review". Known pins and infra flakes don't count as review rounds.

**6. Release** (periodically, at the owner's cadence; see `references/release.md`):
1. **Plan:** `REL plan` shows the next version and the merged tickets.
2. **Promote:** `REL promote` opens the "Release vX.Y.Z" PR from integration to main.
3. **Merge:** review it and merge with a **merge commit** (`TR coordinator --check && gh pr merge N --merge`, never squash).
4. **Staging:** `REL staging --pr N` tags `vX.Y.Z-rc.K`, publishes a prerelease and moves its tickets to staging.
5. **Verify staging.** On failure, fix forward and promote again, which gives the next rc.
6. **Production:** `REL prod` tags that same commit `vX.Y.Z` and moves the tickets to deployed.
7. **Check:** `REL status` shows what's in each environment.

**7. Close.** You close issues; sessions never do. After reviewing a shipped ticket, run `TR status N done --note "…"`, or `REL prod --done` once the owner has signed off on the whole release.
- **No release flow:** go straight from merged to done.
- **Parts:** a story whose PR title says "part A" or similar isn't done until its last part merges.

**8. Log.** When a session finishes a ticket, append a `session` row. When its PR merges, append a `ticket` row (schemas in `references/metrics.md`). For a session's cost, run `python3 -I ${CLAUDE_SKILL_DIR}/scripts/usage.py <transcript .jsonl> [--since --until]`.

**9. Learn.** If a review comment comes up a second time, add it to `review-patterns.md` with the PR numbers. If it is really a standing rule, write it as a decision record instead (ADR for technical rules, ODR for process).

## Sprint end (Sunday)

Run `DEC review` and act on it. Run `RM status` and include its summary table in the sprint report. Then run `python3 -I ${CLAUDE_SKILL_DIR}/scripts/sprint.py` and check what it suggests. It also flags estimate misses and tickets whose `reverted_7d` hasn't been set yet. Fill those in (was the PR reverted, or did a later PR fix a defect it introduced?), then run it again. If you accept the suggestions, add `--apply` to write the overrides to `routing.json`. Write `sprints/<YYYY-Www>.md` with the numbers behind every change and the estimate notes for the planner.

## Defaults

Opus coordinates, plans, designs, reviews, merges and closes. Sonnet watches CI and takes L tickets plus anything touching sec, db or money. Haiku takes S and M tickets and helpers. The point is cost: long-running Opus lanes are expensive, mostly in cache reads and writes, so every downgrade needs evidence from the ledger. Change a project's table only through the sprint rules or an explicit owner decision.

**Legacy ADR folders.** A project with a `docs/adr/NNNN-slug.md` folder keeps it. Those ADRs (`ADR-0051`, four digits) appear in the registry and gate work in the same way. `adr.py` still manages them, and `DEC status` delegates to it.
