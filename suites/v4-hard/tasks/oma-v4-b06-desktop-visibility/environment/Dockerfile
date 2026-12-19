FROM node:24@sha256:14078204b6bb268c107ceff6d3c43f45a888105e5c2b18b14c32b3409d93a1b0
USER root
ENTRYPOINT []
CMD ["sleep","infinity"]
RUN useradd -m -s /bin/bash omarchy
ADD go-linux-amd64.tar.gz /opt/go/
ENV GOROOT=/opt/go PATH=/opt/go/bin:$PATH GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off GOTELEMETRY=off GOFLAGS="-mod=vendor -buildvcs=false -p=2" GOMAXPROCS=2 HOME=/home/omarchy
WORKDIR /home/omarchy/elephant
ADD vendor.tar.gz ./
COPY --chown=omarchy:omarchy elephant/ ./
RUN --mount=type=cache,target=/home/omarchy/.cache/go-build,uid=1001,gid=1001 chown omarchy:omarchy . && runuser -u omarchy -- go build -trimpath -o /tmp/elephant ./cmd/elephant && runuser -u omarchy -- go build -trimpath -buildmode=plugin -o /tmp/desktopapplications.so ./internal/providers/desktopapplications && runuser -u omarchy -- go test -vet=off -run '^$' ./internal/providers/desktopapplications && rm -f /tmp/elephant /tmp/desktopapplications.so
