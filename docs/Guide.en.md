# Detailed guide · Gluetun Companion

[README](../README.en.md) · [VPN traffic](VPN-traffic.md) · [Wiki](https://github.com/Aerya/Gluetun-Companion/wiki/Home)

## Features

- sidecar or Gluetun HTTP proxy benchmarks;
- WireGuard and OpenVPN, multi-provider profiles and custom configurations;
- automatic selection and switching based on throughput, stability, history and usage profile;
- rotation pools, failover and intelligent selection for large catalogues;
- tracker discovery and control from qBittorrent or rTorrent;
- provider, native Gluetun or custom port forwarding, with client synchronization;
- management and recreation of Docker containers attached to Gluetun, including services from other Compose stacks;
- live real VPN tunnel traffic (rates, volumes, hourly, daily and monthly history);
- Discord/Apprise notifications, REST API, Prometheus and Grafana;
  Server changes detected after an external Gluetun recreation or a reconnect are also notified when "Automatic or external switch" is enabled. The message distinguishes these events from Companion switches; the first observation and switches already recorded do not generate an additional notification.
- Unraid/DockerMan support.

### Prioritizing stability

Choose the switching profile in Settings. Balanced remains the default. At 90% its slider applies 90% of the computed download penalty. Historical ranking now includes that penalty. Dots summarize all history, rankings use the scoring window and automatic switching evaluates current cycle candidates.

- **Stability First** assigns 40% to probe failures, 35% to jitter, 15% to involuntary reconnects and 10% to download speed.
- **Custom** normalizes weights for these four metrics plus upload and latency. For both profiles a metric earns half credit at 100 Mbps, 50 ms latency, 15 ms jitter, 1% failures or one reconnect. These profiles replace the penalty and download history sliders.

Both profiles support inclusive jitter and failure limits. Leave blank to disable a limit. Enter 0 to require zero failures. The sidecar measures failed TCP connections as a proxy for network loss. Missing required measurements or exceeded limits exclude a server. With no eligible candidate, the benchmark skips switching. Scheduled rotations, emergency failover and manual switches remain independent.

The dashboard shows what’s new once per browser in the selected interface language. Click the megaphone to reopen it. If local storage is blocked, use this button to open it manually.

### Check VPN exit addresses

In **Settings → VPN Connection → Public addresses to check**, choose IPv4, IPv6 or **IPv4 + IPv6** (default). Keep both to detect a missing address family. Select IPv4 on an IPv4-only VPN to avoid unnecessary IPv6 requests. This controls live address reporting and future measurements. It does not force routing or speed test protocols, or rewrite existing history.

The dashboard reuses the connectivity probe address and caches the complementary result for up to 30 seconds. An unavailable address alone does not mean the VPN is down. HTTPS checks try `api.ipify.org` then `ipv4.icanhazip.com` for IPv4, and `ipv6.icanhazip.com` then `api6.ipify.org` for IPv6. Companion always uses the configured proxy. The sidecar uses its test tunnel. Each response is validated before storage.

Update **both Companion and its sidecar**. Isolated IPv6 tests require an IPv6-capable test profile. The clone prefers an existing non-internal IPv6 Docker bridge attached to Gluetun and gets its own address. Without a compatible network or permission to inspect it, Docker uses its default network. In that case the isolated test may lack IPv6 even when the main VPN has it.

Available addresses appear in status, servers, history, switches and notifications. The `/api/v1/status` endpoint returns `public_ipv4`, `public_ipv6` and `ip_mode` (`ipv4`, `ipv6` or `dual`). Missing addresses are null.

## Compatibility

| Item | Support |
|---|---|
| WireGuard | Yes |
| OpenVPN | Yes |
| AirVPN | Primarily tested |
| ProtonVPN | Supported, including NAT-PMP port forwarding |
| Unraid | DockerMan backend supported |

## Quick start

Gluetun must expose its HTTP proxy. Companion also needs Docker socket access — preferably through `docker-socket-proxy` — and read/write access to Gluetun’s Compose directory.

```yaml
services:
  socket-proxy:
    image: tecnativa/docker-socket-proxy
    restart: unless-stopped
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    environment:
      CONTAINERS: 1
      EVENTS: 1
      IMAGES: 1
      NETWORKS: 1
      VOLUMES: 1
      POST: 1
      DELETE: 1
      EXEC: 1

  gluetun-companion:
    image: ghcr.io/aerya/gluetun-companion:latest
    container_name: gluetun-companion
    restart: unless-stopped
    ports:
      - "8765:8765"
    volumes:
      - /path/to/data:/data
      - /path/to/gluetun/stack:/compose:rw
      - /path/to/stacks:/stacks:ro
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      - TZ=Europe/Paris
      - SECRET_KEY=replace-with-a-random-string
      - GLUETUN_HOST=host.docker.internal
      # Docker host address exposing temporary sidecar ports.
      - SIDECAR_HOST=host.docker.internal
      - GLUETUN_PROXY_PORT=8887
      - GLUETUN_CONTAINER=gluetun
      - COMPOSE_DIR=/compose
      - COMPOSE_STACKS_DIR=/stacks
      - DOCKER_HOST=tcp://socket-proxy:2375
    depends_on:
      - socket-proxy
```

`EVENTS=1` is required to detect Gluetun restarts immediately. The directory mounted at `/compose` must contain the Gluetun stack's Compose file. To recreate services from other Compose projects that share its network, mount their stack root at `/stacks` and set `COMPOSE_STACKS_DIR=/stacks`. Each subdirectory must match its Compose project name (`/stacks/plex` for the `plex` project). Companion also waits for Docker removal to finish before retrying an interrupted recreation.

**Reading VPN traffic (`EXEC: 1`).** The example above dedicates the Docker proxy to Companion and enables `EXEC: 1` to read network counters inside Gluetun. Actual traffic appears on Dashboard and **Traffic**, without Grafana, when collection is enabled. This permission also lets Companion read the catalogue to identify the active server exactly and check `/gluetun/wireguard/wg0.conf`. Without permitted exec access (through this proxy or `TRAFFIC_DOCKER_HOST`), monitoring shows "Measurement unavailable"; benchmarks remain available, and some connection information is marked "unverified".

For an existing installation, add `EXEC: 1` under `environment` of the `socket-proxy` service, apply the project to recreate that proxy, then save **Settings → VPN traffic** to recheck permissions immediately. Gluetun does not need restarting for this change. Keep the proxy private and dedicated to Companion: this permission allows its clients to execute commands in containers. If the proxy is shared, use a dedicated proxy through `TRAFFIC_DOCKER_HOST`, as explained in "Real VPN traffic".

When `GLUETUN_HOST` is a Docker service name, it is valid for Companion's proxy requests but not for temporary benchmark sidecars, whose HTTP port is published on the Docker host. Set `SIDECAR_HOST=host.docker.internal` (and keep the `host-gateway` extra host mapping) to poll those sidecars. If unset, it defaults to `GLUETUN_HOST` for backward compatibility.

The **sidecar API port** in Settings is the port published on the Docker host. The sidecar always listens on its internal port `8766`: Companion automatically publishes `8766/tcp` to the configured port, for example `8767`. You do not need to change the internal port or `catalogue_sidecar_port`. During a benchmark, `8766` is automatically added to the temporary clone's `FIREWALL_INPUT_PORTS`, without altering the production Gluetun firewall.

Under **Settings → Scheduling & Cycle**, you can keep an interval or run the benchmark at a fixed time every X days. This calendar schedule retains its cadence after Companion restarts. With it, a Gluetun restart (image auto-update, healthcheck…) only triggers a quick check, never a full benchmark: full cycles run only at the scheduled time. In interval mode, a drift detected after a restart still starts a full benchmark, unless the automatic cycle is disabled. The **History** page shows the origin of each benchmark (scheduled, manual, API, import or Gluetun restart) and can filter on it; tests recorded before this version stay classified as "Manual".

### Gluetun Control Server: access and authentication

Companion reads the VPN state and forwarded port through the [official Gluetun Control Server](https://github.com/qdm12/gluetun-wiki/blob/main/setup/advanced/control-server.md). Routes are private by default in recent Gluetun releases: publishing the port is therefore not enough, and authentication must also be configured.

The recommended method with Companion is an API key:

1. Generate a key with `docker run --rm qmcgaw/gluetun genkey`.
2. Add the port and role to the Gluetun service. The host port may differ when `8000` is already in use:

```yaml
services:
  gluetun:
    ports:
      - "8043:8000/tcp"
    environment:
      - HTTP_CONTROL_SERVER_AUTH_DEFAULT_ROLE={"auth":"apikey","apikey":"YOUR_API_KEY"}
```

3. In **Companion → Settings → VPN forwarded ports**, enter the URL reachable from the Companion container, for example `http://host.docker.internal:8043`, then enter the same key in **X-API-Key**.
4. Recreate Gluetun after changing the configuration and confirm Companion displays its state without a `401` or `403` error.

In `8043:8000`, `8000` is Gluetun's internal port and `8043` is the port published on the host. If your setup requires adding the Control Server to `FIREWALL_INPUT_PORTS`, use `8000`, never `8043`. You may leave the URL field empty when Docker autodetection works; with a remapped port, Portainer or Synology, enter the URL explicitly. It must be reachable **from the Companion container**, not only from the host or your browser.

Quick diagnostics:

```bash
# From the Docker host — replace 8043 with the selected host port
curl -i http://127.0.0.1:8043/v1/portforward

# From the Gluetun container — the internal port is always 8000
docker exec gluetun wget -S -O- http://127.0.0.1:8000/v1/portforward
```

The expected response is `HTTP/1.1 200 OK` with content such as `{"port":47987,"ports":[47987]}`. A `401` or `403` means the API key is not configured identically in Gluetun and Companion.

On a fully trusted LAN only, the following Compose form disables authentication:

```yaml
environment:
  - HTTP_CONTROL_SERVER_AUTH_DEFAULT_ROLE={"auth":"none"}
```

The Gluetun documentation strongly discourages this option. Never expose the Control Server directly to the Internet; if remote access is unavoidable, protect it with TLS and a reverse proxy.

With ProtonVPN, enable `VPN_PORT_FORWARDING=on` and use a **Gluetun native** rule without a fixed port. Gluetun obtains the dynamic port; Companion reads it and then synchronizes qBittorrent. Do not add this dynamic port to `FIREWALL_VPN_INPUT_PORTS`, `FIREWALL_INPUT_PORTS`, or Docker port mappings.

### WireGuard: Companion-managed configuration

To let Companion benchmark servers and then select and switch automatically to the best one for a natively supported provider (including ProtonVPN), do not mount a `wg0.conf` file at `/gluetun/wireguard/wg0.conf`. Gluetun gives that file and its WireGuard endpoint priority, which conflicts with the `SERVER_*` variables written by Companion. Configure the provider and WireGuard credentials through a VPN profile in Companion instead.

The main profile **WireGuard private key** is required for Gluetun switches. The **Sidecar private key** is a second identity reserved for benchmark containers: it never replaces the main key.

A `wg0.conf` is still suitable for a fixed custom WireGuard configuration. In this mode, Companion cannot benchmark servers by switching the main Gluetun container or automatically apply the best result. Isolated sidecar benchmarks remain possible with a compatible VPN profile, but Companion refuses managed switches so it cannot apply an override that would stop Gluetun.

```bash
docker compose up -d
```

Then open [http://localhost:8765](http://localhost:8765). For the complete Compose setup, Unraid, profiles, trackers, variables and troubleshooting, see the [English Wiki](https://github.com/Aerya/Gluetun-Companion/wiki/Home).

After the first account is created, Companion automatically opens a **three-step getting started guide**: prepare the Compose connections, choose between keeping the current Gluetun configuration or importing servers from a catalogue, then run a first benchmark. Use the **?** button in the navigation bar to reopen the guide at any time.

## Third-party apps

- [AirDash](https://github.com/zlimteck/AirDash) — an unofficial native AirVPN dashboard for iPhone and iPad.

### Continuous observation and eligible servers

**Continuous observation:** automatic wake-up applies the same country exclusions, server-type filters and AirVPN thresholds as the test cycle. When no eligible server needs testing, no catalogue container is created. Observation resumes automatically when filters or AirVPN data allow testing again.

### Priority manual server switching

On **Servers**, a switch request is saved immediately, including during scheduled benchmarks and continuous observation. Companion requests test cancellation, waits for cleanup, then switches the server and reconnects applications while holding the same lock. The page shows queued, switching, reconnecting and terminal states; another click cannot replace a pending request.

Already queued automatic jobs yield to manual intent. If the lock remains busy for ten minutes, the request fails visibly without forcibly unlocking the running operation. After a Companion restart, interrupted requests are reported and never replayed automatically: check the active server before retrying. Automatic operation then resumes according to existing settings.

## VPN traffic

[VPN traffic · TCP, UDP, eBPF, proxy, Hydranos](VPN-traffic.md)

## First test and sidecar diagnostics

The **Getting started** guide (`?` button) checks Gluetun detection, the presence
of a VPN profile and the first successful sidecar benchmark. It supports explicit
active-profile import, saving the Docker host address and testing one server.
Advanced instructions and settings stay collapsed until the first success; they
can always be opened manually. Tests use existing VPN profiles and sidecar options;
for WireGuard, configure a separate identity or explicitly allow profile reuse.

Companion creates `gluetun-companion-test` and `gluetun-companion-sidecar`
automatically and removes them after testing. **Do not add them as permanent
Compose services.** The sidecar API port is published on the Docker host. If
`GLUETUN_HOST=gluetun-test` points to your existing Gluetun container, it may be the
wrong address for the sidecar. On Synology, for example:

```yaml
services:
  gluetun-companion:
    environment:
      - GLUETUN_HOST=gluetun-test
      - SIDECAR_HOST=192.168.1.20  # replace with your NAS LAN IP
```

Apply the project to recreate Companion after environment changes. The address
saved in the guide overrides `SIDECAR_HOST`, then the legacy `GLUETUN_HOST`
fallback. It takes effect on the next test without recreation. Enter a hostname
or IP without `http://`, port or credentials; the port remains configurable in
sidecar settings. Connectivity is verified from Companion during the actual test.

Failures now distinguish **unreachable API**, **HTTP error**, **invalid response**
and **VPN not ready**. Diagnostics include the endpoint and troubleshooting hints,
without response bodies or sidecar tokens. On Dashboard and History, click
**Failure — view details** for keyboard- and mobile-accessible text and a copy
button (or selectable text when clipboard access is unavailable).

After cleanup, the VPN session cooldown displays its remaining time. Stopping a
benchmark or requesting a manual switch interrupts that wait; continuing tests
still respect the configured delay.

**Actual image versions.** The guide shows Docker image IDs, available digests
and OCI version/revision metadata for existing containers. The sidecar appears
only while running: refresh the guide during a test. Missing metadata stays
explicitly unavailable; the `latest` tag does not prove your local image is current.

**VPN traffic without Grafana.** Dashboard and **Traffic** display actual rates
and volumes independently of benchmarks. If Docker refuses collection, add
`EXEC: 1` under `environment` of the socket-proxy dedicated to Companion, apply
the project to recreate that proxy, then save **Settings → VPN traffic** to
recheck permissions immediately. This permission allows commands in containers
through that proxy: keep it private. For a shared proxy, see the dedicated-proxy
option using `TRAFFIC_DOCKER_HOST` above. Collection must be enabled; history
starts when collection becomes available.

The guide’s test stays isolated: it does not switch the main Gluetun after success
or fall back to proxy testing on failure. Tests on the Servers page retain their
existing behaviour.

### VPN unverified despite traffic on wg1

The dashboard tests HTTPS egress through Gluetun's HTTP proxy. Traffic reads interface counters and Docker health separately. If the check fails, verify that the HTTP proxy is enabled, that Companion can reach `GLUETUN_HOST` on `GLUETUN_PROXY_PORT`, and that credentials match (407). The test endpoint may also be unavailable. Switch safeguards remain active. Legacy `stopped` and `vpn_connected=false` indicate unverified egress.

## Operations and maintenance

### Temporary container cleanup

Cleanup checks a label assigned when temporary containers are created. A name collision no longer deletes Companion or an unrelated container, even with a custom or missing hostname. This label is internal: do not add it to permanent services. After an upgrade, an old temporary container without this label is preserved: if its name blocks a benchmark or the catalogue, verify its purpose before removing it manually. If the name belongs to a permanent service, rename that service to free the reserved name.

### TLS security — October 2026

Update image trust stores and TLS components following the eMudhra incident. Checks cover the compromised chains, including both No CT cases, and a valid HTTPS connection. Running images remain unchanged: schedule their replacement after validation.

[Incident details](https://emudhra.we-have-a-problem.com/) · [TLS checks](../security/emudhra/README.md)

**Switch verification**

Companion matches the requested server against the endpoint in Gluetun logs and its catalogue. Unverified targets are listed separately. A timeout or a different server fails the switch. Only confirmed switches trigger success notifications.

**Shared network AirVPN ports**

For manual AirVPN rules, check FIREWALL_VPN_INPUT_PORTS and the qBittorrent listening port. Docker publishing and FIREWALL_INPUT_PORTS are optional. Choose Manual with host publishing to require both. External reachability is tested separately.

**Setup diagnostics**

Open Getting started to check HTTP proxy access, control server permissions, profiles and the sidecar TCP port. Detected Docker conflicts stop isolated tests before launch. Also check host services before choosing a port.

**Exclude red servers**

All profiles can exclude servers at 50 ms jitter or 5% probe failures. Cycle ranking checks current measurements too. Rotations and failover use historical averages. If no server qualifies, no replacement is selected. Proxy tests can change the tunnel during measurement.

**On-demand isolated tests**

In Servers, select several servers or choose Test only. Isolated tests use the sidecar without proxy fallback. The queue holds 200 distinct servers and clears on restart. Test and switch can change the tunnel. See the cycle report on the dashboard and the median, standard deviation and sample count in server details.

**Passwordless LAN access**

Under Settings → Maintenance, select Disable login on the local network and confirm with your current password. Direct LAN users at this address can then control Companion. Clear the option and confirm to require login again.

Off by default. Create an account first. Scheme, hostname and port must match the activation URL. Direct private IPv4, IPv6 ULA and loopback clients qualify. Common forwarding headers require login. Proxies and NAT can hide the real client address. Use only on instances restricted to a trusted LAN. CSRF protection and the /api/v1 Bearer token still apply.

**Bulk server actions**

In Servers, check the servers you want to keep and invert the selection to remove the rest in one go. You can also enable, disable, assign a VPN profile or queue isolated tests. Removing servers keeps their measurements.

Select all includes servers outside the filters, except those in excluded countries. Filtered results and Invert filtered selection apply across all pages of the current filter. Selections follow pagination. The counter shows how many selected servers are outside the filters before confirmation. Isolated tests use the 200-server queue. After removal, measurements stay associated with the server name for the configured retention period.

**Switch history**

Monitoring ignores names inferred from Gluetun filters. Filter unverified targets in Switches. The /api/v1/switches API adds outcome alongside success. Older entries may have a null value.

## Project and contributions

> **Status: beta.** Gluetun Companion is still in testing. It is developed and battle-tested primarily with **AirVPN**; other providers have barely been tested in real conditions, even though the mechanics (catalogue, benchmark, switching, container management) are strictly identical for all of them. Your feedback is invaluable.

> **Current validation status:**
>
> - **100% functional with AirVPN over WireGuard**;
> - tested over WireGuard with a few other providers;
> - feedback needed for **OpenVPN providers**;
> - **ProtonVPN WireGuard + NAT-PMP port forwarding** supported through VPN profiles; real-world qBittorrent synchronization feedback is still useful;
> - feedback needed for **Custom WireGuard** and **Custom OpenVPN** servers.

**AI-assisted development:** approximately **70% of the code was produced with the assistance of Claude Code and Codex**, under human direction and validation. Particular attention is paid to security: [secret encryption and protection](https://github.com/Aerya/Gluetun-Companion/wiki/Security), [automated workflows, Dependabot and Trivy](https://github.com/Aerya/Gluetun-Companion/wiki/Automated-workflows), restricted Docker socket access through [`docker-socket-proxy`](https://github.com/Tecnativa/docker-socket-proxy), automated tests, and change review. This transparency does not replace real-world feedback, which remains especially important during beta testing.

**Issues and pull requests are welcome**, with proper form: for an [issue](https://github.com/Aerya/Gluetun-Companion/issues), please include the version, VPN provider, relevant logs and reproduction steps; for a PR, a clear description of the problem solved and the expected behaviour.
