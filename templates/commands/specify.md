---
description: Create or update the feature specification from a natural language feature description.
handoffs:
  - label: Build Technical Plan
    agent: speckit.plan
    prompt: Create a plan for the spec. I am building with...
  - label: Clarify Spec Requirements
    agent: speckit.clarify
    prompt: Clarify specification requirements
    send: true
  - label: Review Spec With Fresh Context
    agent: speckit.review
    prompt: Review the spec with a fresh-context reader
    send: true
scripts:
  sh: scripts/bash/create-new-feature.sh --json
  ps: scripts/powershell/create-new-feature.ps1 -Json
  py: scripts/python/create_new_feature.py --json
---

**Stop after this command.** Do not start another Spec Kit command, also not one that this command suggests. Name the next command, and wait for the user to type it. The mandatory hooks of this command still run.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Pre-Execution Checks

**Check the roadmap entry first**: When the input names a roadmap and an entry, run Outline step 3 now, before any hook. If a check stops the command, run no hook and change nothing. Otherwise, give each hook the step 3 feature description as its input, not the roadmap path and entry ID.

**Check for extension hooks (before specification)**:
- Check if `.specify/extensions.yml` exists in the project root.
- If it exists, read it and look for entries under the `hooks.before_specify` key
- If the YAML cannot be parsed or is invalid, do not skip silently: tell the user that `.specify/extensions.yml` could not be read (include the parser error) and that no hooks were checked, including any mandatory (`optional: false`) hooks registered there, then continue normally
- Filter out hooks where `enabled` is explicitly `false`. Treat hooks without an `enabled` field as enabled by default.
- For each remaining hook, do **not** attempt to interpret or evaluate hook `condition` expressions:
  - If the hook has no `condition` field, or it is null/empty, treat the hook as executable
  - If the hook defines a non-empty `condition`, skip the hook and leave condition evaluation to the HookExecutor implementation
- For each executable hook, output the following based on its `optional` flag:
  - **Optional hook** (`optional: true`):
    ```
    ## Extension Hooks

    **Optional Pre-Hook**: {extension}
    Command: `/{command}`
    Description: {description}

    Prompt: {prompt}
    To execute: `/{command}`
    ```
  - **Mandatory hook** (`optional: false`):
    ```
    ## Extension Hooks

    **Automatic Pre-Hook**: {extension}
    Executing: `/{command}`
    EXECUTE_COMMAND: {command}

    Wait for the result of the hook command before proceeding to the Outline.
    ```
    After emitting the block above you MUST actually invoke the hook and wait for it to finish before continuing. Run it the same way you would run the command yourself in this agent/session (the invocation may differ from the literal `{command}` id shown above, e.g. a skills-mode agent runs it as `/skill:speckit-...` or `$speckit-...`). Emitting the block alone does not run the hook.
- If no hooks are registered or `.specify/extensions.yml` does not exist, skip silently

## Outline

The text the user typed after `__SPECKIT_COMMAND_SPECIFY__` in the triggering message **is** the feature description. Assume you always have it available in this conversation even if `{ARGS}` appears literally below. Do not ask the user to repeat it unless they provided an empty command.

Given that feature description, do this:

1. **Generate a concise short name** (2-4 words) for the feature:
   - Analyze the feature description and extract the most meaningful keywords
   - Create a 2-4 word short name that captures the essence of the feature
   - Use action-noun format when possible (e.g., "add-user-auth", "fix-payment-bug")
   - Preserve technical terms and acronyms (OAuth2, API, JWT, etc.)
   - Keep it concise but descriptive enough to understand the feature at a glance
   - Examples:
     - "I want to add user authentication" → "user-auth"
     - "Implement OAuth2 integration for the API" → "oauth2-api-integration"
     - "Create a dashboard for analytics" → "analytics-dashboard"
     - "Fix payment processing timeout bug" → "fix-payment-timeout"

