# syntax=docker/dockerfile:1
# The preview e2e gate (claude-queue): `compose run --rm --no-deps e2e npx playwright test` against BASE_URL.
# The tag must match the exact @playwright/test version in package.json, so the bundled browsers fit.
FROM mcr.microsoft.com/playwright:v1.64.1-noble@sha256:2f05f8a734509a7b3f26a912639488ee08f58a7b292d14d62271bcff9038768f
ENV CI=1 NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false
USER pwuser
WORKDIR /home/pwuser/e2e
COPY --chown=pwuser:pwuser package.json package-lock.json ./
RUN npm ci
COPY --chown=pwuser:pwuser playwright.config.ts ./
COPY --chown=pwuser:pwuser tests ./tests
CMD ["npx", "playwright", "test"]
