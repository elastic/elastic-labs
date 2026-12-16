# Query examples: `security-rule-inventory-default`

Copy-paste examples for the detection rule pattern inventory. Each block is written for Kibana Dev Tools (Console). Run them against the Elasticsearch endpoint of the deployment that holds the inventory.

Conventions used throughout:

- `<run-id>`: a `run.id` value. Get the latest one with Step 0 and paste it in.
- `<run-id-a>`, `<run-id-b>`: two `run.id` values to compare (Query 6).
- Space: the examples assume the `default` space. Change `run.space_id` to filter another space.
- Each document is one (rule, source pattern) pair. A rule with 9 patterns has 9 documents. Rules with no pattern (ML rules) have one document with `source.kind: "none"`.
- Counts of rules use `COUNT_DISTINCT(rule.id)` or a `cardinality` aggregation on `rule.id`. Counts of documents are not rule counts.
- `rule.id` is the Kibana saved-object UUID (unique per rule). `rule.rule_id` is the Detection Engine rule UUID (one value is shared by two rules today).

## Step 0: Get the latest `run.id` for a space

### 0a. ES|QL

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.space_id == \"default\"\n| SORT @timestamp DESC\n| KEEP run.id, run.started_at, run.space_id\n| LIMIT 1"
}
```

### 0b. Query DSL

```console
POST security-rule-inventory-default/_search
{
  "size": 1,
  "sort": [ { "@timestamp": { "order": "desc" } } ],
  "_source": [ "run.id", "run.started_at", "run.space_id", "run.triggered_by" ],
  "query": { "term": { "run.space_id": "default" } }
}
```

Every document in a run carries the same `@timestamp` and `run.id`, so the first hit gives the latest run. Because the data stream contains rule-pattern documents only (no separate run-completion marker), check `GET kbn:/api/workflows/workflow/detection-rule-pattern-inventory/executions` (`status: "completed"`) if you need to confirm that the latest run did not stop mid-flight.

## Query 1: Rules that match a concrete data source

Finds the enabled rules whose index patterns match a data source name, using the percolator field `source.pattern_query`. A rule is kept only if it has at least one inclusion pattern that matches and no exclusion pattern that matches. The `bucket_selector` applies that rule.

Important:
- `security-rule-inventory-default` is a data stream. The inline `document` passed to `percolate` **must include `@timestamp`**, or the percolate request fails. The value is any valid timestamp.
- The `terms` aggregation uses `"size": 10000`. Check `"sum_other_doc_count": 0` in the response (otherwise switch to a `composite` aggregation over `rule.id` so no rules are truncated before exclusions apply).

### 1a. `logs-endpoint.events.process-default` (108 rules today)

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        {
          "percolate": {
            "field": "source.pattern_query",
            "document": {
              "@timestamp": "2026-12-03T00:00:00Z",
              "target": { "data_source": "logs-endpoint.events.process-default" }
            }
          }
        }
      ]
    }
  },
  "aggs": {
    "matching_rules": {
      "terms": { "field": "rule.id", "size": 10000 },
      "aggs": {
        "rule_meta": {
          "top_hits": {
            "size": 1,
            "_source": [ "rule.name", "rule.rule_id", "rule.type", "rule.severity" ]
          }
        },
        "inclusions": {
          "filter": { "term": { "source.is_exclusion": false } },
          "aggs": {
            "matched_inclusions": {
              "top_hits": { "size": 10, "_source": [ "source.kind", "source.pattern", "source.doc_count", "source.has_data", "source.count_window", "source.data_view_doc_count" ] }
            }
          }
        },
        "exclusions": {
          "filter": { "term": { "source.is_exclusion": true } }
        },
        "keep": {
          "bucket_selector": {
            "buckets_path": { "inc": "inclusions._count", "exc": "exclusions._count" },
            "script": "params.inc > 0 && params.exc == 0"
          }
        }
      }
    }
  }
}
```

Reading the result: each bucket is one rule. `rule_meta` gives the rule fields. `inclusions.matched_inclusions` gives the matching include patterns with `source.kind`, `source.pattern`, and the count fields `source.doc_count`, `source.has_data`, `source.count_window`, and `source.data_view_doc_count`. The count fields show whether each matched pattern currently has ingested data in the `count_window` (default `24h`). The bucket count is the rule count (`aggregations.matching_rules.buckets` length). `doc_count` is `null` for `kind: "none"` docs and `has_data` is absent when the count failed or was not run.

