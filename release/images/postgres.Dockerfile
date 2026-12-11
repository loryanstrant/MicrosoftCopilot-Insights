# Preserve PostgreSQL 16 and its official entry point. Only rebuild the bundled
# privilege-switching helper with a maintained Go compiler.
# Digests identify reviewed private-release inputs, not live deployment pins.
FROM golang:1.27-alpine@sha256:cf2fc05a29c7c40e7e14c6528ed5ca016d2b82daa1104c8004d9679589c7ed4d AS gosu-build
ENV GOTOOLCHAIN=local \
    CGO_ENABLED=0
WORKDIR /src
# gosu 1.20, resolved to the upstream tag's commit; verify before extraction.
ADD --checksum=sha256:2b70da8a5480fafedc16bb1fc91b572f064d03df736cbd91a616af2f1b66ab51 https://codeload.github.com/tianon/gosu/tar.gz/29b939aa5bd4dc588af765b8248f6e39150d2565 /src/gosu.tar.gz
RUN tar -xzf gosu.tar.gz --strip-components=1 \
    && go mod download \
    && go mod verify \
    && go build -mod=readonly -trimpath -o /gosu .

FROM postgres:16-alpine@sha256:38fc304aa5b136f221507ef048367b45c83eb46f171b72bb944de128966a79d6
RUN apk upgrade --no-cache
COPY --from=gosu-build --chmod=0755 /gosu /usr/local/bin/gosu
RUN gosu --version \
    && test "$(gosu postgres id -u)" = "$(id -u postgres)"
