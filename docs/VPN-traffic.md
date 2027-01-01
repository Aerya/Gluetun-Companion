# VPN traffic

## Reading the table and charts

Tunnel totals are authoritative. Each row shows the app **Total** alongside its protocols. Turquoise ↓ means received bytes and orange ↑ means sent bytes.

| Label | Meaning |
| --- | --- |
| TCP and UDP | Identified transport protocols |
| Unclassified | Previously "Other". The collector could not identify TCP or UDP. This does not identify a specific app or protocol. |
| Mixed | A gateway counter does not separate protocols. |
| Unattributed or measured excess | Difference between per-app measurements and VPN interface counters. |

Hover over a point for rates or a bar for volumes in that interval. The tooltip shows up to seven entries by volume followed by the remaining count. Proxy and relay entries detail traffic already included in Gluetun. Do not add them to the tunnel total. Intervals without detailed collection cannot be reconstructed.

![24-hour traffic](images/traffic-en.png)

## Two apps on one machine

The built-in HTTP relay is **off by default**. It requires no eBPF, SSH or client installation. Each app must support an HTTP proxy, including HTTPS via CONNECT. UDP, SOCKS and connections bypassing the proxy are outside this relay.

1. Verify the Gluetun HTTP proxy and check available and reserved ports. Merge these lines into the existing Companion service lists. Replace the sample addresses. Here the Companion host is `192.168.1.10` and the allowed clients are `192.168.1.25` and `192.168.1.26`.

```yaml
services:
  gluetun-companion:
    ports:
      - "192.168.1.10:18941:18941/tcp"
      - "192.168.1.10:18942:18942/tcp"
    environment:
      - TRAFFIC_RELAY_ALLOW=192.168.1.25,192.168.1.26
```

2. Recreate Companion only. In **Settings → VPN traffic**, enable monitoring and the relay. Save one line per app.

```text
Browser=18941
Music=18942
```

3. In each app’s HTTP proxy settings, enter the Companion host and its dedicated port. Here Browser uses 18941 and Music uses 18942. Keep any credentials required by the Gluetun proxy.
4. Check for "Listening" under **Traffic**, then run a transfer from each app. Listening confirms the ports are open. A successful transfer also verifies the upstream proxy.

![Relay settings](images/relay-en.png)

**Limits and security**

- Attribution follows the port. Two clients on one port are grouped together. The relay cannot verify process identity. Renaming an app creates a new history entry.
- Configure 1 to 32 unique names of up to 40 characters and distinct ports from 1024 to 65535. Exclude 8765, 8766 and the upstream port. The relay accepts up to 128 concurrent connections.
- Restrict ports to a trusted LAN and firewall. The required allowlist accepts comma-separated private IPv4 addresses or private CIDRs. If Docker masks sources, check the address seen by Companion. Allowing a gateway may allow all its clients. Never expose the relay on the Internet.
- The only upstream is `GLUETUN_HOST` on `GLUETUN_PROXY_PORT`. There is no direct fallback. TCP counts include headers and failed attempts. The relay does not decrypt TLS or log destinations or payloads.
- Changing ports or disabling the relay or monitoring interrupts relayed connections. To roll back, restore the Gluetun proxy in each app first, then disable the relay and remove its Compose ports and allowlist.

## Tunnel and container collection

The dashboard's **Live VPN traffic** block and the **Traffic** page show what actually goes through the main Gluetun tunnel: download and upload rates, received and sent volumes (last hour, today, this month, all time), server, provider, protocol and interface. History covers live, 1 h, 24 h, 7 d, 30 d and months. These measurements are separate from benchmarks.

**Method.** Companion reads `/proc/net/dev` inside Gluetun with `docker exec cat` (read-only, no shell, no privileges). The interface is `VPN_INTERFACE` when set, otherwise `tun0`, then `wg0`. Containers using `network_mode: service:gluetun` share this tunnel: their traffic is counted once, as a total by default. Only network counters are read, never the content of communications.

**Optional per-application breakdown (eBPF)**

To see which containers download and upload through the VPN, open **Settings → VPN traffic** and enable both monitoring and the container breakdown. The breakdown is off by default. The collector runs inside Companion and requires no additional container or port.

