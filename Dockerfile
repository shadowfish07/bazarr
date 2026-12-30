FROM scratch AS npmcache

FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/ ./
RUN --mount=type=cache,target=/root/.npm,from=npmcache \
    npm ci --prefer-offline --no-audit --no-fund && npm run build

# Retain LinuxServer's entrypoint, dependencies, /config and PUID/PGID handling.
FROM lscr.io/linuxserver/bazarr:latest
COPY --link --chmod=u=rwX,go=rX --exclude=frontend . /app/bazarr/bin/
COPY --link --chmod=u=rwX,go=rX --from=ui /ui/build/ /app/bazarr/bin/frontend/build/
