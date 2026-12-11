# Keep the official Caddy runtime and module set; rebuild the same release with
# patched dependencies until the upstream binary incorporates these versions.
# Digests identify reviewed private-release inputs, not live deployment pins.
FROM caddy:2-builder-alpine@sha256:eb9c50343f779a125fd9d5fc3fbafcde2bafb6d61454af0bdad174f3a4eb6ae6 AS build
ENV GOTOOLCHAIN=local \
    GOMAXPROCS=2 \
    GOFLAGS=-p=2
# Use the certificate migration already accepted by upstream Caddy (8368).
RUN xcaddy build v2.11.9 \
    --replace github.com/smallstep/certificates=github.com/smallstep/certificates@v0.30.3-0.20261105213751-6d5a251fbe01 \
    --replace go.step.sm/crypto=go.step.sm/crypto@v0.92.0 \
    --replace github.com/smallstep/cli-utils=github.com/smallstep/cli-utils@v0.13.0 \
    --replace github.com/go-jose/go-jose/v4=github.com/go-jose/go-jose/v4@v4.1.9 \
    --replace golang.org/x/net=golang.org/x/net@v0.65.0 \
    --replace github.com/klauspost/compress=github.com/klauspost/compress@v1.20.2 \
    --replace github.com/go-chi/chi/v5=github.com/go-chi/chi/v5@v5.5.0 \
    --replace go.opentelemetry.io/otel=go.opentelemetry.io/otel@v1.48.0 \
    --replace go.opentelemetry.io/otel/sdk=go.opentelemetry.io/otel/sdk@v1.48.0 \
    --replace go.opentelemetry.io/otel/sdk/log=go.opentelemetry.io/otel/sdk/log@v1.48.0 \
    --replace go.opentelemetry.io/otel/trace=go.opentelemetry.io/otel/trace@v1.48.0 \
    --replace go.opentelemetry.io/otel/log=go.opentelemetry.io/otel/log@v1.48.0 \
    --replace go.opentelemetry.io/otel/metric=go.opentelemetry.io/otel/metric@v1.48.0 \
    --replace go.opentelemetry.io/otel/sdk/metric=go.opentelemetry.io/otel/sdk/metric@v1.48.0

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
RUN apk upgrade --no-cache
COPY --from=build /usr/bin/caddy /usr/bin/caddy
RUN setcap cap_net_bind_service=+p /usr/bin/caddy \
    && caddy version