Before enabling it, merge these entries into the existing Companion service in Compose. Keep its current volumes and capabilities. Recreate only Companion.

```yaml
    cap_add: [BPF, NET_ADMIN]
    volumes:
      - /sys/fs/cgroup:/host-cgroup:ro
```

The added permissions apply to the entire container even when the switch is off. Remove the entries and recreate Companion to revoke them. Avoid privileged mode. Companion and Gluetun must run on the same host with cgroup v2, cgroup BPF link support and standard Docker paths (systemd or cgroupfs, up to 128 containers). The monitoring Docker client must also be able to list containers. The dedicated Gluetun-only proxy below does not allow this. If these requirements are unmet, tunnel totals still work.

In **Traffic**, select a period to see estimated volumes by container name and transport (TCP, UDP, unclassified). Containers directly sharing Gluetun's network are discovered every 30 seconds. Proxy clients appear under Gluetun. Forwarded gateway traffic, collection gaps and accounting differences may appear as unattributed bytes or a measured excess. Interface totals remain authoritative. No domains, destination addresses or packet contents are recorded.

Turning the option off stops collection and hides the breakdown. Previously recorded volumes remain stored by minute (48 hours), hour (configured retention), day (configured retention) and month. Resetting traffic also clears the breakdown.

**HTTP proxy clients and gateways**

In **Settings → VPN traffic**, enable the container breakdown, then **Identify HTTP proxy clients and applications behind a gateway**. This second option is off by default. It reuses the same container, permissions and retention settings.

- **Gluetun HTTP proxy** — Companion detects its internal port and unambiguous Docker addresses on shared networks. The separate client table measures TCP exchanges with the proxy, including headers and local exchanges. These numbers are never added to VPN totals. Unidentified clients remain included in Gluetun.
- **Gateway** — Companion reads existing IPv4 counters with `iptables -nvxL HYDRA_GATEWAY` inside Gluetun. For a different compatible chain, set `TRAFFIC_GATEWAY_CHAIN` on Companion. Only `ACCEPT` rules with two explicit interfaces, including the VPN interface, and one identifiable Docker peer address qualify. All-protocol rules appear as "Mixed". No rules are created, changed or reset. A missing or inaccessible chain leaves proxy accounting available.

If Docker hides the source or a client is external, add optional mappings in Settings, one per line. Example values follow.

```text
Desktop=192.168.1.25
@downloader=192.168.1.10:8888
```

The first entry labels a machine by source address. Applications on that machine stay grouped. The second measures the local `downloader` container before address translation, only for the specified proxy IP and published port. Use exact container names, up to 32 local clients, and brackets for IPv6 with a port. Verify the server address and published port. An explicit mapping replaces automatic detection for that container.

History contains only names and counters. User-entered mappings are stored in settings. Clear the field and save to remove them. Disabling the option hides the extended breakdown without deleting history.

**Reliability.** A reconnection, a server change or a Gluetun restart resets the interface counters: Companion detects it, with no spike and no negative rate. Volumes are persisted and survive Companion restarts. No history is invented before activation. After a collection gap, the missing volume is spread evenly over the period, without an instantaneous rate. Companion's own probes through the Gluetun HTTP proxy are counted too.

**Tunnel state.** The presence of `tun0`/`wg0` does not prove the VPN works. "Tunnel connected" is therefore shown only when Gluetun's Docker healthcheck, which tests a connection through the tunnel, is `healthy`. Otherwise: "Interface up, VPN failing" (`unhealthy`) or "Interface up" (no healthcheck, or still starting). Counters are measured in every case. Prometheus separates `gluetun_companion_vpn_tunnel_up` (interface present) from `gluetun_companion_vpn_tunnel_healthy` (healthcheck).

**Docker permissions.** Reading goes through `docker exec`. With the Docker socket mounted directly (Unraid, Synology), nothing needs to be configured. With `docker-socket-proxy`, exec is refused by default and the page shows "Measurement unavailable" without misleading values. While the refusal lasts, Companion creates no exec instance; it re-checks every 5 minutes and immediately when settings are saved, without a restart. Two options:

