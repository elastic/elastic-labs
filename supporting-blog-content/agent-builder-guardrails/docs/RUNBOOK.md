# Runbook

Category: Customer-Delivery (when deployed), Enablement (as a reusable pattern)

Scope: Elastic Stack 9.4, 9.5 and 9.6 self-managed, pre-release 9.6 on Elastic Cloud, and
Elastic Cloud Serverless.
Re-verify on any other version (see FINDINGS.md).

## Ownership

| Item | Owner (assign before go-live) | Notes |
|---|---|---|
| Policy rows (`agentbuilder-policy`) | Platform team | changing a limit is a document update, no deploy |
| Guardrail, guard and meter workflows | Platform team | save as a named service-quality admin, not a person who may leave |
| `ab_user` role membership | Identity or platform team | grant to all agent users |
| Usage index retention | Platform team | add ILM; see below |
| Quota exceptions and appeals | Business or product owner | decides who gets a higher limit |
| Hard spend ceiling | Whoever owns the model contract | outside this repo |

The decision owner for limits is the business owner. The platform team only
implements them.

## Prerequisites

- Stack 9.4 or later for the guards, 9.5 or later for token quotas (tested on 9.4,
  9.5, 9.6.0 and Serverless), with Workflows enabled
  (`workflows:ui:enabled`, default on in 9.4+) and an Enterprise license.
- An admin with wildcard Kibana privileges (superuser) to attach hooks.
- Trace collection on, with `agentBuilder:tracing:includeRealIds`, if you use the
  token meter (`--enable-tracing` sets both). On Elastic Cloud Serverless the meter
  also needs `agentBuilder:tracing:includeUserData` (`--trace-user-data`), because
  it can't read `.chat-conversations` there.
- If the guard workflows are private, end users must own them or have Executor or
  Editor access to them.

## Deploy

1. In a non-production space or cluster first.
2. `uv run scripts/deploy.py` (no flags): creates indices, role, workflows (guardrail, guard, meter). Safe
   and reversible. No agent behavior changes yet.
3. Load real policy rows: at least a `_default` row. A missing `_default` falls
   back to the workflow constants (20 messages, 200000 tokens).
4. Grant `ab_user` to a pilot group.
5. Turn on traces: `--enable-tracing`.
6. Edit `config/guardrail.json` first (`scripts/render.py` regenerates `dist/`).
7. Attach: `--attach` (guardrail then guard). This sets the space-wide pre-execution workflow, so
   it applies to every agent in the space. Announce it first.

## Verify

- `scripts/verify.py` with a throwaway test user covers the guardrail and block list.
- Also confirm, as a pilot user: send messages as a pilot user, then confirm
  - the guard shows in the workflow's execution history for each message;
  - `GET agentbuilder-usage/_search` shows a `message` row per allowed message;
  - the meter runs every minute and writes `tokens` rows;
  - a pilot user over limit sees the abort message, and no agent reasoning runs.

## Day 2

Monitoring (build these alerts, none are shipped):

- Guard workflow failures (any failed execution of either guard). Every
  failure blocks users, so page on it.
- Lookup failures inside `agent_usage_guard`: any execution of the step
  `report_lookup_failure` (search workflow step executions by step ID). The
  run itself completes, so a failed-run alert misses these. With
  `on_error: allow` this is the only sign that limits are not enforced.
- Pattern step failures inside `prompt_guardrail`: any execution of
  `report_check_failure`. Usually an edited regex that no longer compiles; with
  `on_error: block` every clean message is stopped until it is fixed.
- Meter workflow failures or no successful run in 10 minutes. Also watch the
  meter's `report_no_traces` (tracing is off or has written nothing yet) and
  `report_skipped` (an owner lookup failed, so that conversation's row was left
  as it was) and `report_write_failed` (a row couldn't be written to
  `agentbuilder-tokens`). The meter run completes in all three cases.
- Usage index growth.

Retention: add an ILM policy to `agentbuilder-usage` and `agentbuilder-tokens` (for example 35 days).
Not provided or tested here. Only rows from the current UTC day affect quotas.