2. **Branch creation** (optional, via hook):

   If a `before_specify` hook ran successfully in the Pre-Execution Checks above, it will have created/switched to a git branch and output JSON containing `BRANCH_NAME` and `FEATURE_NUM`. Note these values for reference, but the branch name does **not** dictate the spec directory name.

   If the user explicitly provided `GIT_BRANCH_NAME`, pass it through to the hook so the branch script uses the exact value as the branch name (bypassing all prefix/suffix generation).

3. **Roadmap entry** (only when the input names a roadmap and an entry):

   This step runs when the input names a roadmap file and an entry ID, for example `specs/billing-portal/roadmap.md R2` or `Parent roadmap: specs/billing-portal/roadmap.md → R2`. Otherwise, skip this step.
   - The roadmap path must have the form `specs/<name>/roadmap.md` in the workspace, with no `..`. `<name>` must not start with `.` and must have no whitespace. The `<name>` folder must not be a symlink. The file must be a regular file and not a symlink. If any of these checks fails, stop and create no feature directory. When the roadmap file does not exist, also tell the user to create it with `__SPECKIT_COMMAND_ROADMAP__`.
   - Find the table row with that `ID`. If the row is missing, stop, create no feature directory, and list the IDs that exist.
   - Remove every `*` and backtick at both ends of the `Sub-spec` cell. If the cell is then not `—`, `–`, `-`, or empty, stop, create no feature directory, and name the existing sub-spec.
   - If a `SPECIFY_FEATURE_DIRECTORY` override names a folder outside the workspace `specs/` folder, stop, create no feature directory, and name the override. The roadmap can link only a feature inside `specs/`.
   - Remove every `*` and backtick at both ends of the `Waits on` cell when the row has one. If the cell is then not `—`, `–`, `-`, or empty, warn that the entry waits on that value and name it. Then continue. The spec can be written while the entry waits.
   - Read the `## Context` section of the roadmap, when it has one. The section starts at the first line outside fenced code blocks that is `## Context`. It ends before the next level 1 or level 2 heading outside fenced code blocks (a line that starts with `#` or `##` and a space), or at the end of the file. When the roadmap has no `## Context`, continue with the row alone and give no warning.
   - Use `<Intent>. Scope boundary: <Scope boundary>` from the row as the feature description, with one period after the intent. If the user also gave text, add it. The scope boundary limits the spec.
   - Use this description as the feature description for the rest of this command. Make the step 1 short name again from this description, not from the roadmap path.
   - Remember the roadmap path, the entry ID, and the `## Context` section for step 8.

