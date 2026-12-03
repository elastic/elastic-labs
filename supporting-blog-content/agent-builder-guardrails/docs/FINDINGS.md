# Findings

The first two sections were observed on Elasticsearch and Kibana 9.5.6. The 9.6.0 section was observed on Elastic Cloud.
The public docs describe a newer version in several places. Re-verify on your
version before relying on any row marked "differs".

## Differences from current docs

| Topic | Docs (newer) | 9.5.6 observed |
|---|---|---|
| Hook inputs | `prompt`, `conversation_id`, `agent_id`, `round_execution_index` | only `prompt` is sent, even if others are declared |
| Pre-execution assignment | per agent, or per space | space-wide only, via setting `agentBuilder:prePromptWorkflowIds`; the agent API rejects `pre_execution_workflow_ids` |
| Post-execution workflows | per agent | not supported; the agent API rejects `post_execution_workflow_ids` |
| `execution.triggeredBy` for hooks | `agent-builder-hook` | `manual` |
| Trace user attribution | `attributes.user.name` or `.hash` | no user field on any span |
| User data setting | `agentBuilder:tracing:includeUserData` | `includeRealNames` and `includeRealIds` |
| `settings.run_as` service accounts | 9.6, not on Serverless | not available; hooks run as the end user |
| `{{ now }}` | ISO timestamp | JS date string; pipe it through the `date` filter with an ISO format string |

## Gotchas that cost time

- DLS role queries only substitute `{{_user.username}}` inside a
  `{"template":{"source":"..."}}` wrapper. Without it, the literal text is
  matched and users silently see nothing of their own.
- The `elasticsearch.search` workflow step drops `aggs`. Use
  `elasticsearch.request` with a body.
- `executedBy` is not a dependable username. Resolve identity with
  `GET /_security/_authenticate`. It returns the invoking user because the
  workflow's API key is owned by that user.
- An `if` using `steps.<name>.error : null` evaluated false inside a `foreach`.
  Avoid depending on it; design the loop body to tolerate failures instead.
- Searching step output with `grep "upsert: completed"` also matches the
  `if_upsert` wrapper. When verifying, check the data, not step names.
- Conversation rounds are stored unindexed (`.chat-conversations`), so per-round
  tokens cannot be queried there. The conversation API does return them.

## Behavior to design around

- A blocked message still triggers one title-generation model call. The agent
  loop does not run. The conversation is not stored, so those tokens appear in
  traces under conversation IDs with no owner. The meter writes them with an
  empty `user.name`.
- Token enforcement lags by up to the meter interval plus runtime (1 minute
  schedule). Message enforcement is immediate but not atomic, so concurrent
  messages can pass the limit by a small margin.
- Title generation inflates trace-based token totals relative to the per-round
  `model_usage` figure. Trace totals are closer to the provider bill.
- The guard fails closed. A missing index, missing privilege, or a disabled or
  deleted workflow blocks every message to every agent in the space. A slow guard
  fails open: per the docs, a pre-execution workflow still running after 120
  seconds is ignored and the run continues (not tested here).

## Observed on 9.6.0-SNAPSHOT (Docker, mock model, 2026-12-03)

- Conversation IDs in traces are hashed unless `agentBuilder:tracing:includeRealIds`
  is true (default false). With hashed IDs the meter cannot find an owner and
  writes token rows with an empty `user.name`. `deploy.py --enable-tracing` now
  sets it.
- The workflow execution record stores the full message as `context.inputs.prompt`
  (`.workflows-executions`). Only step outputs are limited to the marker.
- `elasticsearch.search` passes `aggs` through. Dropping them was a 9.5.6 behavior.
- `{{ now }}` still renders a JavaScript date string.
- A blocked run still returns HTTP 500 from the converse API.
- Hook executions show `triggeredBy: agent-builder-hook`.
- Blocked first messages were stored as conversations with an owner, unlike 9.5.6
  and the 9.6.0 Cloud run, so their title tokens were attributed to the sender.
- Document-level security does not restrict writes. The `agentbuilder-usage-stamp`
  final pipeline stamps rows with the writer; verified with a row written under
  another user's name.

## Not tested

9.6 and later, Serverless, ECK and ECE, multiple spaces, concurrency, load,
real LLM connectors (a mock was used), the 500-conversation cap in the meter,
and the ES|QL LOOKUP JOIN alternative.

## Observed on 9.6.0 (Elastic Cloud, real models, one non-default space)

- `agentBuilder:tracing:includeUserData` puts `attributes.user.name` and
  `attributes.user.id` on the root `invoke_agent` span. The older
  `includeRealNames` and `includeRealIds` settings are not needed. Message text is
  captured by a different setting, `includeUserPrompts`.
- Pre-execution workflows are set per space with
  `agentBuilder:prePromptWorkflowIds`, in order. Use the route
  `/s/<space>/internal/kibana/settings` for a non-default space.
- Agent Builder reads the output of the last top-level step, and a skipped step
  still counts as the last one. A guardrail therefore needs exactly one blocking
  step that builds its own abort message. Putting a skipped `block_request` after
  a classify step lets the message through.
- In an `if` condition, single quotes are part of the compared value.
  `variables.x : 'none'` never matches. Write `variables.x : yes`.
- A blocked first message creates no conversation. Send a clean message first
  if you want a stored conversation to show.
- Trace stream name follows the space: `traces-agent_builder.otel-<space>`.
  `deploy.py` rewrites the meter workflow for you.
- The daily token cap tends to trip before the message cap during rehearsal,
  because every model call counts. Raise `daily_tokens` for rehearsal users.
- Not tested: `settings.run_as` service accounts, the Anonymization feature.
