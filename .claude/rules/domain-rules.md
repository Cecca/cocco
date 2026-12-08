---
paths:
  - "cocco/repository/**"
  - "cocco/web/challenges.py"
  - "cocco/web/challenge_editor.py"
  - "cocco/web/courses.py"
  - "cocco/web/testcases.py"
  - "cocco/model.py"
  - "cocco/judge.py"
  - "cocco/transfer.py"
  - "cocco/templates/**"
---

# Domain rules

Moved from `CLAUDE.md`'s *Conventions*: ordering, test cases, regrading, deletion, archiving, visibility, blocks, scores.

- **`challenge.position` orders, `number` numbers.** Order is `position, id` everywhere. The printed "Challenge 03" is `number`, the rank `_challenge_number()` computes, because reorders leave gaps. `reorder_challenges` renumbers the whole course densely rather than swapping (like `swap_testcase_order` does), because `position` defaults to 0 and swapping two zeroes moves nothing.
- **The number on a challenge card comes off the row, never `loop.index`.** `_course_challenges` computes `number` over the whole course *before* `_listed_challenges` drops hidden ones, so a student's filtered list prints the same numbers staff see.
- **A test case that has graded something is never deleted, only retired** (`is_active` cleared; row, files and outcomes stay). `delete_testcase` refuses via `count_testcase_outcomes`, with the `testoutcome.testcase_id` FK as backstop. `is_active` is checked in `pull_queued_submission`, `query_challenge`'s samples and `query_sample_testcase`. The editor's `query_challenge_testcases` deliberately doesn't filter it, so a retired case can be reinstated.
- **Regrading is the one place outcomes are deliberately destroyed.** `regrade_challenge` deletes every outcome of the challenge, including those on retired cases, which never come back (the dialog says so), and requeues every submission. Afterwards its test cases are deletable again. `post_regrade` refuses while `count_running_submissions` > 0; that race costs at most one stale score.
- **A submission is destroyed in three places, and every cascade is hand-written.** No FK declares `ON DELETE`, deliberately (`testoutcome.testcase_id` having none is what backstops `delete_testcase`).
  - The challenge and course cascade (below).
  - `delete_reference` and `delete_student_submission` (`lifecycle`) share `_delete_submission_unless_running`: lock the row `FOR UPDATE` (before `testoutcome`, the judge's order), refuse while `running`, delete the outcomes, then the row; there are **no files to unlink** (`submission.source` is a column). A queued row is safe, since `pull_queued_submission` skips locked rows. Neither commits; ownership is the web layer's (`authorize_submission_delete`), the predicate only keeps a reference from going the student way.
  - `delete_challenge` deletes testoutcome by `submission_id`, then by `testcase_id` (both FKs are nullable), then submission, testcase, challenge.
  - `delete_course` calls it per challenge, plus `delete_exercise_session` / `delete_exercise_set`, then enrollments and the course.
  - Files are read **before** (`query_challenge_file_paths`) and unlinked **after** commit, so a failed commit leaves an orphan file, never a dangling row. Directories go through `Storage.delete_directory` (`rmdir`, never `rmtree`).
  - A delete locks with `lock_challenge_submissions` / `lock_course_submissions` (`FOR UPDATE` plus count), because the judge's `run_from_queue` writes outcomes with no `except`, and a mid-run delete fails that job on an FK. Locks go on `submission` before `testoutcome`, the judge's order, so they can't deadlock.
- **"Archived" is one `or` (challenge *or* its course), spelled once**: `_effective_archived_at()`, read by page queries and single-row reads alike; `test_repository.py` checks every reading agrees.
  - Page queries expose it as **`effective_archived_at`**, never `AS archived_at` (a duplicate key in `row_to_json` is last-one-wins), and templates read that.
  - Only the challenge editor's danger zone reads `challenge.archived_at` itself (to explain "its course is archived"). Anywhere else that silently un-archives challenges under archived courses.
  - `query_courses` hides archived courses from the non-enrolled half only; `include_archived` lets administrators find them.
- **"Visible" is `challenge.visible_from`**: NULL = hidden, past = visible, future = opens by itself.
  - Spelled once, `_challenge_visible()`, with a behavioural test in `test_repository.py`. Unlike archiving it does **not** cascade from the course.
  - Enforced in **one** place: `require_challenge_visible`, called from `require_challenge_viewer` and `require_challenge_member`, so routes (including `post_submission`) need no check of their own.
  - Hidden → bare 404; scheduled → `Forbidden` naming the date, matching its teaser card.
  - `insert_challenge` writes NULL, so **new challenges are hidden**: the create page has no visibility, and a challenge is published only from the editor's Publish / Schedule buttons (or `cocco push`).
  - `_course_challenges` exposes **`is_visible`** (never `AS visible`); its callers' `include_hidden` defaults to the student's list.
  - It **is** a `challenge.toml` key (absent = hidden, so a pushed draft stays a draft).
- **A block stops a person, it doesn't retract their work**: queued submissions are graded, and standings and leaderboards keep listing them. Nothing blocked is seeded (a blocked seeded admin would lock out a fresh checkout). **Removing an enrollment draws the same line**: `delete_enrollment` takes one row. Submissions and outcomes stay, because `query_challenge_standings`'s cohort already unions in everyone who submitted. Deleting an attempt is a different thing: a deliberate act by its author or by staff, never a side effect of a block or an unenrollment.
- **Scores are raw, per test case; a submission's score is their sum** (a missing outcome counts 0), shown as a raw number (`render_score`: integers as integers, else ≤2 decimals). Nothing enforces a range or higher-is-better beyond the evaluator's contract.
- **A test passes when it ran (`outcome = success`) and scored > 0**; a zero, negative or missing score is a failure, as is every other verdict. One rule, spelled `_test_passed` in `repository/rules.py`, `outcome_passed` in `cocco/web/challenges.py`, and as `outcome = 'success' AND coalesce(score, 0) > 0` in the `text()` of `query_user_submissions` and `query_challenge_standings`. Presentation only, never stored: `OutcomeEnum.success` still means "ran and was scored", and the judge is untouched. `n_passed` counts passes, not runs.
- **`challenge.score_threshold`** (nullable float, NULL = none) decides who *clears*: `cleared` = graded and (threshold IS NULL OR score >= threshold), spelled once as `_clears_threshold` in `repository/rules.py`. **The judge never learns about thresholds**: it stores scores and `done`; changing the threshold re-sorts the pages with no regrade. *Failed* is only a presentation (graded and not cleared, when a threshold exists), never stored. Badges are green/red/neutral for cleared/failed/no threshold. The editor and staff view warn when there is no threshold; the statement tells students "Reach N points to make the leaderboard".
- **The leaderboard criterion is per challenge**: `challenge.ranking` (`running_time` | `total_score`) drives `query_challenge_leaderboard`, selecting one of `_LEADERBOARD_CRITERIA`'s literal SQL variants by enum, never request text. **Both admit only cleared submissions**; the time board also needs `elapsed_s IS NOT NULL`. Each student appears once, by best attempt: cleared first, then higher score, then (standings) shorter time. Every row carries the metrics plus `n_tests`.
- **A hidden test case gives away nothing but its verdict.** `visible_outcomes` in `cocco/web/challenges.py` blanks `message`, `stdout`, `stderr` unless the case is a sample or the viewer is staff: stdout/stderr can echo the hidden input, and `message` comes from an evaluator that read the hidden input and expected output (`diff.py` prints the expected output). Verdict, score and resource usage are always shown, and compiler output is exempt. Redact in that function, not templates, so it stays unit-testable.
- **A reference solution is a submission with `reference_label` set** (teacher's, from the editor card; `reference_visibility` is `hidden` | `results` | `source`, NULL for students).
  - **File names are unique per challenge and safe** (`safe_filename(name) == name`): the web Add checks both in Python, `submission_reference_filename` backs the uniqueness, and the migration's SQL check is the only SQL spelling of the safe-name test.
  - **Every student-facing read of `submission` filters it out**: `_is_student_submission()` in Core, `submission.reference_label IS NULL` in `text()` (the pattern of `_clears_threshold`). A new reader of `submission` that forgets it turns the teacher into a student; `test_repository.py` has one test per query to copy.
  - **The judge doesn't know**, like archived and hidden: `pull_queued_submission` and `SubmissionRunData` are untouched. `regrade_challenge`, `count_running_submissions` and the deletion cascade cover references on purpose; nothing requeues one on a test-case change (the card's **stale** badge says so).
  - **Its outcomes count**: `count_testcase_outcomes` sees them, so `delete_testcase` refuses until the reference is deleted. `delete_reference` (`lifecycle`, via `_delete_submission_unless_running`) locks first and refuses while `running`.
  - **Leaderboard**: references are interleaved with `rank` NULL after the `LIMIT`, so they take no rank or top-10 slot; a slow one still lists after the board. Same gate as students (`_LEADERBOARD_CRITERIA`'s qualifier); a tie goes to the student. `hidden` ones show only with `include_hidden_references` (staff). Staff standings list every reference, graded or not.
