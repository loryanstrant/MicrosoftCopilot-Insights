# Same crane release and CLI, rebuilt with patched Go and compression code.
# Digest pins identify reviewed private-package inputs, not live deployment pins.
FROM golang:1.27-alpine@sha256:cf2fc05a29c7c40e7e14c6528ed5ca016d2b82daa1104c8004d9679589c7ed4d AS build
ENV GOTOOLCHAIN=local \
    CGO_ENABLED=0 \
    GOMAXPROCS=2 \
    GOFLAGS=-p=2
WORKDIR /src
# v0.22.1, resolved from the upstream tag and verified before extraction.
ADD --checksum=sha256:b3f8abacfba9f69113a5f9c90accc2e27b4bfc4a01c52efd89c354f130982344 https://codeload.github.com/google/go-containerregistry/tar.gz/8a72a424fdecb4caa14f2d525e5d2503331442b5 /src/crane.tar.gz
RUN tar -xzf crane.tar.gz --strip-components=1 \
    && go get github.com/klauspost/compress@v1.20.2 \
    && go mod download \
    && go mod verify \
    && mkdir /out \
    && GOOS=windows GOARCH=amd64 go build -mod=readonly -trimpath -buildvcs=false \
       -ldflags='-X github.com/google/go-containerregistry/cmd/crane/cmd.Version=v0.22.1 -X github.com/google/go-containerregistry/pkg/v1/remote/transport.Version=v0.22.1' \
       -o /out/crane.exe ./cmd/crane \
    && go version -m /out/crane.exe > /out/crane-go-version.txt \
    && go list -mod=readonly -m -json all > /out/crane-modules.json \
    && cp LICENSE /out/crane-LICENSE.txt \
    && cp go.mod /out/crane-go.mod \
    && cp go.sum /out/crane-go.sum \
    && printf "%s\n" "Private-package rebuild of crane v0.22.1: Go 1.27.5, compress v1.20.2; go.mod and go.sum updated from upstream source." > /out/crane-CHANGES.txt

FROM scratch AS artifact
COPY --from=build /out/ /
