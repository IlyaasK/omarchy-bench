FROM omarchy-sandbox:4.6
USER root
ADD go-1.27.1-linux-x64.tar.gz /opt/go/
ENV PATH="/opt/go/bin:${PATH}" GOROOT=/opt/go GOMAXPROCS=2 GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOFLAGS=-mod=vendor CGO_ENABLED=0
ENV HOME=/home/omarchy
WORKDIR /home/omarchy/yay
COPY --chown=omarchy:omarchy yay/ ./
ADD --chown=omarchy:omarchy vendor.tar.gz ./
USER omarchy
RUN --mount=type=cache,target=/home/omarchy/.cache/go-build,uid=1000,gid=1000 go build -buildvcs=false -o /tmp/build-check . && rm /tmp/build-check && go test -run "^$" ./pkg/query
USER root
RUN chown omarchy:omarchy .
ENTRYPOINT []
CMD ["sleep", "infinity"]
