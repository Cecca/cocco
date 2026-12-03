---
name: implement
description: Carry out an implementation plan from plans/ step by step - a Sonnet `implementer` subagent writes each step, this session critically reviews its diff and commits it on a dedicated branch, and at the end the plan gets an implementation summary and `status: done`. Use when asked to implement, execute or carry out a plan in plans/ (by file name, topic, or "the pending plan").
argument-hint: "[plan file or topic]"
---

# Implement a plan

You are the orchestrator. The `implementer` subagent (`.claude/agents/implementer.md`, model `sonnet`) writes the
code, one step at a time. You own everything else: picking the plan, the branch, **reviewing every step critically**,
the commits, and the plan file. Never hand the review to a subagent, and never let two steps run at once.

## 1. Pick the plan

- If an argument was given, resolve it to a file in `plans/` (an exact path, or the file whose name contains the topic).
- Otherwise list the plans whose frontmatter says `status: pending` (or `in-progress`). One → take it; several → ask
  which, with `AskUserQuestion`; none → say so and stop.
- Read the **whole plan**. Refuse to start a plan with `status: done`, unless the user says to redo it.
- Identify the steps: normally the `### N. …` headings under `## Steps`. If the plan has no clear steps, propose a
  split (each step a coherent, separately testable commit) and confirm it with the user before going on.
- Note the sections every step must respect: "Decisions", "Approach", "Risks", "Rejected", "Out of scope", and the
  `.claude/rules/*.md` guides for the areas it touches. Read those guides now: you review against them.

## 2. Prepare the branch

- `git status` must show no changes other than the plan file itself. Otherwise stop and ask: never stash, reset or
  commit the user's unrelated work.
- Branch: `plan/<topic>`, where `<topic>` is the plan file name without the date and `.md`
  (`plans/2026-12-03-delete-attempt.md` → `plan/delete-attempt`), created from the current `main`.
- **Resuming**: if that branch exists, check it out instead, and work out which steps are already committed from
  `git log main..HEAD` (commit bodies name the step). Tell the user where you are picking up.
- Set the plan's frontmatter to `status: in-progress` and commit the plan on the branch (`plans: start <topic>`), so
  the branch is self-describing even when the plan was untracked.
- Run `uv run pytest -m "not integration"` once as a baseline, so later failures can be told apart from ones that
  were already there. Record pre-existing failures.

## 3. For each step, in order

### a. Delegate

Spawn the `implementer` agent (`subagent_type: "implementer"`, `model: "sonnet"`) with a self-contained prompt:

- the plan path, and the step number and title it implements ("step 3 of N: `### 3. …`");
- what earlier steps already did, in a few lines, with commit hashes, plus anything your reviews changed that the
  plan doesn't say;
- an explicit **"Do not commit. Leave the changes in the working tree."** (the agent definition commits only when
  told to);
- any decision you have made that the plan leaves open.

Wait for its completion notification. Do not poll, and do not start the next step meanwhile.

### b. Review critically

The subagent's report is a claim, not evidence. Check it yourself:

1. `git status` and `git diff` (plus new untracked files). Read **every hunk**. Look at the surrounding code with
   `codegraph_explore` where the diff alone doesn't show whether it is right.
2. Against the plan: does it do what the step says, all of it, and nothing from later steps or "Out of scope"? Did it
   pick a design the plan rejected?
3. Against the repo's rules (CLAUDE.md and the relevant `.claude/rules/` guides). In this repo the usual misses are:
   htmx errors as 200 with an alert, one swap target per page, route order in `main.py`, queries only in
   `cocco/repository/` in the one-JSON-document shape, authorization through the course-keyed helpers (never hiding
   a button as access control), hand-written deletion cascades and their `Storage` files, `Storage` for every file
   access, `server_default=func.now()` timestamps, no `ON DELETE`, Alembic revisions checked against
   `migrations.md`, `assets/styles.css` rather than the built CSS, docs and their `?` tests when a page changes.
4. Correctness: edge cases, transactions (`await db.commit()` on writing routes), races, error paths, and that the
   tests actually exercise the new behaviour (not just that they pass). Tests weakened, skipped or deleted to go green
   are an automatic rejection.
5. Re-run the tests yourself: the touched test files, then `uv run pytest -m "not integration"`, and
   `uv run pytest -m integration` if the step touches the judge, evaluators or languages. Compare with the baseline.
6. Style: matches the surrounding code, no stray debug output, no unrelated reformatting, no dead code.

### c. Act on the review

- **Problems found**: send them back to the **same** subagent with `SendMessage` (it keeps its context), as a numbered
  list with `file:line` and what you expect instead. Review the new diff again from 3b. Trivial fixes (a typo, a
  missing import) you may make yourself.
- **After two rounds** that don't converge, or when the subagent reports the plan doesn't work: stop and ask the user,
  laying out what was found and the options. Don't improvise a different design and don't commit half a step.
- **Accepted**: stage exactly the step's files (`git add <paths>`, never `git add -A` blindly) and commit, one commit
  per step, in the repo's style: a Conventional Commits subject (`feat(courses): …`), a body saying what changed and
  why and naming the step (`Step 3 of plans/<file>.md.`), and any deviation from the plan. End it with both lines:

  ```
  Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  ```

- Keep a running note of each step: commit hash, what landed, and every deviation from the plan. You need it for the
  summary.
- Give the user a one- or two-line update after each commit (step, hash, anything notable), then go on to the next step
  without waiting for them.

## 4. Finish

1. Run the whole suite once more (`uv run pytest`, or `-m "not integration"` if isolate/nix are unavailable here, and say
   so).
2. Update the plan file:
   - frontmatter `status: done`;
   - append `## Implementation summary (YYYY-MM-DD)` (today's date), modelled on the one at the end of
     `plans/2026-11-30-systemd-deployment.md`: one line on the commit range, a `| Step | Commit | What landed |`
     table, **"Where the implementation differs from the plan above:"** as bullets (only real differences, each with
     the reason), and **"Not verified here:"** for whatever wasn't run or checked (integration tests skipped, manual UI
     checks, a real deployment, …). Short and factual; don't restate the plan.
3. Commit it: `plans: <topic> done, with an implementation summary`.
4. Report to the user: the branch, the commit list (`git log --oneline main..HEAD`), the test results, the deviations
   and open questions. **Don't merge, push or open a PR** unless asked; suggest the `review-page` skill if they want
   an annotated diff of the branch.

## Ground rules

- Steps run strictly one after another; each subagent starts from the previous step's commit.
- The plan is the spec. When the code shows the plan is wrong, the user decides, not the subagent and not you alone.
- Never commit a step whose tests fail, unless the failure is in the baseline (say so in the commit body).
- Only the orchestrator edits the plan file.
