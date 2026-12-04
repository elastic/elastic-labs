# Real user monitoring with OpenTelemetry: sampling lab

Companion files for the Observability Labs blog post "88% less data: Sampling real user monitoring with OpenTelemetry".

The lab runs three copies of the Bean Box shop, each with a different EDOT Browser setup, behind one nginx proxy that forwards browser OTLP exports to an EDOT Collector. A Playwright driver replays the same simulated visitors against all three, and the analysis scripts compare records, storage and Core Web Vitals percentiles.

Tested with Elastic Cloud Hosted 9.5.7 (Enterprise license), `@elastic/opentelemetry-browser` 1.0.0, EDOT Collector 9.5.7, `@elastic/opentelemetry-node` 1.x, Playwright 1.64.1, Docker Desktop on macOS (arm64).

The app image installs EDOT Browser in its own folder (`/opt/edot-browser`) and copies the prebuilt bundle to `static/`. Installed next to EDOT Node.js, the two would share OpenTelemetry packages and the server would stop exporting traces. Set `EDOT_BROWSER_VERSION` as a build argument to try another version.

## Layout

| Path | What it is |
| --- | --- |
| `app/` | Bean Box (Node.js, no framework). `RUM_MODE` = `full`, `sampled`, `lean` or `off` picks the EDOT Browser setup (`lean` uses `disableInstrumentations` and keeps only `navigation-timing`, `web-vitals` and `errors`); `RUM_SAMPLE_RATE` sets the session sample rate; `RUM_PAGE_ATTR=1` adds `app.page.template` as a resource attribute. `POST /__chaos` (bearer `CHAOS_TOKEN`) turns failures on and off. |
| `nginx/nginx.conf` | Ports 8081-8083 serve the three copies and proxy `/otlp/` to the collector with the bearer token. `probe.conf` does the same for the fourth copy on 8084. |
| `collector/otel.yml` | EDOT Collector: OTLP/HTTP with `bearertokenauth`, `elasticsearch` exporter with its default OpenTelemetry-native mapping (no `mapping.mode`, which EDOT Collector 9.5.7 and later reject) and a `sending_queue` of 1,000 requests. With the default queue of 10, browser exports wait for the queue and visitors leave before the collector answers, so data is lost. The `transform/namespace` processor is lab-only: it routes each setup to its own data stream namespace (`rumfull`, `rumsampled`, `rumlean`, `beanboxapi`) so storage can be measured per setup. |
| `elasticsearch/logs-otel@custom.json` | Component template that maps `browser.web_vital.value` and `.delta` as `double`. Apply it before sending data. |
| `docker-compose.yml` | The three shop copies, nginx and the collector. |
| `docker-compose.probe.yml` | The fourth copy used for the blind-spot tests and the page-template CLS test. |
| `traffic/visit.mjs` | Playwright driver. Seeded visitor plans (device profile, path) so every setup gets the same visitors. `--seed` picks the plans, `--linger` (default 5000 ms) keeps the last page open so EDOT Browser can send its last export, and `--adblock` loads Ghostery's prebuilt ads and tracking lists. |
| `blindspots.sh` | Runs the control, ad blocker, 502 page, missing bundle and early error tests against the probe copy. |
| `analysis/analyze.py` | Records per setup, storage (`_stats` after force merge), OTLP requests and bytes from the nginx log, Web Vitals percentiles, and a 10%-of-sessions resample of the full setup. |
| `analysis/segments.py` | Same percentiles split by `browser.mobile`, with the resample per segment. `--setups full=<data stream>`, `--service` and `--rate` point it at your own data. |
| `analysis/segment_flip.py` | How often a session sample still shows a segment's regression. Defaults to the probe's mobile home page CLS; `--stream`, `--service`, `--page`, `--mobile`, `--vital`, `--threshold` and `--rate` change it. |

## Run it

1. Copy `.env.example` to `.env` and fill in `ES_URL`, `ES_API_KEY`, `COLLECTOR_TOKEN` and `CHAOS_TOKEN`. The collector only writes, but the mapping step, the rollover, the force merge and the clean up need more. One API key with these privileges covers the whole lab:

   ```json
   {
     "rum-lab": {
       "cluster": ["manage_index_templates", "monitor"],
       "indices": [{
         "names": ["logs-*", "traces-*", "metrics-*"],
         "privileges": ["create_doc", "auto_configure", "read", "manage", "delete"]
       }]
     }
   }
   ```

   Pass it as `role_descriptors` to [`POST /_security/api_key`](https://www.elastic.co/docs/api/doc/elasticsearch/operation/operation-security-create-api-key).
2. Apply the mapping:

   ```bash
   set -a; source .env; set +a
   curl -X PUT "$ES_URL/_component_template/logs-otel@custom" \
     -H "Authorization: ApiKey $ES_API_KEY" -H 'Content-Type: application/json' \
     -d @elasticsearch/logs-otel@custom.json
   ```

3. Start the stack: `docker compose up -d --build` (and `docker compose -f docker-compose.yml -f docker-compose.probe.yml up -d --build` for the probe copy).
4. Install the driver and run traffic. The article's run used 3 workers for 360 minutes:

   ```bash
   cd traffic && npm ci && npx playwright install chromium
   mkdir -p ../evidence
   node visit.mjs --minutes 360 --workers 3 --log ../evidence/visits-main.ndjson
   ```

   Write down the UTC start and end of the run: the analysis takes them as `--start` and `--end`.

5. Analyze (Python 3.9+, `uv` or `pip install requests`):

   ```bash
   cd analysis
   uv run --with requests python analyze.py --visits <visits.ndjson> --nginx ../logs/access.log \
     --start <run start> --end <run end> --out results.json --forcemerge --bootstrap 1000
   uv run --with requests python segments.py --start <run start> --end <run end> --out segments.json
   ```

## Page template test and fix (probe copy)

The probe copy (port 8084) sends `app.page.template` and runs the CLS test from the post. Start it with the probe compose file, then run 30 minutes with the promo banner unreserved and 30 minutes with the fix:

```bash
set -a; source .env; set +a
chaos() { curl -s -X POST localhost:8084/__chaos -H "Authorization: Bearer $CHAOS_TOKEN" -d "$1"; }
chaos '{"promo_reserved":false}'   # the bug: the banner shifts the home page
(cd traffic && node visit.mjs --targets probe=http://localhost:8084 --minutes 30 --workers 2 --seed 60000 --log ../evidence/page-template.ndjson)
chaos '{"promo_reserved":true}'    # the fix: the page reserves the banner's space
(cd traffic && node visit.mjs --targets probe=http://localhost:8084 --minutes 30 --workers 2 --seed 60000 --log ../evidence/promo-fix.ndjson)
```

Run the post's Web Vitals query in Discover on each window, and `segment_flip.py --start <unfixed start> --end <unfixed end> --out segment-flip.json` for the sampling test. `./blindspots.sh` runs the blind-spot tests on the same copy and writes each test's window to `evidence/blindspots/`.

## Notes

Headless Chromium with CDP network emulation adds latency after the response starts, so lab TTFB reflects server time only. LCP and FCP include the emulated latency and bandwidth.

## Clean up

`docker compose -f docker-compose.yml -f docker-compose.probe.yml down -v`, then delete the `logs-generic.otel-rum*`, `traces-generic.otel-rum*` and `traces-generic.otel-beanboxapi` data streams, the probe's documents in `logs-generic.otel-default` and `traces-generic.otel-default` (service names `bean-box-web-probe` and `bean-box-api-probe`) and, if you don't want it, the `logs-otel@custom` component template.
