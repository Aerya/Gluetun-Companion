# Gluetun Companion

[Français](README.md) · [English](README.en.md) · [Wiki](https://github.com/Aerya/Gluetun-Companion/wiki/Home) · [Docker Compose](docker-compose.yml) · [Detailed guide](docs/Guide.en.md)

[![Build](https://github.com/Aerya/Gluetun-Companion/actions/workflows/docker-publish.yml/badge.svg?branch=main)](https://github.com/Aerya/Gluetun-Companion/actions/workflows/docker-publish.yml)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](https://github.com/Aerya/Gluetun-Companion/pkgs/container/gluetun-companion)

Manage [Gluetun](https://github.com/qdm12/gluetun) from a web interface. Compare VPN servers, select a WireGuard or OpenVPN exit and track live tunnel throughput.

![Live traffic with per-app hover details](docs/images/live-en.png)

## Quick start

1. Check that Gluetun is running and its HTTP proxy is reachable from Companion.
2. Adapt [docker-compose.yml](docker-compose.yml) to your host. Set the Gluetun container name, proxy port, volume paths and a persistent secret generated with `openssl rand -hex 32`.
3. Deploy the Companion stack, open web port **8765** on your trusted network and create your account. Check access under **Getting started** before running a test.

Keep the Docker socket proxy on a private network reserved for Companion. The example enables `EXEC` to read Gluetun counters. This permission also allows command execution. Reserve the host port for temporary tests (8766 by default).

[Installation](https://github.com/Aerya/Gluetun-Companion/wiki/Quick-start) · [Compatibility](https://github.com/Aerya/Gluetun-Companion/wiki/Compatibility) · [Security](https://github.com/Aerya/Gluetun-Companion/wiki/Security) · [Unraid](templates/unraid/README.md)

## What can I do with Companion?

| Goal | Where to look |
| --- | --- |
| Compare speed, latency and stability | Servers and test history |
| Automate switching or rotate exits | Profiles, rotation pools and schedules |
| Understand downloads and uploads | Traffic, from live rates to monthly volumes |
| Monitor remotely | API, Prometheus, Grafana and notifications |

## Resuming benchmarks after an update

If Companion restarts after selecting servers, it automatically resumes the full benchmark in the original order. With 22 of 50 measurements saved, it measures server 23 next. Earlier results still count toward the final ranking.

Keep the `/data` volume across updates. If a measurement was interrupted before being saved, Companion retries it. It skips servers that are no longer eligible. It never restarts a deliberately stopped benchmark or an older cycle without saved progress. Quick benchmarks and continuous observation work as before.

## How can I check tunnel quality?

In **Settings → VPN traffic**, enable latency monitoring and select a public target that replies to ping (default `1.1.1.1`). **Traffic** shows latency, jitter and packet loss live and over 1 hour, 24 hours, 7 days or 30 days. Each batch of 30 pings releases its Docker connection as soon as it ends, even if you stop monitoring mid-batch. [How it works and required permissions](docs/VPN-traffic.md#tunnel-latency).

Run **Quick benchmark** on the dashboard to measure download and upload speeds without switching servers, including with `VPN_SERVICE_PROVIDER=custom` and a `wg0.conf` file. A failed upload leaves the download result intact. Companion requests 25 MB at a time from Cloudflare and retries with 10 MB after an HTTP 403.

Thanks to [CrispCrew](https://github.com/CrispCrew/Gluetun-Companion) for tunnel monitoring, custom profile support, upload measurement and smaller Cloudflare requests.

## Which app is using the VPN?

Choose the level of detail in **Settings → VPN traffic**. Tunnel totals are available independently.

- **Local containers** — eBPF identifies apps and TCP or UDP transport on compatible hosts.
- **Proxy clients and gateways** — extended accounting uses visible sources and existing counters, including Hydranos.
- **Remote apps** — the built-in relay assigns an HTTP proxy port to each app. It is off by default and needs no agent, SSH access or extra container. Configure each app to use its assigned port.

[Configure ports and understand counters](docs/VPN-traffic.md) · [Mobile view](docs/images/mobile-en.png)

![Totals, protocols and per-interval app details](docs/images/traffic-en.png)

*Screenshots use demonstration data.*

## Project

Beta, primarily tested with AirVPN and WireGuard. Feedback on OpenVPN and custom profiles is welcome. See the guide for validation, contributions and AI-assisted development.

[Illustrated walkthrough](https://upandclear.org/2026/06/16/gluetun-companion-interface-web-pour-piloter-automatiquement-vos-serveurs-vpn-wireguard-et-openvpn-dans-gluetun/) · [Issues](https://github.com/Aerya/Gluetun-Companion/issues) · [AirVPN (affiliate link)](https://airvpn.org/?referred_by=483746) · [Licence](LICENSE)
