ARG BUILDPLATFORM=linux/amd64

# Stage 1 — conserve le tag officiel comme référence de version. Dependabot et
# le workflow Trivy peuvent ainsi continuer à le mettre à jour automatiquement.
FROM --platform=$BUILDPLATFORM docker:29.10.2-cli AS docker-release

# Stage 2 — recompile la même version du Docker CLI avec la stdlib Go corrigée.
# L'image officielle 29.6.1-cli embarque Go 1.26.4 (CVE-2026-39822). La version
# exacte du CLI est lue depuis l'image officielle pour éviter un second pin.
FROM --platform=$BUILDPLATFORM golang:1.27.5-alpine AS docker-bin

# eMudhra: refresh both the CA sources and the generated bundle.
RUN apk add --no-cache --upgrade ca-certificates ca-certificates-bundle \
    && update-ca-certificates

ARG TARGETOS=linux
ARG TARGETARCH

RUN apk add --no-cache bash git
COPY --from=docker-release /usr/local/bin/docker /tmp/docker-reference
RUN DOCKER_CLI_VERSION="$(/tmp/docker-reference --version | awk '{gsub(",", "", $3); print $3}')" \
    && git clone --depth 1 --branch "v${DOCKER_CLI_VERSION}" \
       https://github.com/docker/cli.git /src

WORKDIR /src
RUN cp vendor.mod go.mod \
    && cp vendor.sum go.sum \
    && go mod edit -require=google.golang.org/grpc@v1.82.1 \
    && go mod tidy \
    && GOFLAGS=-mod=mod CGO_ENABLED=0 GOOS="${TARGETOS}" GOARCH="${TARGETARCH:-amd64}" \
      GO_STRIP=1 TARGET=/out \
      ./scripts/build/binary \
    && cp "$(readlink -f /out/docker)" /out/docker-cli

# Stage 3 — compile docker compose avec les dépendances Go patchées.
# docker/compose v5.1.4 est la dernière release upstream disponible, mais son
# binaire précompilé embarque encore des dépendances vulnérables. On garde donc
# la même version fonctionnelle de Compose, recompilée avec les versions
# corrigées signalées par Trivy.
FROM --platform=$BUILDPLATFORM golang:1.27.5-alpine AS compose-bin

# eMudhra: refresh both the CA sources and the generated bundle.
RUN apk add --no-cache --upgrade ca-certificates ca-certificates-bundle \
    && update-ca-certificates

ARG TARGETOS=linux
ARG TARGETARCH
ARG COMPOSE_VERSION=v5.1.4

RUN apk add --no-cache git \
    && git clone --depth 1 --branch "${COMPOSE_VERSION}" https://github.com/docker/compose.git /src

WORKDIR /src
RUN go mod edit -require=github.com/containerd/containerd/v2@v2.2.5 \
    && go mod edit -require=google.golang.org/grpc@v1.82.1 \
    && go mod tidy \
    && CGO_ENABLED=0 GOOS="${TARGETOS}" GOARCH="${TARGETARCH:-amd64}" \
       go build -trimpath -tags e2e \
         -ldflags "-w -X github.com/docker/compose/v5/internal.Version=${COMPOSE_VERSION}" \
         -o /out/docker-compose ./cmd

# Collecteur facultatif. Seul le binaire statique rejoint Companion.
FROM --platform=$BUILDPLATFORM golang:1.27.5-alpine AS traffic-bin
ARG TARGETARCH
RUN apk add --no-cache clang linux-headers libbpf-dev
WORKDIR /src
COPY traffic-agent/go.mod traffic-agent/go.sum ./
RUN go mod download
COPY traffic-agent/ ./
RUN clang -target bpfel -O2 -g -c bpf/count.c -o count.o \
    && clang -target bpfel -O2 -g -c bpf/proxy.c -o proxy.o \
    && CGO_ENABLED=0 GOOS=linux GOARCH="${TARGETARCH:-amd64}" \
       go build -trimpath -ldflags="-s -w" -o /gc-count .

# Image finale
FROM python:3.15-slim

# eMudhra: refresh the OS trust store for this security update.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copie uniquement le Docker CLI recompilé (pas de daemon, containerd ou runc).
COPY --from=docker-bin /out/docker-cli /usr/local/bin/docker

# Plugin docker compose recompilé depuis la source avec les dépendances patchées.
COPY --from=compose-bin /out/docker-compose /usr/local/lib/docker/cli-plugins/docker-compose

COPY --from=traffic-bin /gc-count /usr/local/bin/gc-count

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

VOLUME ["/data"]
EXPOSE 8765

CMD ["gunicorn", "--bind", "0.0.0.0:8765", "--workers", "1", "--threads", "4", "--timeout", "120", "run:app"]
