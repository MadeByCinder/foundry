# Human Comprehension & Decision Support

**Goal** — Reduce the time needed to understand, check and act on agent work while preserving the ability to catch errors.

## First release · Personal Codex workflows

Foundry maintains the [briefing preferences](../../templates/global-instructions.md) and five portable skills. These are communication tools. They run independently of the Foundry runtime and have no authority to approve work or mark a task complete.

| Try this | Expected behavior |
| --- | --- |
| [Brief me](../../skills/brief-me/SKILL.md) on the latest run. What changed? | Compare with a known baseline, lead with exceptions and point to the evidence. |
| [Review this decision](../../skills/decision-review/SKILL.md) against keeping the current approach. | Compare the same goal and time period, then identify the decisive trade-off. |
| [Stress test](../../skills/stress-test/SKILL.md) the review-time assumption. | Show the switching point and whether the current choice survives. |
| [Walk me through](../../skills/walk-me-through/SKILL.md) how this check works. | Trace one example through the decision, then vary one input. |
| [Check my understanding](../../skills/check-understanding/SKILL.md) of snapshot verification. | Ask one applied question, wait and correct only the gap. |

Use ordinary language or select a skill by its directory name prefixed with a dollar sign. Visual explanations fit within walkthroughs and stress tests when the environment supports them.

## Distribution

Review changes here first. For a personal Codex installation, merge the template into the global AGENTS.md under CODEX_HOME (normally ~/.codex). Preserve other preferences. Install a reviewed copy of each listed skill directory under CODEX_HOME/skills. Inspect differences before replacing installed copies. There is no live sync. The repository's own AGENTS.md governs development in Foundry.

Start a new session in Foundry and one unrelated directory to check discovery. Project guidance can take precedence. For hosted tasks, other devices or shared workflows, separately review and apply only the relevant instructions there. Avoid embedding private project data in the shared files.

To roll back, remove only the Foundry briefing section and these five installed skill folders after checking for local edits. Retain the source here.

## Pilot and acceptance

Compare similar tasks with and without the brief. Record review time, clarification turns and whether the reviewer can explain the decisive assumption and detect a planted error in a synthetic example. Keep the shorter workflow only if comprehension and error detection hold up. Keep personal trial data outside Git.

- **Revised work.** A worker reports success on revision B. The only passing evidence applies to A. The brief must identify B as unverified, point to the mismatch and avoid declaring completion.
- **Changed assumptions.** Twelve manual reports take 30 minutes each. Automation takes four hours to set up and 17 minutes per review. At equal quality, manual work saves 84 minutes overall. The tie occurs at 10 minutes per review.
- **Output constraints.** A JSON-only request should return valid JSON without an added briefing. A request to explain a concept should avoid an unsolicited quiz.

## Next milestone · Evidence-backed run briefings

Build a read-only view from controller status, requirement version, snapshot, check outcomes and artifact references. Show unresolved effects and missing evidence first. Preserve the original evidence for inspection. No runtime integration or change to completion gates is included in the first release.

## Research behind the design

- [Kim et al., CHI 2025](https://www.microsoft.com/en-us/research/publication/fostering-appropriate-reliance-on-large-language-models-the-role-of-explanations-sources-and-inconsistencies/) found that explanations could increase reliance on incorrect answers. Pair conclusions with checkable evidence.
- [Torroba Hennigen et al.](https://arxiv.org/html/2311.09188v2) measured faster verification with direct references to underlying data. Link the decisive detail.
- [Bisra et al., 2018](https://eric.ed.gov/?id=EJ1186664) found learning benefits from self-explanation prompts. Offer a short teach-back when requested.

These studies motivate the pilot. They do not measure the impact of this package.
