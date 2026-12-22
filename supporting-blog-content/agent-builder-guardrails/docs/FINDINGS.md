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
| `{{ now }}` | ISO timestamp | JS date string in Kibana's local timezone; use `{{ now \| date: '%Y-%m-%dT%H:%M:%SZ', 'UTC' }}` |
| `settings.timezone` | sets the timezone for the Liquid `date` filter | accepted, but `date` still used Kibana's local timezone on 9.4.8, 9.5.6 and 9.6.0-SNAPSHOT |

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
- Agent Builder fails closed when a guard can't run. A disabled or deleted
  workflow, or inputs that fail validation, block every message to every agent
  in the space; a user who lacks the privilege to run the workflow is blocked on
  every agent. A failed lookup inside the usage guard follows `on_error` instead
  (see the fail-mode results below). The docs say
  a pre-execution workflow still running after 120 seconds is ignored and the run
  continues. On the 9.6.0 snapshot (2026-12-03) it blocked the run instead; see
  the snapshot section below.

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

The 9.6.0 release build, Serverless, ECK and ECE, multiple spaces, concurrency, load, the
500-conversation cap in the meter, and the ES|QL LOOKUP JOIN alternative.
The 9.5.6 and snapshot runs used a mock model; the 9.6.0 Cloud run below used
real models.

## Observed on 9.6.0 (Elastic Cloud, real models, one non-default space)

- `agentBuilder:tracing:includeUserData` puts `attributes.user.name` and
  `attributes.user.id` on the root `invoke_agent` span only, not on the `chat`
  spans that carry token counts. Message text is captured by a different setting,
  `includeUserPrompts`. The meter still needs `includeRealIds` (see the snapshot
  section below).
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

## Observed on 9.6.0 snapshots (2026-12-03 and 2026-12-04)

- With `agentBuilder:tracing:includeRealIds` off, `gen_ai.conversation.id` on the
  spans is a 16-character hash. The meter then writes its row with an empty
  `user.name`. `deploy.py --enable-tracing` turns the setting on.
- Model-call spans are named `chat <model>`, such as `chat gpt-4o`. The meter
  matches `chat *`.
- A blocked first message is stored as a conversation, so its title tokens are
  metered to the sender. This differs from 9.5.6 and the 9.6.0 Cloud run above.
- Blocked runs return HTTP 500 from the converse API, with the abort text in
  `message`. Executions show `triggeredBy: agent-builder-hook`.
- `{{ now }}` still renders a JavaScript date string. `elasticsearch.search`
  passes `aggs` through.
- Inside a pre-execution workflow, `GET /_security/_authenticate` returns the
  sender's `username` but an empty `roles` list, because the hook runs with an
  API key (`authentication_type: api_key`). DLS from the user's roles still
  applies, which is what group rows in `agentbuilder-policy` rely on.
- A pre-execution workflow still running after 120 seconds blocked the run with
  HTTP 500 and "Hook execution timed out after 120000ms", both with one long
  `wait` step and with a `foreach` of short waits. The docs say the run
  continues. A failing step and a missing-privilege error also block the run, and
  a skipped last step lets the message through, as documented.
- Per-agent assignment: the agent API accepts pre-execution workflow IDs as
  `configuration.workflow_ids` (9.5.6 rejected them). With the space list empty,
  the content guard blocked messages to that agent only.
- The agent API also accepts `configuration.post_execution_workflow_ids`. The
  guards don't use post-execution workflows.
- `deploy.py --attach-guardrail` attaches only the content guard, and
  `teardown.py` leaves other attached workflows and the indices in place.
- The title-generation model call now carries one tool (`set_title`) and still
  receives the full message, including blocked ones.
- A user with `create_doc` could charge a colleague's quota by sending a literal
  dotted `"user.name": "<colleague>"` key, which the earlier pipeline left in
  place next to the stamped `user.name`. The pipeline now drops every `user`
  and `user.*` key before stamping; `verify.py` checks this case.
- Anonymization (GenAI Settings, technical preview, masking off by default):
  with masking on, both the agent's model call and the title-generation call
  received `EMAIL_<hash>` and `IP_<hash>` in place of an email address and an
  IPv4 address. A custom regex rule for `AKIA` keys masked the key in both calls.
- Step `on-failure` with `retry` and `continue: true` works in a pre-execution
  workflow: the error lands in `steps.<name>.error`, which Liquid can test with
  `{% if steps.<name>.error %}`. With a closed `agentbuilder-policy`, a closed
  `agentbuilder-tokens`, or a write block on `agentbuilder-usage`, the guard
  returned its own reason with `on_error: block` and let the message through
  with `on_error: allow`. The run status is `completed` in both modes.
- A `console` step's message is stored as that step's `output` in
  `.workflows-step-executions`. It did not appear in the Kibana server log.
- When the guard blocked a first message, the converse call sometimes returned
  well after the guard finished (65 seconds once, about 20 minutes once). The
  delay was in the title-generation call, which reached the model late; the
  guard execution took about 2 seconds.

## Error handling across 9.4.8, 9.5.6 and 9.6.0-SNAPSHOT (Docker, mock model, 2026-12-07)

The same test set ran on each version: deploy (with the new preflight),
`verify.py`, forced failures in both guards and the meter, and the connector
restriction.

- `verify.py` passed on all three. On 9.5.6 the very first clean message after
  deploy returned HTTP 500 once; the rerun passed. `verify.py` now prints the
  error message when that check fails.
- Content guard with an identifier regex that doesn't compile: with
  `on_error: block` the user got "Content check unavailable: the content guard
  could not scan your message..."; with `allow` the message was answered. In
  both modes an AWS key was still blocked by the secrets step, and
  `report_check_failure` recorded the regex error. Same on all three versions.
