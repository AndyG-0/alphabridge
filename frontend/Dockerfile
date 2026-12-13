# syntax=docker/dockerfile:1
FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS build
WORKDIR /app
COPY package*.json .npmrc ./
RUN npm ci
COPY . .
ARG APP_VERSION=""
ARG GIT_SHA=""
ARG RELEASE_CHANNEL="dev"
RUN APP_VERSION="$APP_VERSION" GIT_SHA="$GIT_SHA" RELEASE_CHANNEL="$RELEASE_CHANNEL" npm run build

FROM nginxinc/nginx-unprivileged:alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
# Pull Alpine security fixes published after the base image was built (brotli, curl).
USER root
RUN apk upgrade --no-cache
USER nginx
COPY --from=build --chown=nginx:nginx /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
ARG APP_VERSION=""
ARG GIT_SHA=""
ARG BUILD_DATE=""
LABEL org.opencontainers.image.title="AlphaBridge frontend" \
      org.opencontainers.image.description="AlphaBridge web app (nginx, proxies /api to the backend)" \
      org.opencontainers.image.source="https://github.com/AndyG-0/alphabridge" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_DATE}"
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1
