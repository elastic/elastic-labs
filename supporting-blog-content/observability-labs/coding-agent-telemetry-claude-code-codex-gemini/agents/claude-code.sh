export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_LOGS_EXPORTER=otlp
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT="https://<deployment>.ingest.<region>.<provider>.elastic-cloud.com"
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=ApiKey <ingest-api-key>"
export OTEL_RESOURCE_ATTRIBUTES="data_stream.dataset=claude_code.events"
export OTEL_METRICS_INCLUDE_REPOSITORY=true
export OTEL_LOG_TOOL_DETAILS=1