- **Dedicated proxy** (`wollomatic/socket-proxy`), set with `TRAFFIC_DOCKER_HOST=tcp://traffic-proxy:2375` in Companion. It only accepts Companion (`-allowfrom`) and only allows inspecting Gluetun, exec into Gluetun (targeted by name) and starting an exec. The main proxy keeps `EXEC=0`. Replace `gluetun` with your `GLUETUN_CONTAINER` value:

```yaml
  traffic-proxy:
    image: wollomatic/socket-proxy:1
    restart: unless-stopped
    # The image runs as 65534: add the host's docker group GID
    # (getent group docker | cut -d: -f3), otherwise the socket is unreadable.
    user: "65534:998"
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    command:
      - '-listenip=0.0.0.0'
      - '-allowfrom=gluetun-companion'
      - '-allowGET=((/v1\..{1,2})?/version|/v1\..{1,2}/containers/gluetun/json)'
      - '-allowPOST=/v1\..{1,2}/(containers/gluetun/exec|exec/[0-9a-f]{64}/start)'
```

- **`EXEC: 1` on the main proxy**: simpler, but every client of that proxy can then start commands in any container. **If Companion is that proxy's only client, prefer this option**: the risk is comparable to the dedicated proxy's (see below), with one container less. It also lets Companion name the active server exactly and check `wg0.conf`.

**What the dedicated proxy protects, and what it does not.** Tested with Companion, it refuses exec into other containers (including through `..`, `%2F`, `//` or an ID), creating, stopping and listing containers, and every request from another container. However:
- any command can be run inside Gluetun, not just `cat`;
- an exec created elsewhere can be started if its ID is known. `docker-socket-proxy` with `CONTAINERS=1` and `POST=1` allows *creating* an exec in any container: by combining both proxies, Companion can therefore run a command outside Gluetun.

The dedicated proxy therefore adds no permission for *other* clients of the main proxy, but does not confine Companion itself. This is not a regression: `CONTAINERS=1` and `POST=1`, already required for benchmarks and container recreation, allow creating a container with any configuration, which already amounts to root access on the host.

**Settings** (**Settings → VPN traffic**): enable/disable, collection interval (3 to 60 s, 5 s by default), hourly (90 d by default) and daily (730 d by default; 0 = unlimited) retention, units, and a confirmed statistics reset that does not affect the VPN. Monthly totals are always kept.

**Prometheus.** `/metrics` exposes `gluetun_companion_vpn_traffic_received_bytes_total` and `gluetun_companion_vpn_traffic_sent_bytes_total` (counters), the current rates `..._receive_bytes_per_second` and `..._transmit_bytes_per_second`, `gluetun_companion_vpn_tunnel_up`, `gluetun_companion_vpn_tunnel_healthy` and `gluetun_companion_vpn_traffic_monitoring_available{status}`. The bundled Grafana dashboard includes a "Real VPN traffic" section. The REST API offers `GET /api/v1/traffic` (plus `?range=24h`, `7d`, `30d`, `months`…).

## Tunnel latency

Monitoring is off by default. In **Settings → VPN traffic**, enable it and choose a public target (default `1.1.1.1`). Companion runs `ping` inside Gluetun using the same Docker `EXEC` permission as traffic counters. It needs no extra container or port. Probes continue once per second even when the page is closed.

Latency is the round-trip time to the target. Over the last minute, jitter is the mean absolute difference between consecutive replies. Packet loss is the percentage of probes without a reply within two seconds. A target that filters ping can show 100% loss even with a working VPN. Periods when Gluetun is stopped or Docker is unreachable are left blank.

**Traffic** shows the last five minutes live or a history of 1 hour, 24 hours, 7 days or 30 days. Samples are aggregated by minute and target and purged after 31 days. Changing targets displays the selected target’s own history.

The token-protected REST endpoint `GET /api/v1/latency` accepts `?range=1h|24h|7d|30d`. Prometheus exposes `gluetun_companion_vpn_latency_milliseconds`, `gluetun_companion_vpn_jitter_milliseconds` and `gluetun_companion_vpn_packet_loss_percent` on `/metrics` with a `target` label.