4. **Create the spec feature directory**:

   Specs live under the workspace's `specs/` directory unless the user explicitly provides `SPECIFY_FEATURE_DIRECTORY`.

   **If the user explicitly provided `SPECIFY_FEATURE_DIRECTORY`** (the only manual path):
   - Resolve it against the workspace. Preserve absolute local-mode overrides. External overrides must stay inside the workspace.
   - Validate the feature path through the installed common helper listed below before writing files.
     For that invocation only, set `SPECIFY_FEATURE_NO_PERSIST=1`.
     Use the helper's resolved feature path. Stop if workspace or path validation fails.
   - Run the workspace's resolve-template helper from the code repository root, in the selected script language from `.specify/init-options.json`, and parse `TEMPLATE_CONTENT` as the active `spec-template`:
     - Bash: `.specify/scripts/bash/resolve-template.sh spec-template --json`
     - PowerShell: `.specify/scripts/powershell/resolve-template.ps1 spec-template -Json`
     - Python: `.specify/scripts/python/resolve_template.py spec-template --json`

     The shared resolver composes project overrides, preset layers, and extension layers over the core template, including `append`, `prepend`, and `wrap` strategies. If it fails, stop and report the resolution error; do not continue with only one contributing template layer.
   - Create the `SPECIFY_FEATURE_DIRECTORY` directory if it does not exist
   - Write `TEMPLATE_CONTENT` to `SPECIFY_FEATURE_DIRECTORY/spec.md` as the starting point. Do not copy a template file from disk instead: when a preset composes `spec-template`, no single file holds the full template.
   - Set `SPEC_FILE` to `SPECIFY_FEATURE_DIRECTORY/spec.md`
   - Read `feature_selection` from the workspace's `.specify/init-options.json`. Its default is `context`.
     In `context` mode, keep the saved feature selection unchanged.
     Carry the new feature path in conversation context for the next command.
     In `automatic` mode, persist the selection through the installed common helper.
     Set `SPECIFY_FEATURE_DIRECTORY` to the absolute feature directory for that invocation only.
     Keep the code repository as the working directory.
     Use the selected script language from `.specify/init-options.json`:
     - Bash: source the workspace's `.specify/scripts/bash/common.sh`, then call `get_feature_paths`.
     - PowerShell: dot-source the workspace's `.specify/scripts/powershell/common.ps1`, then call `Get-FeaturePathsEnv`.
     - Python: load the workspace's `.specify/scripts/python/common.py`, then call `get_feature_paths()`.
     If persistence is enabled, verify `specify project info --json` reports the new feature.
     Otherwise, verify the saved feature selection remains unchanged.

   **Otherwise, create the feature with the helper script**:
   - Run `{SCRIPT}` once from the code repository root. Add the short name from step 1 and the feature description: `--short-name <name> "<description>"` (PowerShell: `-ShortName <name> "<description>"`).
   - Add `--timestamp` (PowerShell: `-Timestamp`) or `--number N` (PowerShell: `-Number N`) only when the user asked for one. Do not compute a number yourself.
   - For single quotes in args like "I'm Groot", use escape syntax: e.g 'I'\''m Groot' (or double-quote if possible: "I'm Groot").
   - Parse `SPEC_FILE` and `FEATURE_NUM` from the JSON output. Set `SPECIFY_FEATURE_DIRECTORY` to the directory that contains `SPEC_FILE`.
   - The helper picks the prefix from the project numbering mode, reserves the directory, copies the resolved `spec-template`, and applies the `feature_selection` rule. In `context` mode, carry the new feature path in conversation context for the next command.
   - If the helper fails, stop and report its error. Do not create the directory yourself.

   **IMPORTANT**:
   - You must only create one feature per `__SPECKIT_COMMAND_SPECIFY__` invocation
   - The spec directory name and the git branch name are independent — they may be the same but that is the user's choice
   - The spec directory and file are always created by this command, never by the hook

5. Use the composed `spec-template` to understand required sections: `TEMPLATE_CONTENT` on the manual path, or the new `SPEC_FILE` that the helper wrote.

6. **IF EXISTS**: Load `/memory/constitution.md` for project principles and governance constraints.

7. Follow this execution flow:
    1. Parse user description from arguments
       If empty: ERROR "No feature description provided"
    2. Extract key concepts from description
       Identify: actors, actions, data, constraints
       Check the other features for the same concepts:
       - Run `specify feature list --json`. Skip this feature and each feature with stage `no-spec` or `unreadable`. If the command fails, warn and continue without this check.
       - Search the `spec.md` of each other feature for these concepts: entities, states, commands, files, and terms. Read only the requirements that match.
       - Use the name that the other spec uses for the same concept.
       - When this feature changes a requirement of another feature, write the change in words in the new requirement, for example "changes `specs/003-export` FR-004". `__SPECKIT_COMMAND_AUDIT__` uses this statement to decide which requirement is current.
       - When this feature conflicts with a requirement of another feature and the description does not say that it changes it, add a conflict marker: `[NEEDS CLARIFICATION: conflicts with <feature folder> <ID>: <question>]`. The conditions and the limit of step 7.3 do not apply to conflict markers.
    3. For unclear aspects:
       - Make informed guesses based on context and industry standards
       - Only mark with [NEEDS CLARIFICATION: specific question] if:
         - The choice significantly impacts feature scope or user experience
         - Multiple reasonable interpretations exist with different implications
         - No reasonable default exists
       - **LIMIT: Maximum 3 [NEEDS CLARIFICATION] markers total**
       - Prioritize clarifications by impact: scope > security/privacy > user experience > technical details
    4. Fill User Scenarios & Testing section
       If no clear user flow: ERROR "Cannot determine user scenarios"
    5. Generate Functional Requirements
       Each requirement must be testable
       Use reasonable defaults for unspecified details (document assumptions in Assumptions section)
    6. Define Success Criteria
       Create measurable, technology-agnostic outcomes
       Include both quantitative metrics (time, performance, volume) and qualitative measures (user satisfaction, task completion)
       Each criterion must be verifiable without implementation details
    7. Identify Key Entities (if data involved)
    8. Return: SUCCESS (spec ready for planning)

