---
name: pre-merge-review
description: Review a pull request with Sonnet subagents before it is merged, for correctness, for business rules that fast model tests can check, and for code that must stay the same as other code. Use before each merge in Home Keeper and the repositories around it, and when asked to review a pull request.
---

# Review before a merge

Each pull request gets this review before its merge: in Home Keeper, in each companion (Library,
Media, Car Keeper, Battery Notes, Bambu Lab) and in the other repositories of the maintainer, such
as the scanner, Pawsistant, Signal Lights and the template. The reviewers are Sonnet subagents.
They read and report. They change no file in the repository and post nothing on GitHub.

## Steps

1. Check out the head of the pull request in a worktree of its own.
2. Start the reviewers. 1 reviewer does all 3 topics for a small pull request. A pull request with
   more than about 2,000 changed lines of code gets 1 reviewer for each topic. A dependency update
   gets 1 reviewer, for correctness only.
3. Give each reviewer the topics below, the files with the most risk, and the other repositories
   that can have the same code.
4. Check each finding: read the code or run the proof. Drop a wrong one.
5. The builder corrects each finding in the same pull request, with a test that fails without the
   correction. Nothing waits for a later pull request. After a change of the logic, a reviewer
   reads that change. The exceptions are in "A finding" below.
6. Put the findings and their result in the PR body, section "Review before the merge".
7. Write the SHA of the reviewed head in the PR body. If the head is different at the merge, a
   reviewer first reads the new commits.
8. This review gives no approval. The merge needs green checks, no open finding (but for the
   exceptions below), and the approval of the maintainer: for 1 pull request, or as a standing
   order. Ask the maintainer for the merge only when the corrections are in, read and green.

## Topics

1. **Correctness.** Find inputs or states that give a wrong result, lost data, a crash, a leak of
   private data or a missing permission check. Look at concurrency, cancel, restart, reload,
   unload, empty and very large input, time zones and old stored data.
2. **Shift left.** Each business rule is in the pure core, where a fast test finds a break of it.
   - Name each rule in the Home Assistant layer or the frontend that could be pure.
   - Each state machine has a model test, in Python (Hypothesis stateful) and in the frontend
     ([testing.md](../../../.amazonq/rules/testing.md#property-based-tests)). It runs the real
     transition functions against a simple model. Name the exact transition, event or rule that is
     missing.
   - Find tests that cannot fail, and rules that always hold but have no property test.
   - Make 3 to 5 small breaks of the most important rules in a copy. Report each break that no test
     finds.
3. **Duplication.** Find code that must stay the same as other code, in the same repository or in
   another one, so that a fix in only 1 place is a bug.
   - Name the function to use, or the place for the shared code. Also find tables or lists that
     must agree and have no test for that.
   - The builder moves the code to 1 place. If 2 repositories cannot share it, a test compares the
     copies.
   - Code that only looks the same can stay.

## A finding

Each finding has the topic, the file and line, a concrete example, the proof and the smallest
repair. Report at most 12, the worst first. A topic with no finding says what the reviewer
checked. Style is no finding.

**Each finding is corrected before the merge**: a bug, an important rule with no test that can fail,
and a copy of code that must stay the same.

- **Exception.** A finding can stay open only if both are true: it is an extreme case that probably
  never happens, and its repair makes the code much more complex. The PR body names the case and the
  reason. Lost data, a wrong permission and a leak are never an exception.
- **A bug in code that the pull request does not touch** is corrected too: in the same pull request
  if the repair is small, else at once in a separate pull request.
