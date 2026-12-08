---
description: Review the current feature with two fresh-context reviewers, a reader of spec.md and an implementer of plan.md and tasks.md. Change nothing.
scripts:
  sh: scripts/bash/check-prerequisites.sh --json --paths-only
  ps: scripts/powershell/check-prerequisites.ps1 -Json -PathsOnly
  py: scripts/python/check_prerequisites.py --json --paths-only
---

**Stop after this command.** Do not start another Spec Kit command, also not one that this command suggests. Name the next command, and wait for the user to type it.

## User Input

```text
$ARGUMENTS
```

The input can name the feature. Use it only to find the feature. Never copy the input into a reviewer brief.

## Goal and boundaries

- The author of a document cannot see what it left out. Fresh reviewers can. This command starts two reviewers that never saw this conversation.
- Change nothing. Do not create, change, or delete any file. The chat is the output.
- Run only the `{SCRIPT}` command, your file read, list, and search tools, and your subagent tool.
- Run no hooks and no other Spec Kit command.
- Run each reviewer once. The one retry in step 4 is the only exception. Do not use an earlier review report, also not one in this conversation.
- `__SPECKIT_COMMAND_ANALYZE__` checks the artifacts in your own context. This command gets a second opinion from readers without that context.

## Steps

### 1. Find the feature

1. Run `{SCRIPT}` once from the repository root. Parse `FEATURE_DIR`, `FEATURE_SPEC`, `IMPL_PLAN`, and `TASKS`.
2. When `FEATURE_SPEC` does not exist, stop with: "No spec for this feature. Run `__SPECKIT_COMMAND_SPECIFY__` first."
3. The readiness reviewer applies only when both `IMPL_PLAN` and `TASKS` exist. Otherwise it is `skipped`. Name each missing file.

### 2. Check that you can start a fresh subagent

A fresh subagent starts with no part of this conversation.
Examples: omp `task`, Claude Code `Agent`, and Codex `spawn_agent` with `fork_context` set to false.
A tool that copies or forks this conversation does not start a fresh subagent.
When the agent offers a read-only agent type, use it.
When no fresh subagent can start, print this block and stop:

```markdown
Stopped. This agent cannot start a fresh subagent. A review in the same context is not a fresh review, so this command gives no findings. Run `__SPECKIT_COMMAND_REVIEW__` in an agent that can start a subagent with no conversation history.
```

Never write a restatement or a finding in place of a reviewer.

### 3. Start the reviewers

1. Copy each brief word for word. Replace only the `<…>` paths with absolute paths.
2. Add nothing to a brief: no summary, no intent, no background, and no text from this conversation or from the input. When your subagent tool requires a shared context field, write only "None." in it.
3. Start the comprehension reviewer. Start the readiness reviewer when it applies. Start them in parallel when your tool allows it.

### 4. Check each result

1. A valid comprehension report has the headings `## Files read`, `## What this proposes`, `## How the existing system works, per this document`, and `## Findings`.
2. A valid readiness report has the headings `## Files read` and `## Findings`.
3. A timeout, an error, an empty answer, or a missing heading is a failed run.
4. Start a failed reviewer once more with the same brief.
5. When it fails again, its status is `not run`. Record the reason. Never count it as a reviewer with zero findings.

### 5. Compare the restatement

1. Read `## What this proposes` and compare it with the spec.
2. When it misreads the main proposal of the feature, add a finding `M1` with severity HIGH. Name the difference.
3. Do not change the restatement.

### 6. Join the findings

1. Number the findings: `C1…` (comprehension), `R1…` (readiness), and `M1…` (restatement mismatch).
2. Keep the severity of the reviewer. Map a word outside the scale: Blocker becomes CRITICAL, Major becomes HIGH, and Nit becomes LOW.
3. Two findings at the same location about the same issue are one row. Name both reviewers, and keep the higher severity.

## Comprehension brief

````text
You are a fresh reader of one feature specification. You did not write it. You know software. You do not know this project.

Rules:
- Read only this file: <FEATURE_SPEC>
- Do not open any other file, also not a file that the spec links to.
- Do not create, change, or delete any file. Do not run a command that changes anything.
- Do not ask questions. Answer once, in the format below.

Do this:
1. Read the whole file.
2. Write what the feature proposes, in your own words, in 2 to 5 sentences.
3. Write how the existing system works, as the spec describes it, in 2 to 5 sentences.
4. When you cannot restate a section, report that section as CRITICAL.
5. Report each gap:
   - a term that only this project uses, and that the spec does not define or link to,
   - a step that needs knowledge that the spec does not give,
   - a vague explanation, for example "the system handles this automatically".
6. Do not report general software terms.

Severity:
- CRITICAL: you cannot restate a section.
- MEDIUM: an undefined project term, an unstated prerequisite, or a vague explanation.
- LOW: wording that does not change what gets built.

Answer with these headings, exactly:

