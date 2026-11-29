---
description: Review the current diff against the task requirement, with a plain review first
---
Review the current workspace changes against the task requirement.

1. Run `aqp-memory diff-view` (or `git diff HEAD`) to read the changed lines without the comments that the change added.
2. Read the requirement and the diff, and the files that the diff touches. Decide for each part of the requirement whether the change meets it. Give each suspected defect as a file and line, the input that breaks it, and the sentence of the requirement that it breaks. Do not report style.
3. For a suspected defect that changes behaviour, show it with a command: `aqp-memory counterexample --test "<command>"`. A suspicion without a command is a note for the person who reviews, not a verdict.
4. Use the `evaluator` subagent only when you want a separate session to look for such a counterexample. It is not a better reviewer: on two sets of hard SWE-bench patches it was not better than this plain review, and it cost 4.5 times more (docs/RESULTS.md of the pack).
5. For security-relevant changes (input handling, auth, secrets, shell, network), also run the `aqp-security-review` checks.
6. End with `aqp-memory evidence --brief`, and say what no command verified.
