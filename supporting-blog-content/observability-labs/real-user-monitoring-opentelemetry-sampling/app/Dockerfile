FROM node:24-slim
WORKDIR /app
COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund
# EDOT Browser is a static file for the page. Install it on its own, so its OpenTelemetry
# packages don't mix with the ones EDOT Node.js uses for the server (that breaks server tracing).
ARG EDOT_BROWSER_VERSION=1.0.0
RUN npm install --prefix /opt/edot-browser --no-audit --no-fund "@elastic/opentelemetry-browser@${EDOT_BROWSER_VERSION}"
COPY . .
# Serve the prebuilt EDOT Browser bundle from the app's own origin
RUN cp /opt/edot-browser/node_modules/@elastic/opentelemetry-browser/build/elastic-otel-browser.min.js static/
EXPOSE 8080
CMD ["npm", "start"]