`rule_meta` takes one arbitrary document for the rule, so `source.*` fields are kept under `matched_inclusions` where they belong. Each rule may match several include patterns, and this list shows all of them (up to 10).

### 1b. `logs-aws.cloudtrail-default` (101 rules, 14 of them ES|QL)

Same as 1a with a different data source. The ES|QL rules show up as buckets whose `matched_inclusions` have `source.kind: "esql"`.

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        {
          "percolate": {
            "field": "source.pattern_query",
            "document": {
              "@timestamp": "2026-12-03T00:00:00Z",
              "target": { "data_source": "logs-aws.cloudtrail-default" }
            }
          }
        }
      ]
    }
  },
  "aggs": {
    "matching_rules": {
      "terms": { "field": "rule.id", "size": 10000 },
      "aggs": {
        "rule_meta": {
          "top_hits": {
            "size": 1,
            "_source": [ "rule.name", "rule.rule_id", "rule.type", "rule.severity" ]
          }
        },
        "inclusions": {
          "filter": { "term": { "source.is_exclusion": false } },
          "aggs": {
            "matched_inclusions": {
              "top_hits": { "size": 10, "_source": [ "source.kind", "source.pattern", "source.doc_count", "source.has_data", "source.count_window", "source.data_view_doc_count" ] }
            }
          }
        },
        "exclusions": {
          "filter": { "term": { "source.is_exclusion": true } }
        },
        "keep": {
          "bucket_selector": {
            "buckets_path": { "inc": "inclusions._count", "exc": "exclusions._count" },
            "script": "params.inc > 0 && params.exc == 0"
          }
        }
      }
    }
  }
}
```

### 1c. `logs-elastic-cloud-logs-8` (exclusion removes rule `a`)

The `logs-elastic-cloud-logs-8` data source matches rule `a` through the include pattern `logs-*`. Rule `a` also has the exclusion `-*elastic-cloud-logs-*`, which matches the same data source, so the `bucket_selector` drops rule `a`. Two rules remain.

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        {
          "percolate": {
            "field": "source.pattern_query",
            "document": {
              "@timestamp": "2026-12-03T00:00:00Z",
              "target": { "data_source": "logs-elastic-cloud-logs-8" }
            }
          }
        }
      ]
    }
  },
  "aggs": {
    "matching_rules": {
      "terms": { "field": "rule.id", "size": 10000 },
      "aggs": {
        "rule_meta": {
          "top_hits": {
            "size": 1,
            "_source": [ "rule.name", "rule.rule_id", "rule.type", "rule.severity" ]
          }
        },
        "inclusions": {
          "filter": { "term": { "source.is_exclusion": false } },
          "aggs": {
            "matched_inclusions": {
              "top_hits": { "size": 10, "_source": [ "source.kind", "source.pattern", "source.doc_count", "source.has_data", "source.count_window", "source.data_view_doc_count" ] }
            }
          }
        },
        "exclusions": {
          "filter": { "term": { "source.is_exclusion": true } }
        },
        "keep": {
          "bucket_selector": {
            "buckets_path": { "inc": "inclusions._count", "exc": "exclusions._count" },
            "script": "params.inc > 0 && params.exc == 0"
          }
        }
      }
    }
  }
}
```

### 1d. Remote cluster pattern (`remote_east:logs-endpoint.events.process-default`)

