# Detection rule pattern inventory

Supporting code for the Elastic Security Labs article "Which detection rules have data to search? Build a daily rule inventory with Elastic Workflows".

An Elastic Workflow reads every enabled detection rule in a Kibana space, writes one document per rule and index pattern to the `security-rule-inventory-default` data stream, and counts the documents behind each pattern. It also resolves each rule's pattern list, exclusions included, to the data streams it reads today. You can then ask which enabled rules have no data, and which rules read a given data stream.

Tested on Elastic Stack 9.4.8, 9.5.6 and 9.6.0. On 9.4, read [Kibana 9.4](#kibana-94) first.

## Contents

| Path | What it is |
|---|---|
| `workflows/detection-rule-inventory.yaml` | The inventory workflow. Runs every 24 hours, or manually with `space_id`, `dry_run` and `count_window` inputs. |
| `workflows/detection-rule-inventory-setup.yaml` | Manual setup workflow. Creates the ingest pipeline, index template, data stream, failure lookup index, data view and, optionally, the ILM policy. |
| `workflows/detection-rule-inventory-failure-log.yaml` | Runs on `workflows.failed` and records failed inventory runs, so the dashboard can leave partial runs out. |
| `index/` | The same Elasticsearch assets as JSON, if you prefer to create them yourself. |
| `dashboard/` | The Kibana dashboard and data view, as Dashboards API and Data Views API bodies. `detection-rule-inventory-dashboard-9.4.json` is the same dashboard for Kibana 9.4. |
| `queries/README.md` | ES\|QL and Query DSL examples, including the percolator lookup with exclusions. |
| `sample-data/inventory-docs.ndjson` | Three example inventory documents, to try the queries before a real run. |

## Requirements

- Elastic Stack 9.4 or later, with Elastic Workflows [turned on](https://www.elastic.co/docs/explore-analyze/workflows/get-started/setup) and a subscription that includes it.
- The privileges in the next section, for each part you use.

## Privileges

Each part runs with a different user's privileges, so you can give each one its own role. Kibana privileges apply in the space you inventory. Each set below was tested as a least privilege user on 9.4.8, 9.5.6 and 9.6.0, except the `force: true` additions, which follow the [Elasticsearch privileges reference](https://www.elastic.co/docs/reference/elasticsearch/security-privileges).

| Part | Runs as | Kibana | Elasticsearch |
|---|---|---|---|
| Setup workflow | The user who runs it | `Analytics > Workflows: All`, `Management > Data View Management: All` | Cluster: `manage_pipeline`, `manage_index_templates`, and `manage_ilm` for the bundled ILM policy (`read_ilm` for your own policy, neither for `none`). Indices `security-rule-inventory-*`: `create_index`, `view_index_metadata`. |
| Inventory workflow | The user who starts a manual run. For scheduled runs, the user who last saved or enabled the workflow | `Analytics > Workflows: Read` with the `Execute` sub-feature privilege (`All` to save or enable), `Security > Rules and Exceptions: Read` | Cluster: `read_pipeline`. Indices `security-rule-inventory-*`: `create_doc`, `view_index_metadata`. Every index pattern your rules use: `read`. |
| Failure log workflow | The user of the failed inventory run, not the user who saved it | `Analytics > Workflows: All` for the user who saves and enables it | Nothing beyond the inventory role: `create_doc` on `security-rule-inventory-*` covers `security-rule-inventory-failures`. |
| Dashboard | Each viewer | `Analytics > Dashboard: Read` | Indices `security-rule-inventory-*`: `read`. This has to cover `security-rule-inventory-failures` too, because every panel joins on it. |
| Dashboard import | The user who sends the `dashboard/` requests | `Analytics > Dashboard: All`, plus `Management > Data View Management: All` if setup did not create the data view | None |

Setup with `force: true` on an existing data stream also changes its mappings and settings, and can roll it over or recreate it. That path also needs `manage` and `manage_ilm` on `security-rule-inventory-*`.

`read` on a rule's patterns covers both `_count` and `_resolve/index`. Both requests use `ignore_unavailable=true`, which hides a missing privilege: `_resolve/index` drops the indices the run user cannot read, and on 9.6.0 `_count` returns 0 instead of an error. So before counting, the workflow sends one `_has_privileges` request for all of the run's local patterns. That request needs no privilege of its own. A pattern the run user cannot read gets `source.count_status: unauthorized` and a null `source.doc_count`, a rule with an unreadable inclusion pattern gets `resolved.status: unauthorized`, and the run logs a `WARNING` line with the number of such patterns. Neither status counts as zero data. Add `read` on those patterns to the run user's role and run the inventory again.

To check a user's access by hand, run this as the run user (for scheduled runs, the user who last saved or enabled the workflow):

```console
POST _security/user/_has_privileges
{
  "index": [{ "names": ["logs-aws.cloudtrail-*", "logs-okta*"], "privileges": ["read"] }]
}
```

Any pattern with `"read": false` needs `read` added to that user's role. If the privilege check itself fails, the run logs `PRIVILEGE_CHECK_ERROR` and counts as before, without the `unauthorized` status.

A live run with a missing privilege fails before it reads rules, with a message that names the privilege: `view_index_metadata` on `security-rule-inventory-*` (data stream check), `read_pipeline` (pipeline check) or `Rules and Exceptions: Read` (rule read). Without `create_doc` the bulk write fails, and the failure log run fails with it, because it runs as the same user.

## Setup

1. In Kibana, go to **Workflows** and create a workflow from `workflows/detection-rule-inventory-setup.yaml`. Run it once with the defaults. Set `ilm_policy` to `none` if you don't want the bundled ILM policy, or to the name of an existing policy.
2. Create a workflow from `workflows/detection-rule-inventory-failure-log.yaml` and enable it.
3. Create a workflow from `workflows/detection-rule-inventory.yaml`. Run it manually with `dry_run: true` first. A dry run reads rules and counts patterns but writes nothing, so it checks the read privileges. It does not check `create_doc` or the data stream.
4. Run it once with `dry_run: false`, then enable the workflow to turn on the daily schedule.

A scheduled run uses an API key that belongs to the user who last saved or enabled the workflow. Save and enable it as a least privilege user that has only the inventory privileges listed above.

A manual run that shows as `skipped` means another execution with the same concurrency key (one per space) is still marked as running, for example after Kibana restarted during a run. Cancel that execution from the workflow's **Executions** list and run again.

To create the dashboard, send the bodies in `dashboard/` to Kibana. Replace `<kibana-url>` and `<api-key>`:

```bash
curl -X POST "<kibana-url>/api/data_views/data_view" \
  -H "Authorization: ApiKey <api-key>" -H "kbn-xsrf: true" -H "Content-Type: application/json" \
  -d @dashboard/data-view.json

curl -X PUT "<kibana-url>/api/dashboards/detection-rule-pattern-inventory" \
  -H "Authorization: ApiKey <api-key>" -H "kbn-xsrf: true" -H "Content-Type: application/json" \
  -d @dashboard/detection-rule-inventory-dashboard.json
```

The setup workflow also creates the data view, so the first request returns a conflict if you already ran setup. That is fine.

## Kibana 9.4

The workflows run on 9.4 as they are. Two files need a small change for the 9.4 editor and Dashboards API.

The 9.4 workflow editor expects workflow inputs at the top level, while 9.5 expects them under the manual trigger. Pasted as is, `workflows/detection-rule-inventory.yaml` shows "Property inputs is not allowed" in the 9.4 editor, and the enable switch stays off until the error is fixed. Delete the `inputs:` block under `- type: manual` and add this above `triggers:`:

```yaml
inputs:
  - name: space_id
    type: string
    default: "default"
  - name: dry_run
    type: boolean
    default: false
  - name: count_window
    type: string
    default: "24h"
    description: "Time window for _count requests: all, or a number followed by s, m, h, d, w, or y (for example 24h or 7d)."
```

The setup and failure log workflows need no change.

For the dashboard, send `dashboard/detection-rule-inventory-dashboard-9.4.json` instead of `detection-rule-inventory-dashboard.json`. Its controls read values from the `security-rule-inventory-default` data view rather than from ES|QL, and its metric panels leave out the `density` setting, which 9.4 does not accept. The panels and queries are the same.

## Try the queries with sample data

After setup, load the sample documents and run the examples in `queries/README.md` with `run.id` set to `00000000-0000-4000-8000-000000000001`:

```bash
curl -X POST "<elasticsearch-url>/security-rule-inventory-default/_bulk?pipeline=detection-rule-inventory" \
  -H "Authorization: ApiKey <api-key>" -H "Content-Type: application/x-ndjson" \
  --data-binary @sample-data/inventory-docs.ndjson
```

The zero-data query returns the Windows rule, and a percolate query for `logs-aws.cloudtrail-default` returns the CloudTrail rule, as does Query 8a on `resolved.data_sources`. Delete the sample documents before a real run, or ignore them by filtering on a real `run.id`.

## Search the dashboard by data source

`resolved.data_sources` lists the data streams, indices and aliases each rule's full pattern list resolves to at run time, with `-` exclusions applied by `_resolve/index` the way a search applies them. In the dashboard, type a KQL search such as `resolved.data_sources : logs-aws.cloudtrail*`, or pick names in the **Data Source** control. A rule that excludes `logs-aws*` does not match, even when another of its patterns is `logs-*`. Query 8 in `queries/README.md` has the ES|QL and Query DSL versions.

If you upgrade from an earlier version of this workflow, add the `resolved` mapping before the next run: run the setup workflow with `force: true` and choose `safe_sync` when it pauses (this also moves the existing backing indices to the selected ILM policy), or send the `resolved` block of `index/template.json` to `PUT security-rule-inventory-default/_mapping` and update the index template.

## Limits

- Each run covers one Kibana space and enabled rules only.
- Counts describe the `count_window` of the run, 24 hours by default. Use `count_window: all` for an all-time count.
- Machine learning rules are listed with `source.kind: none` and no pattern.
- `resolved.data_sources` reflects names that existed at run time, and only open indices (the default `expand_wildcards`). Remote `cluster:pattern` entries are left out, and their number is in `resolved.remote_pattern_count`.
- The bulk write is not retried, because `create` on a data stream is not idempotent. A failed run is recorded by the failure log workflow and left out of the dashboard.