Capacity: the meter issues two API calls per conversation per minute and caps at
500 conversations. Plan to replace it with an ES|QL LOOKUP JOIN design before
that scale (not tested).

Upgrades: after every Kibana upgrade, rerun `verify.py` in a lab. Hook inputs
and assignment options changed between 9.5 and newer docs. If you move to 9.6,
declare `conversation_id` and other inputs consciously: a trigger with
`additionalProperties: false` must list every input Kibana sends or every
message fails.

Operator rotation: the guards run as the end user who sent the message, so they
do not depend on an operator account. The meter is scheduled and runs with the
privileges of the user who last saved it. If that user is deactivated, the stored
key keeps working. Re-save the meter as the new owner, or toggle Enabled off and
on, to refresh the key.

Slow guards: Agent Builder waits up to 120 seconds for a pre-execution workflow.
The docs say it then ignores the workflow and continues the run, but on the 9.6.0
snapshot a guard still running at 120 seconds blocked the message with "Hook
execution timed out after 120000ms". Alert on guard runs that take more than a
few seconds, not only on failures.

Execution history: each guard execution stores the user's message as its input
(`.workflows-executions`, `context.inputs.prompt`). Limit who can read workflow
executions, and set a retention period.

## Change a limit

Update the row in `agentbuilder-policy`, for example:

```
PUT agentbuilder-policy/_doc/dana
{"user":"dana","precedence":2,"blocked":false,"daily_messages":50,"daily_tokens":300000}
```

Remove a user override by deleting their row.

## Give a group its own limit

```
PUT agentbuilder-policy/_doc/group-data-science
{"group":"data-science","precedence":1,"blocked":false,"daily_messages":100,"daily_tokens":1000000}

PUT _security/role/ab_group_data_science
<body of examples/role_group_data_science.json>

PUT _security/role_mapping/ab_group_data_science
<body of examples/role_mapping_data_science.json>
```

Members pick up the role on their next login. A user row (precedence 2) still
overrides the group row.

## Emergency: all agents are failing

Cause: the attached guard is failing, disabled or deleted. Every message to
every agent in the space fails until it is removed from the setting. If users
instead see "Usage check unavailable: ...", the usage guard is running but a
lookup fails; the message names the index, and `report_lookup_failure` in the
execution history has the error. "Content check unavailable: ..." means a
pattern step in the content guard failed; `report_check_failure` has the regex
error.

1. Detach: Stack Management, AI, GenAI Settings, Agent Builder, deselect the
   failing guard under Pre-execution workflow. Clearing the whole selection also
   detaches other teams' workflows. Or: `uv run scripts/teardown.py` (detaches
   only its own IDs first).
2. Fix the cause. Common ones: index missing, user lacks the role, workflow
   disabled, a Kibana upgrade changed inputs.
3. Re-attach with `deploy.py --attach` after `verify.py` passes.

## Rollback

`uv run scripts/teardown.py` detaches then deletes the three workflows.
`--drop-data` also removes the usage, tokens and policy indices and destroys history.
`--drop-role` removes this space from the `ab_user` role, and deletes the role
once no space uses it. Take a snapshot first if you want to keep usage.

## Known limits (read with FINDINGS.md)

- Soft control: users hold `create_doc` on the usage index. The final pipeline
  drops any caller-supplied `user` fields (including a literal dotted
  `"user.name"` key), stamps every row with the writer and forces `messages: 1`, so a user can only
  add message rows for themselves (using up their own quota), not for others,
  and cannot write token rows.
- A blocked message still costs one title-generation model call.
- Token limits lag by about a minute and can be overshot briefly.
- Quotas reset at 00:00 UTC.
- The meter reads one space's trace stream. `deploy.py` points it at
  `traces-agent_builder.otel-<KIBANA_SPACE_ID>`.
- The content guardrail is pattern matching. It stops obvious secrets, identifiers
  and phrases, not a determined user. Pair it with Anonymization (GenAI Settings,
  technical preview in 9.6), a self-hosted model, and role-scoped data access.