Remote patterns are stored in lowercase with the cluster prefix, so the `data_source` must include the prefix. The inventory currently has **0** remote-cluster patterns, so this query returns 0 buckets today. It is included to show the shape.

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        {
          "percolate": {
            "field": "source.pattern_query",
            "document": {
              "@timestamp": "2026-12-03T00:00:00Z",
              "target": { "data_source": "remote_east:logs-endpoint.events.process-default" }
            }
          }
        }
      ]
    }
  },
  "aggs": {
    "matching_rules": {
      "terms": { "field": "rule.id", "size": 10000 },
      "aggs": {
        "rule_meta": {
          "top_hits": {
            "size": 1,
            "_source": [ "rule.name", "rule.rule_id", "rule.type", "rule.severity" ]
          }
        },
        "inclusions": {
          "filter": { "term": { "source.is_exclusion": false } },
          "aggs": {
            "matched_inclusions": {
              "top_hits": { "size": 10, "_source": [ "source.kind", "source.pattern", "source.remote_cluster", "source.doc_count", "source.has_data", "source.count_window", "source.data_view_doc_count" ] }
            }
          }
        },
        "exclusions": {
          "filter": { "term": { "source.is_exclusion": true } }
        },
        "keep": {
          "bucket_selector": {
            "buckets_path": { "inc": "inclusions._count", "exc": "exclusions._count" },
            "script": "params.inc > 0 && params.exc == 0"
          }
        }
      }
    }
  }
}
```

## Query 2: Rules by integration package

`rule.related_integrations` is a multi-valued `object` field. Each element has `package`, `version`, and an optional `integration`.

Warning: in ES|QL, `rule.related_integrations.package == "endpoint"` matches only when the value is the sole value of the field. Rules that list `endpoint` alongside other packages are missed. Use `MV_CONTAINS` instead. On the current inventory, `==` returns 37 rules for `endpoint` where `MV_CONTAINS` returns 144. For `aws` both return 93 today, so a passing `==` result does not prove the query is correct.

### 2a. Query DSL: `term`

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        { "term": { "rule.related_integrations.package": "aws" } }
      ]
    }
  },
  "aggs": {
    "rules": { "cardinality": { "field": "rule.id" } }
  }
}
```

`term` on a `keyword` field matches any element of a multi-valued field. The `cardinality` result is the rule count. Do not use `hits.total`, because it counts documents (one per pattern), and each document of a rule repeats the rule's `related_integrations`.

### 2b. ES|QL: `MV_CONTAINS` (recommended)

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\" AND MV_CONTAINS(rule.related_integrations.package, \"aws\")\n| STATS rules = COUNT_DISTINCT(rule.id)"
}
```

### 2c. ES|QL: `==` (wrong for multi-valued fields, shown for comparison)

```esql
FROM security-rule-inventory-default
| WHERE run.id == "<run-id>" AND rule.related_integrations.package == "aws"
| STATS rules = COUNT_DISTINCT(rule.id)
```

Do not use this form for multi-valued fields. It can return a lower count than 2b (37 vs 144 for `endpoint`).

## Query 3: Rules by required field

`rule.required_fields` is a multi-valued `object` with `name`, `type`, and `ecs`. Filter on `rule.required_fields.name`. The same multi-value rule as Query 2 applies: ES|QL `==` returns 0 rules for `process.name` today, while `MV_CONTAINS` returns 100. Use `MV_CONTAINS` or the Query DSL `term`.

### 3a. Query DSL: `term`

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        { "term": { "rule.required_fields.name": "process.name" } }
      ]
    }
  },
  "aggs": {
    "rules": { "cardinality": { "field": "rule.id" } }
  }
}
```

### 3b. ES|QL: `MV_CONTAINS`

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\" AND MV_CONTAINS(rule.required_fields.name, \"process.name\")\n| STATS rules = COUNT_DISTINCT(rule.id)"
}
```

## Query 4: Rules by MITRE ATT&CK tactic or technique

`rule.threat` is a multi-valued `object`. Each entry has `framework`, `tactic` (`id`, `name`, `reference`), and `technique` (an array, which can be absent). `rule.threat.tactic.id` and `rule.threat.technique.id` are flattened to multi-valued keyword fields. Technique IDs are exact values: `T1059` does not match subtechniques such as `T1059.001`. Filter them separately if you need subtechniques.

### 4a. Tactic: Query DSL `term`

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        { "term": { "rule.threat.tactic.id": "TA0002" } }
      ]
    }
  },
  "aggs": {
    "rules": { "cardinality": { "field": "rule.id" } }
  }
}
```

### 4b. Tactic: ES|QL `MV_CONTAINS`

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\" AND MV_CONTAINS(rule.threat.tactic.id, \"TA0002\")\n| STATS rules = COUNT_DISTINCT(rule.id)"
}
```

### 4c. Technique: Query DSL `term`

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        { "term": { "rule.threat.technique.id": "T1059" } }
      ]
    }
  },
  "aggs": {
    "rules": { "cardinality": { "field": "rule.id" } }
  }
}
```

### 4d. Technique: ES|QL `MV_CONTAINS`

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\" AND MV_CONTAINS(rule.threat.technique.id, \"T1059\")\n| STATS rules = COUNT_DISTINCT(rule.id)"
}
```

## Query 5: Coverage counts and inventory summary

All queries filter on one `run.id`. Replace `<run-id>` with the value from Step 0.

### 5a. Counts by `source.kind` and `source.is_exclusion`

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\"\n| STATS docs = COUNT(*), rules = COUNT_DISTINCT(rule.id) BY source.kind, source.is_exclusion\n| SORT source.kind ASC"
}
```

