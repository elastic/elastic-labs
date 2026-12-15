# ES|QL logical views: sample data and views

Sample data and view definitions for the Elasticsearch Labs blog series on ES|QL logical views:

1. *ES|QL logical views are GA in Elasticsearch 9.6*
2. *Query planning in logical views*
3. *Executing nested and branched logical views*

All three posts use the same scenario: a platform team that looks after six services, with logs spread over several index families. Loading this data lets you run every query in the posts and get the same results.

The data is synthetic. It was generated for these posts and describes no real system.

## Requirements

- Elasticsearch 9.6 or later, or an Elastic Cloud Serverless project. The views use features that became generally available in 9.6, so some of them can't be created on earlier versions.
- Python 3.8 or later. The loader uses only the standard library.
- A user or API key that can create indices, index documents and create views.

## Load the data

Clone this repository, then run the loader from this directory with the URL of your cluster and an API key:

```sh
cd supporting-blog-content/esql-logical-views
python3 load_data.py --url "<elasticsearch-url>" --api-key "<encoded-api-key>"
```

Or with a username and password:

```sh
python3 load_data.py --url "<elasticsearch-url>" --user "<username>" --password "<password>"
```

The loader creates the indices, loads the CSV files, creates the views, and then runs one query to check the result:

```
Checking the result
  FROM all_logs | STATS count = COUNT() BY level
     10810  INFO
      1744  WARN
      1607  ERROR
Done: 14167 rows in 19 indices, and 9 views.
```

### Options

| Option | Environment variable | Description |
|---|---|---|
| `--url` | `ES_URL` | Elasticsearch URL. Defaults to `http://localhost:9200`. |
| `--api-key` | `ES_API_KEY` | Encoded API key. |
| `--user`, `--password` | `ES_USER`, `ES_PASSWORD` | Basic authentication, used when no API key is given. |
| `--insecure` | | Skip TLS certificate checks, for a local cluster with a self-signed certificate. |
| `--recreate` | | Delete this data set's indices and views if they exist, then load them again. |
| `--delete` | | Delete this data set's indices and views, and load nothing. |

If any of the indices or views already exist, the loader stops without changing anything, unless you pass `--recreate`.

## What gets created

### Indices

| Index pattern | Indices | Rows | Fields | Services |
|---|---:|---:|---|---|
| `app-events-2026-01` … `-11` | 11 | 2,905 | `@timestamp`, `level`, `msg`, `service` | orders-api, billing-api, auth-api |
| `auth-events-2026-q1` … `q4` | 4 | 2,852 | same | auth-api |
| `nginx-access-2026` | 1 | 2,734 | `@timestamp`, `http.response.status_code`, `msg`, `service` | web-frontend |
| `apache-access-2026` | 1 | 2,883 | same | web-backend |
| `cdn-events-2026` | 1 | 2,787 | `@timestamp`, `level`, `msg`, `service` | cdn-edge |
| `service_teams` | 1 | 6 | `service`, `team`, `escalation` | lookup index for `LOOKUP JOIN` |

The events cover January to November 2026. Three incidents are hidden in them, on March 17, July 8 and October 21.

The CSV files are in [`data`](data), one per index, and the mappings are in [`mappings`](mappings).

### Views

The view definitions are in [`views`](views), one file per view.

| View | What it does |
|---|---|
| `app_tier` | Union of the application and auth indices. |
| `web_tier` | The web access logs, with the HTTP status code translated to a `level`. |
| `all_logs` | `app_tier`, `web_tier` and the CDN index together. |
| `error_summary` | Errors per service, from `all_logs`. |
| `errors_by_team` | `error_summary` joined to `service_teams` and rolled up by team. |
| `all_issues` | Warnings and errors only, filtered after the branches. |
| `all_tiers` | Every view whose name ends in `_tier`, using `SET wildcards_match_views = true`. |
| `error_hotspots` | The three worst days and the three noisiest services, using `FORK`. |
| `hot_services` | All logs for services with more than 200 errors, using an `IN` subquery. |

## Try it

Run these in the ES|QL editor in Discover, or in Dev Tools:

```esql
FROM all_logs
| STATS count = COUNT() BY level
```

```esql
FROM error_hotspots
| KEEP _fork, errors, day, service
| SORT _fork, errors DESC
```

```esql
FROM all_issues
| WHERE level == "ERROR" AND @timestamp >= "2026-10-21" AND @timestamp < "2026-10-22"
| STATS errors = COUNT() BY service, msg
| SORT errors DESC, service
```

## Clean up

```sh
python3 load_data.py --url "<elasticsearch-url>" --api-key "<encoded-api-key>" --delete
```

This deletes only the indices and views listed above.