8. Write the specification to SPEC_FILE using the template structure, replacing placeholders with concrete details derived from the feature description (arguments) while preserving section order and headings.
   Fill **Feature Branch** with the output of `git branch --show-current` run in the code repository. If it prints nothing, write `none`. Never use the feature directory name or `FEATURE_NAME` as the branch.
   If step 3 ran:
   - Write the **Input** line in the back-reference form: ``**Input**: Parent roadmap: `specs/<name>/roadmap.md` → entry **<ID>**. <feature description>``.
   - When step 3 found a `## Context` section, write a `## Roadmap Context` section directly before `## User Scenarios & Testing`. The first line under the heading is ``Copied from `specs/<name>/roadmap.md`, section `## Context`.``. After it, copy the lines below the `## Context` heading with no change. Keep its `###` headings. The quality checks of step 9 do not apply to this section, and step 9 never edits it.
   - After the spec is written, set two cells in the entry row of the roadmap: `Sub-spec` to the workspace-relative feature directory (for example `specs/012-billing-payment-methods`) and `Status` to `in-progress`. Do not realign, reorder, or rewrite any other cell or line of the roadmap. Never change the `Waits on` cell, the `## Context` section, or `specs/<name>/brief.md`.

9. **Specification Quality Validation**: After writing the initial spec, validate it against quality criteria:

   a. **Create Spec Quality Checklist**: Generate a checklist file at `SPECIFY_FEATURE_DIRECTORY/checklists/requirements.md` using the checklist template structure with these validation items:

      ```markdown
      # Specification Quality Checklist: [FEATURE NAME]

      **Purpose**: Validate specification completeness and quality before proceeding to planning
      **Created**: [DATE]
      **Feature**: [Link to spec.md]

      ## Content Quality

      - [ ] No implementation details (languages, frameworks, APIs)
      - [ ] Focused on user value and business needs
      - [ ] Written for non-technical stakeholders
      - [ ] All mandatory sections completed

      ## Requirement Completeness

      - [ ] No [NEEDS CLARIFICATION] markers remain
      - [ ] Requirements are testable and unambiguous
      - [ ] Success criteria are measurable
      - [ ] Success criteria are technology-agnostic (no implementation details)
      - [ ] All acceptance scenarios are defined
      - [ ] Edge cases are identified
      - [ ] Scope is clearly bounded
      - [ ] Dependencies and assumptions identified

      ## Feature Readiness

      - [ ] All functional requirements have clear acceptance criteria
      - [ ] User scenarios cover primary flows
      - [ ] Feature meets measurable outcomes defined in Success Criteria
      - [ ] No implementation details leak into specification

      ## Notes

      - Items marked incomplete require spec updates before `__SPECKIT_COMMAND_CLARIFY__` or `__SPECKIT_COMMAND_PLAN__`
      ```

   b. **Run Validation Check**: Review the spec against each checklist item:
      - For each item, determine if it passes or fails
      - Document specific issues found (quote relevant spec sections)

   c. **Handle Validation Results**:

      - **If all items pass**: Mark checklist complete and proceed to the Mandatory Post-Execution Hooks section

      - **If items fail (excluding [NEEDS CLARIFICATION])**:
        1. List the failing items and specific issues
        2. Update the spec to address each issue
        3. Re-run validation until all items pass (max 3 iterations)
        4. If still failing after 3 iterations, document remaining issues in checklist notes and warn user

      - **If [NEEDS CLARIFICATION] markers remain**:
        1. Extract all [NEEDS CLARIFICATION: ...] markers from the spec
        2. **LIMIT CHECK**: If more than 3 markers exist, keep only the 3 most critical (by scope/security/UX impact) and make informed guesses for the rest. Conflict markers from step 7.2 are outside this limit and the question limit below. Ask about each conflict marker, and never guess its answer.
        3. For each clarification needed (max 3), present options to user in this format:

           ```markdown
           ## Question [N]: [Topic]

           **Context**: [Quote relevant spec section]

           **What we need to know**: [Specific question from NEEDS CLARIFICATION marker]

           **Suggested Answers**:

           | Option | Answer | Implications |
           |--------|--------|--------------|
           | A      | [First suggested answer] | [What this means for the feature] |
           | B      | [Second suggested answer] | [What this means for the feature] |
           | C      | [Third suggested answer] | [What this means for the feature] |
           | Custom | Provide your own answer | [Explain how to provide custom input] |

           **Your choice**: _[Wait for user response]_
           ```

        4. **CRITICAL - Table Formatting**: Ensure markdown tables are properly formatted:
           - Use consistent spacing with pipes aligned
           - Each cell should have spaces around content: `| Content |` not `|Content|`
           - Header separator must have at least 3 dashes: `|--------|`
           - Test that the table renders correctly in markdown preview
        5. Number questions sequentially (Q1, Q2, Q3 - max 3 total)
        6. Present all questions together before waiting for responses
        7. Wait for user to respond with their choices for all questions (e.g., "Q1: A, Q2: Custom - [details], Q3: B")
        8. Update the spec by replacing each [NEEDS CLARIFICATION] marker with the user's selected or provided answer
        9. Re-run validation after all clarifications are resolved

   d. **Update Checklist**: After each validation iteration, update the checklist file with current pass/fail status