### 5b. Counts by source pattern

Exclusion patterns (`is_exclusion: true`) appear as their own rows.

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\" AND source.kind != \"none\"\n| STATS docs = COUNT(*), rules = COUNT_DISTINCT(rule.id) BY source.pattern, source.is_exclusion\n| SORT rules DESC, source.pattern ASC\n| LIMIT 100"
}
```

### 5c. Counts by rule type

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\"\n| STATS rules = COUNT_DISTINCT(rule.id) BY rule.type\n| SORT rules DESC"
}
```

### 5d. Rules with no pattern (`source.kind == "none"`)

Lists rules that produced a `none` document. Today these are the machine learning rules, plus any rule whose source could not be resolved (for example a data view that no longer exists, or an ES|QL query with no `FROM`). Check the `rule.machine_learning_job_id` column to tell them apart.

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id == \"<run-id>\" AND source.kind == \"none\"\n| KEEP rule.id, rule.name, rule.type, rule.machine_learning_job_id\n| SORT rule.type ASC, rule.name ASC\n| LIMIT 100"
}
```

## Query 6: Track changes between runs

Compares two runs and lists each (rule, source pattern) pair that exists in only one of them. `added` means present in run B only. `removed` means present in run A only. Pairs present in both runs are not listed.

Limits:

- It compares rule-to-pattern pairs. It does not detect changes to other fields, such as severity or version, on rules present in both runs.
- Use the same `run.id` for both placeholders to check that the query runs. The result is then empty.

```console
POST _query
{
  "query": "FROM security-rule-inventory-default\n| WHERE run.id IN (\"<run-id-a>\", \"<run-id-b>\")\n| STATS in_a = MAX(CASE(run.id == \"<run-id-a>\", 1, 0)), in_b = MAX(CASE(run.id == \"<run-id-b>\", 1, 0)), name = MAX(rule.name.keyword) BY rule.id, source.kind, source.pattern, source.is_exclusion\n| WHERE in_a != in_b\n| EVAL change = CASE(in_a == 1, \"removed\", \"added\")\n| KEEP change, rule.id, name, source.kind, source.pattern, source.is_exclusion\n| SORT change ASC, name ASC\n| LIMIT 500"
}
```

## Query 7: Active vs zero-data patterns and enabled rules

Uses the count fields written by the workflow (`source.doc_count`, `source.has_data`, `source.count_window`, `source.count_status`). The counts cover the `count_window` the run used (default `24h`, or `all` for all-time). Every example is read-only.

Field behaviour:

- `source.has_data` is derived in the ingest pipeline from `source.doc_count` (`true` when the count is greater than 0). It is absent when the count is missing or failed.
- `source.doc_count` is the number of documents that match the concrete pattern in the window. It is not a rule count.
- Filter on `source.has_data == true` or `source.doc_count > 0` for active patterns. Do not rely on `source.has_data` alone when a count failed, because the field is absent in that case.
- `source.doc_count` is per pattern, not per rule, so the same value repeats on every rule document that shares the pattern. Use `MAX` when you aggregate it.

### 7a. Active patterns sorted by `doc_count`

```console
POST _query
{
  "query": "FROM security-rule-inventory-default | WHERE run.id == \"<run-id>\" AND source.has_data == true | STATS doc_count = MAX(source.doc_count), rules = COUNT_DISTINCT(rule.id) BY source.pattern, source.is_exclusion | SORT doc_count DESC"
}
```

Result on our 9.5.6 test cluster: 17 rows, which is 16 inclusion patterns plus the exclusion `-*elastic-cloud-logs-*` (13,127,792 documents, counted with the stripped pattern `*elastic-cloud-logs-*`). The `has_data == true` filter matches 246 rule-pattern documents, which cover 224 distinct rules.

### 7b. Enabled rules with zero data across all of their inclusion patterns

Lists rules that match no data in the `count_window`, where every inclusion pattern returned a count of 0. Exclusion patterns and `kind: "none"` documents are skipped. `rule.name` is a `text` field, so ES|QL groups on `rule.name.keyword`.

```console
POST _query
{
  "query": "FROM security-rule-inventory-default | WHERE run.id == \"<run-id>\" AND source.kind != \"none\" AND source.is_exclusion == false | STATS max_docs = MAX(source.doc_count), patterns = VALUES(source.pattern) BY rule.id, rule.name.keyword, rule.type, rule.severity | WHERE max_docs == 0 | SORT rule.type, rule.name.keyword | LIMIT 1000"
}
```

Result on our 9.5.6 test cluster: 72 rules. With the 224 rules that have data and the 19 `kind: "none"` ML rules, this accounts for all 315 enabled rules.

Caveat: `MAX` ignores nulls. A rule whose patterns are `[null, 0]` (one count failed, one returned 0) shows up here with `max_docs == 0`. Run 7c first, or add `AND source.count_status == "ok"` to the filter, if you need a strict "every count succeeded" list. This run had no count errors, so the result is unaffected.

### 7c. Patterns with count errors or no read access

Lists the patterns the run could not count, so their `has_data` is absent. `error` means the `_count` request failed; the workflow sets `on-failure: continue` per pattern, so one failed count does not stop the run. `unauthorized` means the privilege check found that the run user lacks `read` on the pattern, so the workflow did not count it.

```console
POST _query
{
  "query": "FROM security-rule-inventory-default | WHERE run.id == \"<run-id>\" AND source.count_status IN (\"error\", \"unauthorized\") | KEEP rule.id, rule.name.keyword, source.pattern, source.is_exclusion, source.count_status, source.count_window | SORT source.count_status, source.pattern ASC | LIMIT 100"
}
```

Result on our 9.5.6 test cluster: 0 rows (no count errors, and the run user could read every pattern).

## Query 8: Rules by resolved data source name

Each document also carries `resolved`, which the workflow fills by sending the rule's full pattern list, in order, to `GET _resolve/index`. Elasticsearch applies `-` exclusions the same way it does when the rule searches, so `resolved.data_sources` holds the data streams, standalone indices and aliases the rule would read at run time. The value repeats on every document of the rule.

Fields:

- `resolved.data_sources`: names that exist at run time and match the rule's list. Empty when nothing matches.
- `resolved.data_source_count`: number of names.
- `resolved.patterns`: the comma-joined list that was resolved.
- `resolved.status`: `ok`, `error` (the resolve request failed), `unauthorized` (the run user lacks `read` on at least one inclusion pattern), `remote_only` (every pattern is `cluster:pattern`), or `not_applicable` (no pattern, for example an ML rule).
- `resolved.remote_pattern_count`: remote patterns left out of the request. Remote patterns need cross-cluster search and are not resolved.

Use Query 1 (percolator) to ask about a name that does not exist yet, for example before onboarding an integration. Use Query 8 for what exists today.

### 8a. ES|QL: rules that read a data stream

```console
POST _query
{
  "query": "FROM security-rule-inventory-default | WHERE run.id == \"<run-id>\" AND MV_CONTAINS(resolved.data_sources, \"logs-aws.cloudtrail-default\") | STATS BY rule.id, rule.name.keyword, rule.type | SORT rule.name.keyword | LIMIT 1000"
}
```

### 8b. Query DSL: wildcard on the resolved names

The same field works in the dashboard search bar as KQL, for example `resolved.data_sources : logs-aws.cloudtrail*`.

```console
POST security-rule-inventory-default/_search
{
  "size": 0,
  "query": {
    "bool": {
      "filter": [
        { "term": { "run.id": "<run-id>" } },
        { "wildcard": { "resolved.data_sources": { "value": "logs-aws.cloudtrail*" } } }
      ]
    }
  },
  "aggs": { "rules": { "cardinality": { "field": "rule.id" } } }
}
```

### 8c. Rules whose patterns resolve to nothing

A rule with `resolved.status: ok` and `resolved.data_source_count: 0` has no data stream, index or alias to read after its exclusions apply. This differs from Query 7b, which uses document counts in the `count_window`: a data stream that exists but received nothing in the window counts as zero data in 7b and as a data source here.

`_resolve/index` leaves out indices the run user cannot read and returns no error. The workflow checks `read` on every pattern first and marks a rule with an unreadable inclusion pattern as `resolved.status: unauthorized`, so those rules do not appear here.

```console
POST _query
{
  "query": "FROM security-rule-inventory-default | WHERE run.id == \"<run-id>\" AND resolved.status == \"ok\" AND resolved.data_source_count == 0 | STATS BY rule.id, rule.name.keyword, rule.type, resolved.patterns | SORT rule.name.keyword | LIMIT 1000"
}
```

With the sample data, 8a returns the CloudTrail rule and 8c returns the Windows rule.
