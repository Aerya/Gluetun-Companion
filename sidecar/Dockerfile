FROM python:3.15-slim

# eMudhra: refresh the OS trust store for this security update.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ARG TARGETARCH=amd64

RUN apt-get update && apt-get install -y --no-install-recommends \
        iperf3 \
        iputils-ping \
        dnsutils \
        curl \
    && case "${TARGETARCH}" in \
         amd64) LS_ARCH=linux_amd64 ; OK_ARCH=linux-x86_64 ;; \
         arm64) LS_ARCH=linux_arm64 ; OK_ARCH=linux-aarch64 ;; \
         *)     LS_ARCH=linux_amd64 ; OK_ARCH=linux-x86_64 ;; \
       esac \
    && curl -fsSL "https://github.com/librespeed/speedtest-cli/releases/download/v1.0.13/librespeed-cli_1.0.13_${LS_ARCH}.tar.gz" \
       | tar -xz -C /usr/local/bin librespeed-cli \
    && chmod +x /usr/local/bin/librespeed-cli \
    && curl -fsSL "https://install.speedtest.net/app/cli/ookla-speedtest-1.2.0-${OK_ARCH}.tgz" \
       | tar -xz -C /usr/local/bin speedtest \
    && chmod +x /usr/local/bin/speedtest \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py public_ips.py ./

EXPOSE 8766
CMD ["gunicorn", "--bind", "0.0.0.0:8766", "--timeout", "300", "--workers", "1", "app:app"]
