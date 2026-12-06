# Agent Builder guard rails

Companion code for the two-part Elasticsearch Labs series Teaching Elastic Agent Builder to stop: [part 1, secret checks in a pre-execution workflow](https://www.elastic.co/search-labs/blog/agent-builder-guardrails-secret-checks), and [part 2, token quotas per user and per group](https://www.elastic.co/search-labs/blog/agent-builder-guardrails-token-quotas).

Two pre-execution guard rails for Elastic Agent Builder, built from Elastic
Workflows, plus a token meter:

- `prompt_guardrail` stops the agent loop before it starts when a message
  contains a secret, an organisation-specific identifier, a restricted topic or a
  prompt-injection phrase. Its step outputs hold only a marker, but the workflow
  execution record keeps the whole message as its input, so restrict who can read
  workflow executions. Conversation title generation runs alongside the guards
  and still makes one model call.
- `agent_usage_guard` enforces a per-user block list, daily message quota and
  daily token quota from a policy index.
- `agent_usage_meter` (scheduled) records token use per user from traces into
  `agentbuilder-tokens`. It needs `agentBuilder:tracing:includeRealIds`
  (`deploy.py --enable-tracing` sets it), or conversation IDs in traces are hashed
  and no tokens are attributed.

Requires 9.4 or later for the content guard (pre-execution workflows are GA
from 9.4) and 9.5 or later for the usage guard. Tested on: 9.5 self-managed
(usage guard, mock model), pre-release 9.6 on Elastic Cloud (both guards, real models,
space-scoped) and a 9.6 snapshot in Docker (full deploy and verify, mock
model). Not tested: 9.4, Serverless, ECK or ECE, load. Read
`docs/FINDINGS.md` before using any other version.

## What it is, and what it is not

A guard rail. A pre-execution workflow runs before each agent reply and aborts
the run with a message. It is not a hard budget: the guard runs with the end
user's privileges, so users hold `create_doc` on `agentbuilder-usage`.
Document-level security does not apply to writes, so a final ingest pipeline
(`agentbuilder-usage-stamp`) drops any `user` fields the caller sent, including
a literal dotted `"user.name"` key, stamps the writer as `user.name` and turns
every row into a one-message row. Users can only add message rows for
themselves; token rows live in `agentbuilder-tokens`, which only the meter
writes. Enforce a hard spend ceiling at the model layer (provider budgets, or
separate connectors per audience) and treat this as the soft layer on top.

## Layout

```
templates/prompt_guardrail.yaml.tmpl  guardrail template (placeholders)
config/guardrail.json              your identifiers, phrases and messages
dist/prompt_guardrail.yaml         rendered, ready to paste into Kibana or POST to the API
workflows/agent_usage_guard.yaml   block list, message and token quotas
workflows/agent_usage_meter.yaml   scheduled token meter (runs as the admin who saves it)
setup/                             index mappings, the usage stamp pipeline, the end-user role (DLS template queries)
examples/prompt_guardrail_minimal.yaml  secrets and injection only, no config (the blog version)
sample-data/policy.ndjson          sample policy rows: _default, alice, bob, carol
scripts/render.py                  config + template -> dist/ (--check for CI)
scripts/deploy.py                  idempotent deploy, space aware
scripts/verify.py                  end-to-end check as a real user
scripts/teardown.py                detach first, then delete
docs/                              FINDINGS (version differences, gotchas), RUNBOOK
```

## Deploy

```bash
uv venv && uv pip install -r requirements.txt
cp env.example .env          # KIBANA_URL, ES_URL, admin credentials, KIBANA_SPACE_ID
cd scripts
uv run deploy.py              # indices, role, workflows. No agent behaviour changes yet.
uv run deploy.py --enable-tracing --trace-user-data --attach
```

`--attach` puts `prompt_guardrail` then `agent_usage_guard` at the front of the
space-wide pre-execution list, so the cheap content check runs first. Workflows
already in the list stay attached, after the guards.
It applies to every agent in the space. A guard that can't run at all (disabled,
deleted, or not runnable by the user) blocks all of them, so read
`docs/RUNBOOK.md` and test in a non-production space first.