## Mandatory Post-Execution Hooks

**You MUST complete this section before reporting completion to the user.**

Check if `.specify/extensions.yml` exists in the project root.
- If it does not exist, or no hooks are registered under `hooks.after_specify`, skip to the Completion Report.
- If it exists, read it and look for entries under the `hooks.after_specify` key.
- If the YAML cannot be parsed or is invalid, do not skip silently: tell the user that `.specify/extensions.yml` could not be read (include the parser error) and that no hooks were checked, including any mandatory (`optional: false`) hooks registered there, then continue to the Completion Report.
- Filter out hooks where `enabled` is explicitly `false`. Treat hooks without an `enabled` field as enabled by default.
- For each remaining hook, do **not** attempt to interpret or evaluate hook `condition` expressions:
  - If the hook has no `condition` field, or it is null/empty, treat the hook as executable
  - If the hook defines a non-empty `condition`, skip the hook and leave condition evaluation to the HookExecutor implementation
- For each executable hook, output the following based on its `optional` flag:
  - **Mandatory hook** (`optional: false`) — **You MUST emit `EXECUTE_COMMAND:` for each mandatory hook**:
    ```
    ## Extension Hooks

    **Automatic Hook**: {extension}
    Executing: `/{command}`
    EXECUTE_COMMAND: {command}
    ```
    After emitting the block above you MUST actually invoke the hook and wait for it to finish before continuing. Run it the same way you would run the command yourself in this agent/session (the invocation may differ from the literal `{command}` id shown above, e.g. a skills-mode agent runs it as `/skill:speckit-...` or `$speckit-...`). Emitting the block alone does not run the hook.
  - **Optional hook** (`optional: true`):
    ```
    ## Extension Hooks

    **Optional Hook**: {extension}
    Command: `/{command}`
    Description: {description}

    Prompt: {prompt}
    To execute: `/{command}`
    ```

