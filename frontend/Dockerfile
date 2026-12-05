# syntax=docker/dockerfile:1

# ---- build stage -------------------------------------------------------------------------
FROM node:24-alpine AS build
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .
# Base URL of the REST API baked into the bundle (relative = same origin, proxied by nginx).
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
# The root package.json (the single version source) is outside this build context, so pass its
# version in: --build-arg APP_VERSION=<root version>. Empty falls back to frontend/package.json.
ARG APP_VERSION=
ENV APP_VERSION=${APP_VERSION}
# Environment name written to every access-log line.
ARG APP_ENV=production
RUN npm run build \
 && printf 'set $app_version "%s";\nset $app_env "%s";\n' \
      "$(node -p "require('./dist/health.json').version")" "$APP_ENV" > /app/app-meta.conf

# ---- runtime stage -----------------------------------------------------------------------
FROM nginx:1.31-alpine AS runtime

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/app-meta.conf /etc/nginx/app-meta/app-meta.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1/healthz || exit 1
