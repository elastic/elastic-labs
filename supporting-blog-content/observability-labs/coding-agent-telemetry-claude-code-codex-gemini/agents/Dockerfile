# Clean workstation with the three coding agents and no prior configuration.
FROM node:24-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends git python3 ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
ARG CLAUDE_CODE_VERSION=2.1.346
ARG CODEX_VERSION=0.177.4
ARG GEMINI_CLI_VERSION=0.73.0
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} \
    @openai/codex@${CODEX_VERSION} @google/gemini-cli@${GEMINI_CLI_VERSION} && npm cache clean --force
RUN useradd -m -s /bin/bash dev
USER dev
WORKDIR /home/dev/src