If a lookup inside the usage guard fails, the `on_error` constant decides.
`block` (default) stops the message with a reason such as "Usage check
unavailable: the usage guard could not read your usage limits from
agentbuilder-policy". `allow` lets the message through. Set it with
`uv run deploy.py --on-error allow`. Either way the `report_lookup_failure` step
records what failed.

Before attaching, edit `config/guardrail.json` (identifier regex and markers,
restricted phrases, the redirect text, injection phrases), then run
`uv run render.py`. `deploy.py` renders on every run, so `dist/` only matters if
you paste the YAML into Kibana or deploy it with other tooling. Keep regex
captures to a prefix or suffix marker so the full value never lands in
execution history.

## Reuse elsewhere

Each piece stands alone. Copy what you need:

| Need | Take |
|---|---|
| Content guardrail only | `dist/prompt_guardrail.yaml`, or the template and config |
| Quotas and block list | `workflows/agent_usage_guard.yaml`, `setup/` (indices, role), `sample-data/` |
| Token metering | `workflows/agent_usage_meter.yaml`, with its trace index set to `traces-agent_builder.otel-<space>` |
| Everything, scripted | `scripts/deploy.py` with a `.env` pointing at the target |

To deploy by hand, POST each YAML as `{"yaml": "<file contents>"}` to
`/s/<space>/api/workflows/workflow`, then set the space setting
`agentBuilder:prePromptWorkflowIds` to the workflow ids in order.

## Verify

Create a throwaway test user with the `ab_user` role, then:

```bash
uv run verify.py --user <test-user> --password <test-password> --agent-id <agent-id> [--connector-id <id>]
```

Expect: a clean message answered, four content blocks, a block-list hit, and a
row written with someone else's name stamped back to the test user.
The script restores the test user's policy row afterwards.

## Policy model

`agentbuilder-policy` holds `_default`, optional group rows and optional user
rows. The row with the highest `precedence` wins: user rows 2, group rows 1,
`_default` 0.

| field | meaning |
|---|---|
| `user` | username, or `_default` |
| `group` | group name, on group rows instead of `user` |
| `blocked` | true disables agent access for that user |
| `daily_messages` | allowed messages per UTC day |
| `daily_tokens` | allowed input plus output tokens per UTC day |

Change a limit by updating the row. No workflow change is needed.

### Limits per group

A group row applies to everyone in the group. Membership comes from
Elasticsearch roles, so the guard needs no group list of its own:

1. Add a row such as `{"group":"data-science","precedence":1,...}` (see
   `sample-data/policy.ndjson`).
2. Create a role that can read only that row with DLS
   (`examples/role_group_data_science.json`).
3. Grant the role to the group's members, usually with a role mapping from
   your identity provider group (`examples/role_mapping_data_science.json`).

The guard searches for the user's own row, `_default` and any group row. DLS
hides group rows for groups the user isn't in. Inside the guard,
`GET /_security/_authenticate` returns an empty `roles` list because the hook
runs with an API key, so the guard can't filter by role name itself. The API
key does keep the user's roles, and with them the DLS.

If a user is in several groups that have rows, give those rows different
`precedence` values, or the guard picks between them arbitrarily. Superusers
and other roles without DLS on `agentbuilder-policy` see every group row, so
test with a real end user.

## Rollback

`uv run teardown.py` removes the guards from the space's pre-execution list
(other workflows stay), then deletes the workflows. `--drop-data` also deletes
the three indices after a typed confirmation. `--drop-role` removes this space
from the `ab_user` role and deletes the role once no space uses it; `deploy.py`
adds each space it deploys to, so one role serves several spaces.
Detach always comes first, because deleting an attached guard fails every message.
