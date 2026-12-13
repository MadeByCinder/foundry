# Evidence informing this design

Reviewed 2026-12-12. These are published examples and architectural reports, not
proof of reliable autonomous delivery for arbitrary large projects.

| Source | Finding | Foundry decision |
| --- | --- | --- |
| [Anthropic: Harness design, March 2026](https://www.anthropic.com/research/harness-design-long-running-apps) | Independent evaluation helped; evaluator calibration mattered. Newer models needed less scaffolding. | Separate evaluation interfaces; configurable execution; test removal of orchestration stages. |
| [Anthropic: Managed Agents, April 2026](https://www.anthropic.com/research/managed-agents) | Separate session history, harness, and sandbox so they can fail independently. | Durable event storage outside disposable execution. |
| [Anthropic: Agent memory, November 2026](https://www.anthropic.com/research/components-of-agent-memory) | Memory includes history and derived knowledge; evidence and correction matter. | Keep authoritative records separate from advisory memory. |
| [OpenAI: Codex as a platform, August 2026](https://developers.openai.com/blog/codex-as-a-platform) | Existing runtime interfaces support integration into application workflows. | Reuse a runtime behind an adapter. |
| [OpenAI: Harness-aware evaluation, September 2026](https://developers.openai.com/cookbook/examples/partners/harness_aware_plugin_evals/harness_aware_plugin_evals) | Standalone tool performance may not transfer to the deployed harness. | Evaluate real runtime integrations as well as unit behavior. |
| [OpenAI: Improvement loop, May 2026](https://developers.openai.com/cookbook/examples/agents_sdk/agent_improvement_loop) | Traces and feedback can become regression evaluations and proposed improvements. | Preserve failure evidence; review harness changes before activation. |

Our additional engineering choices: version-bound evidence, explicit required-check
aggregation, reconciliation of uncertain effects, and an integration queue. These
follow from reliability requirements; they are not claims of a single vendor recipe.