- Usage guard with `agentbuilder-policy` closed: the "Usage check unavailable"
  reason with `block`, answered with `allow`, on all three versions.
- 9.4.8 wrote no Agent Builder traces even with `agentBuilder:tracing:enabled`
  and `includeRealIds` saved, so there is no `traces-agent_builder.otel-*` data
  stream and no token metering on 9.4. The block list and message quota work.
- Meter before the trace data stream exists: the search with
  `ignore_unavailable=true` returns zero shards, `report_no_traces` records it
  and the `foreach` is skipped. Before this guard the `foreach` failed every
  minute with "Foreach expression must evaluate to an array".
- Meter owner lookup: a missing document returns `resource_not_found_exception`
  and the row is written with an empty user name, as before. Any other error
  (tested with a closed index, `index_closed_exception`) now skips the write and
  records `report_skipped`, so a good row isn't overwritten. Verified on 9.5.6
  and the 9.6 snapshot (9.4.8 has no traces to meter).
- `genAiSettings:defaultAIConnectorOnly` (Disallow all other connectors) with a
  default connector set: a converse call naming another connector, or another
  inference endpoint through `inference_id`, was rejected (HTTP 500 on 9.4.8,
  HTTP 400 on 9.5.6 and the snapshot) and that model received nothing. With no
  model given, the agent call and the title call both went to the default. On
  the snapshot the rejected request still produced two calls to the default
  model.
- Meter with `agentbuilder-tokens` write-blocked (9.6 snapshot): every
  conversation's upsert failed with `cluster_block_exception`, and the new
  `report_write_failed` step recorded each one. The run completed. After the
  block was lifted the next run wrote all rows and reported nothing.
- `deploy.py --trace-user-data` on 9.4.8 saved `agentBuilder:tracing:includeUserData`
  without error, although 9.4 doesn't use it.

## Timestamps on a non-UTC Kibana host (9.4.8, 9.5.6, 9.6.0-SNAPSHOT, Docker, 2026-12-09)

Kibana ran with `TZ=Australia/Sydney` (UTC+11); Elasticsearch stayed in UTC.

- Raw `{{ now }}` rendered a JavaScript date string in local time on all three.
- `{{ now | date: '%Y-%m-%dT%H:%M:%SZ' }}` rendered local time with a literal `Z`,
  11 hours ahead of UTC, on all three versions. `settings.timezone: UTC` was
  accepted and changed nothing.
- `{{ now | date: '%Y-%m-%dT%H:%M:%SZ', 'UTC' }}` rendered UTC on all three.
  `%z` also gives a correct offset, and `%s` gives epoch seconds.
- Effect before the fix: on a host east of UTC, rows were stamped in the future
  and counted against two UTC days. On a host west of UTC, rows can fall before
  `now/d` and not count. The meter's daily token row ID used the local day.
- The guard and meter now pass `'UTC'` to every `date` filter. With the fix, the
  guard's usage row landed in the UTC day on all three versions, and the meter's
  token row ID used the UTC day on 9.5.6 and 9.6.0-SNAPSHOT (9.4.8 writes no traces).

## Elastic Cloud Serverless (Elasticsearch project, 2026-12-12)

An Elasticsearch project on Elastic Cloud Serverless, admin API key, Elastic-managed models.

- `deploy.py --sample-data --enable-tracing --attach` ran unchanged with `KIBANA_API_KEY`.
  `/_license` reports `enterprise`.
- Both guards attached space-wide: a clean message was answered; an AWS key, a private key,
  an SSN pattern and an injection phrase were each blocked with their abort messages
  (HTTP 500 with the message in the body). The usage guard wrote the usage row with the
  caller's name.
- `examples/prompt_guardrail_minimal.yaml` assigned to one agent through the agent API
  (`configuration.workflow_ids`) answered a clean message and blocked an AWS key.
- The meter's `.chat-conversations` lookup failed for every conversation with a
  `security_exception` on restricted indices, even for the admin, so every conversation
  ended in `report_skipped` and no token rows were written.
- With `agentBuilder:tracing:includeUserData` on, the root `invoke_agent` span of each round
  carries `attributes.user.name` (matching `_authenticate`) and the conversation ID; the
  `chat` spans don't. The meter now groups all spans by conversation and takes the owner
  from that attribute, falling back to `.chat-conversations` when it is missing.
- With the new meter, token rows were written under the right user, and a user row with
  `daily_tokens: 1000` blocked the next message with "Daily token limit reached".

Retest of the new meter on Docker labs: on 9.5.6 no span had `user.name`, even with
`includeUserData`, and the fallback lookup wrote the rows under the right user. On
9.6.0-SNAPSHOT the fallback worked too, and with `includeUserData` on the meter took the
owner from the trace and skipped the lookup. One converse call on the snapshot timed out
("no heartbeat for 60000ms") and passed on rerun.

## Meter rounds that cross midnight UTC, and 9.6.0 GA (Docker, mock model, 2026-12-16)

The root `invoke_agent` span that carries `user.name` is stamped when the round starts, so
a round that starts before midnight UTC and calls the model after it left today's `chat`
spans without an owner span in the `now/d` window. The meter now also reads yesterday's
spans that carry `user.name`, limits the token sums to today's `chat` spans, and drops
conversations with no model calls today with a `bucket_selector`.

On 9.6.0 (GA build, self-managed Docker):

- Synthetic spans for a conversation with its owner span 30 seconds before midnight UTC
  and a `chat` span 10 seconds after: the meter wrote today's row under the owner with
  only today's tokens. A conversation active only yesterday got no row for today.
- Lookup path (no `includeUserData`) and trace path (`--trace-user-data`) both wrote token
  rows under the sender.
- `verify.py` passed 7 of 7.