## Completion Report

Report completion to the user with:
- `SPECIFY_FEATURE_DIRECTORY` — the feature directory path
- `SPEC_FILE` — the spec file path
- Checklist results summary
- When step 3 ran: the roadmap path, the entry ID, the two roadmap cells that step 8 wrote, whether the spec got a `## Roadmap Context` section, and the `Waits on` value when step 3 warned about it
- Readiness for the next phase (`__SPECKIT_COMMAND_CLARIFY__` or `__SPECKIT_COMMAND_PLAN__`)

**NOTE:** Branch creation is handled by the `before_specify` hook (git extension). Spec directory and file creation are always handled by this core command.

## Quick Guidelines

- Focus on **WHAT** users need and **WHY**.
- Avoid HOW to implement (no tech stack, APIs, code structure).
- Written for business stakeholders, not developers.
- DO NOT create any checklists that are embedded in the spec. That will be a separate command.

### Section Requirements

- **Mandatory sections**: Must be completed for every feature
- **Optional sections**: Include only when relevant to the feature
- When a section doesn't apply, remove it entirely (don't leave as "N/A")

### For AI Generation

When creating this spec from a user prompt:

1. **Make informed guesses**: Use context, industry standards, and common patterns to fill gaps
2. **Document assumptions**: Record reasonable defaults in the Assumptions section
3. **Limit clarifications**: Maximum 3 [NEEDS CLARIFICATION] markers - use only for critical decisions that:
   - Significantly impact feature scope or user experience
   - Have multiple reasonable interpretations with different implications
   - Lack any reasonable default
4. **Prioritize clarifications**: scope > security/privacy > user experience > technical details
5. **Think like a tester**: Every vague requirement should fail the "testable and unambiguous" checklist item
6. **Common areas needing clarification** (only if no reasonable default exists):
   - Feature scope and boundaries (include/exclude specific use cases)
   - User types and permissions (if multiple conflicting interpretations possible)
   - Security/compliance requirements (when legally/financially significant)

**Examples of reasonable defaults** (don't ask about these):

- Data retention: Industry-standard practices for the domain
- Performance targets: Standard web/mobile app expectations unless specified
- Error handling: User-friendly messages with appropriate fallbacks
- Authentication method: Standard session-based or OAuth2 for web apps
- Integration patterns: Use project-appropriate patterns (REST/GraphQL for web services, function calls for libraries, CLI args for tools, etc.)

### Success Criteria Guidelines

Success criteria must be:

1. **Measurable**: Include specific metrics (time, percentage, count, rate)
2. **Technology-agnostic**: No mention of frameworks, languages, databases, or tools
3. **User-focused**: Describe outcomes from user/business perspective, not system internals
4. **Verifiable**: Can be tested/validated without knowing implementation details

**Good examples**:

- "Users can complete checkout in under 3 minutes"
- "System supports 10,000 concurrent users"
- "95% of searches return results in under 1 second"
- "Task completion rate improves by 40%"

**Bad examples** (implementation-focused):

- "API response time is under 200ms" (too technical, use "Users see results instantly")
- "Database can handle 1000 TPS" (implementation detail, use user-facing metric)
- "React components render efficiently" (framework-specific)
- "Redis cache hit rate above 80%" (technology-specific)

## Done When

- [ ] Specification written to `SPEC_FILE` and validated against quality checklist
- [ ] Extension hooks dispatched or skipped according to the rules in Mandatory Post-Execution Hooks above
- [ ] Completion reported to user with feature directory, spec file path, and checklist results