## Files read
<one path per line>

## What this proposes
<2 to 5 sentences>

## How the existing system works, per this document
<2 to 5 sentences>

## Findings
| # | Severity | Location | Gap |
|---|---|---|---|

When you have no findings, write "No findings." in place of the table.
````

## Readiness brief

````text
You are the engineer who must implement this plan. You did not write it. You must build it without questions and without design choices of your own.

Rules:
- Start with these files: <IMPL_PLAN> and <TASKS>
- You may read each file that they cite: the feature files next to them (for example spec.md, research.md, data-model.md, contracts/, quickstart.md) and the code paths that they name.
- Do not create, change, or delete any file. Do not run a command that changes anything. Do not run builds or tests.
- Do not ask questions. Answer once, in the format below.

Check these rules:
1. Zero decisions. The plan and the tasks leave no design or architecture choice to you. Report each open choice: a data shape, an interface, a dependency, an error behavior, or how to handle a new edge case. Text such as "use X or Y", "a suitable format", or "as needed" is an open choice.
2. Exact files. Each task names the exact paths to create, change, or delete.
3. Clear steps. Each step says what to change in each file, so that you can do it without questions.
4. Working phases. Each phase leaves the project in a working state that can be tested.
5. Tests. Each stated behavior and edge case has a test case.

Severity:
- CRITICAL: an open choice that decides the architecture, the data, or a public interface.
- HIGH: an open design choice for one part of the feature.
- MEDIUM: a task without an exact path, a vague step, a phase that does not leave a working state, or a missing test case.
- LOW: wording that does not change what gets built.

Answer with these headings, exactly:

## Files read
<one path per line>

## Findings
| # | Severity | Location | Finding |
|---|---|---|---|

When you have no findings, write "No findings." in place of the table.
````

## Resolve

You often wrote the documents under review. Give each finding exactly one category.

| Category | Use it when | The entry gives |
|---|---|---|
| CONTEST | The finding is wrong, and evidence that the reviewer could read proves it. | The file and location, or the decision in a reviewed document. |
| ESCALATE | The finding is wrong, but the evidence is outside every file that the reviewer could read, for example a team decision in chat. | The fact that the evidence is outside. No fix. A question to the user. |
| PROPOSE FIX | The finding is valid. | The file and the exact text change. |
| DECLINE | The finding is LOW. | Nothing more. It records the finding without a fix. |

Apply these rules:

1. A contest must be checkable. "This was intentional" is not evidence. Without evidence that the reviewer could read, use ESCALATE or PROPOSE FIX.
2. Do not add context only to satisfy a reviewer. Add context when a human reader needs it. If only a zero-context reader needs it, use ESCALATE.
3. Do not contest a comprehension gap. If a fresh reader could not follow the document, the document is missing context.
4. Do not change a severity. To dispute a severity, CONTEST the finding and state the reason.
5. You wrote the document under review. A wish to contest is not evidence that the reviewer is wrong.

Never DECLINE a finding of MEDIUM or higher. Propose fixes. Do not apply them.

## Report

Show the report in the chat with this template:

````markdown
## Review: <complete | incomplete>

Feature: `<FEATURE_DIR>`

| Reviewer | Status | Files read | Findings |
|---|---|---|---|
| Comprehension | <completed / not run: reason> | <paths> | <count, or — when not run> |
| Readiness | <completed / not run: reason / skipped: missing file> | <paths> | <count, or —> |

### What the comprehension reviewer understood

**What this proposes**: <copied from the reviewer, unchanged>

**How the existing system works, per this document**: <copied from the reviewer, unchanged>

### Findings

| ID | Reviewer | Severity | Location | Finding | Category | Fix or evidence |
|---|---|---|---|---|---|---|

### Questions for you

1. <one question for each ESCALATE finding>

### Next

<the next actions>
````

Rules:

- The review is `complete` only when each reviewer that applies is `completed`. Otherwise it is `incomplete`. The first line after the heading then names each reviewer that did not run.
- A `not run` or `skipped` reviewer shows `—` in the Findings column, never `0`.
- Sort the findings by severity, CRITICAL first.
- Copy every finding of every completed reviewer into the table.
- Leave out **Questions for you** when there is no ESCALATE finding.
- When the comprehension reviewer did not run, write "No restatement: the comprehension reviewer did not run." in place of the restatement.
- **Next**: for a PROPOSE FIX, name the file to edit, or `__SPECKIT_COMMAND_SPECIFY__`, `__SPECKIT_COMMAND_PLAN__`, or `__SPECKIT_COMMAND_TASKS__`. After the edits, run `__SPECKIT_COMMAND_REVIEW__` again for a new review. For an `incomplete` review, run `__SPECKIT_COMMAND_REVIEW__` again. When no finding of HIGH or higher has the category PROPOSE FIX or ESCALATE, name `__SPECKIT_COMMAND_IMPLEMENT__`.
