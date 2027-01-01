/* Live latency, jitter and loss of the VPN tunnel (/traffic page). */
(() => {
  'use strict';
  const card = document.getElementById('lat-card');
  const configNode = document.getElementById('lat-config');
  if (!card || !configNode) return;
  const cfg = JSON.parse(configNode.textContent);
  const t = cfg.t;
  const el = (name) => card.querySelector(`[data-lat="${name}"]`);
  const LIVE_VIEW = 5 * 60;
  const KEEP = 15 * 60;
  const BADGES = {
    ok: 'bg-success', no_reply: 'bg-danger', starting: 'bg-info text-dark',
    disabled: 'bg-secondary', unavailable: 'bg-secondary',
  };
  let range = 'live';
  let samples = [];
  let chart = null;
  let busy = false;
  let historyAt = 0;

  const number = (v, digits = 1) => (v === null || v === undefined ? '-'
    : v.toLocaleString(cfg.lang, { minimumFractionDigits: digits, maximumFractionDigits: digits }));
  const color = (name) => getComputedStyle(card).getPropertyValue(name).trim();
  const body = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const clock = (ts) => {
    const time = range === 'live' ? { hour: '2-digit', minute: '2-digit', second: '2-digit' }
      : { hour: '2-digit', minute: '2-digit' };
    const day = range === '7d' || range === '30d' ? { day: 'numeric', month: 'short' } : {};
    return new Date(ts * 1000).toLocaleString(cfg.lang, { ...day, ...time });
  };

  function badge(status, reason) {
    const node = el('status');
    node.className = `badge ${BADGES[status] || 'bg-secondary'}`;
    if (node.textContent !== t[`status_${status}`]) node.textContent = t[`status_${status}`];
    const text = status === 'disabled' ? t.disabled_hint : (status === 'unavailable' && t[`reason_${reason}`]) || '';
    el('reason').textContent = text;
    el('reason').classList.toggle('d-none', !text);
    card.classList.toggle('lat-off', status === 'disabled');
    card.classList.toggle('lat-dim', status !== 'ok' && status !== 'no_reply');
  }

  function tiles(data) {
    el('rtt').textContent = number(data.rtt);
    el('jitter').textContent = number(data.jitter);
    el('loss').textContent = number(data.loss);
    el('minmax').textContent = data.min == null ? '-' : `${number(data.min, 0)} – ${number(data.max, 0)}`;
  }

  /* points: [{x, rtt, jitter, loss}] - a null latency breaks the line. */
  function draw(points, start, end, gap) {
    const usable = points.some((p) => p.rtt !== null || p.loss);
    el('chart').parentElement.classList.toggle('d-none', !usable);
    el('empty').classList.toggle('d-none', usable);
    if (!usable || typeof Chart === 'undefined') return;
    const filled = [];
    points.forEach((p, i) => {
      if (i && p.x - points[i - 1].x > gap) filled.push({ x: points[i - 1].x + gap / 2, rtt: null, jitter: null });
      filled.push(p);
    });
    const line = (label, key, stroke) => ({
      label, data: filled.map((p) => ({ x: p.x, y: p[key] })), borderColor: stroke, backgroundColor: stroke,
      borderWidth: 2, pointRadius: (ctx) => {
        const d = ctx.dataset.data; const i = ctx.dataIndex;
        const alone = d[i]?.y != null && d[i - 1]?.y == null && d[i + 1]?.y == null;
        return alone ? 2 : 0;
      }, pointHoverRadius: 4, tension: 0, spanGaps: false,
    });
    const datasets = [
      line(t.latency, 'rtt', color('--lat-rtt')),
      line(t.jitter, 'jitter', color('--lat-jitter')),
      {
        label: t.loss, showLine: false, clip: false, pointStyle: 'triangle', pointRadius: 5, pointHoverRadius: 6,
        borderColor: color('--lat-loss'), backgroundColor: color('--lat-loss'),
        data: points.filter((p) => p.loss).map((p) => ({ x: p.x, y: 0, loss: p.loss })),
      },
    ];
    const grid = body('--bs-border-color-translucent') || body('--bs-border-color');
    const ink = body('--bs-secondary-color');
    if (!chart) {
      chart = new Chart(el('chart'), {
        type: 'line', data: { datasets },
        options: {
          animation: false, responsive: true, maintainAspectRatio: false, parsing: true, normalized: true,
          interaction: { mode: 'x', intersect: false, axis: 'x' },
          scales: {
            x: { type: 'linear', grid: { display: false }, ticks: { maxTicksLimit: 6, maxRotation: 0, callback: (v) => clock(v) } },
            y: { beginAtZero: true, suggestedMax: 20, title: { display: true, text: 'ms' }, ticks: { maxTicksLimit: 5 } },
          },
          plugins: {
            legend: { position: 'bottom', labels: { usePointStyle: false, boxWidth: 12, boxHeight: 3 } },
            tooltip: {
              mode: 'nearest', axis: 'x', intersect: false,
              callbacks: {
                title: (items) => (items.length ? clock(items[0].parsed.x) : ''),
                label: (item) => (item.datasetIndex === 2
                  ? `${t.loss}: ${item.raw.loss === true ? t.lost : `${number(item.raw.loss)} %`}`
                  : `${item.dataset.label}: ${number(item.parsed.y)} ms`),
              },
            },
          },
        },
      });
    } else {
      chart.data.datasets.forEach((d, i) => Object.assign(d, datasets[i]));
    }
    Object.assign(chart.options.scales.x, { min: start, max: end });
    chart.options.scales.x.ticks.color = ink;
    chart.options.scales.y.ticks.color = ink;
    chart.options.scales.y.title.color = ink;
    chart.options.scales.y.grid = { color: grid };
    chart.options.plugins.legend.labels.color = ink;
    chart.update('none');
  }

  const drawLive = (now) => draw(
    samples.filter((s) => s[0] > now - LIVE_VIEW)
      .map(([x, rtt, jitter]) => ({ x, rtt, jitter, loss: rtt === null })),
    now - LIVE_VIEW, now, 4,
  );

  async function get(url) {
    const response = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(8000) });
    if (!response.ok || response.redirected) throw new Error(response.status);
    return response.json();
  }

  async function poll() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const last = samples.length ? `?since=${samples[samples.length - 1][0]}` : '';
      const data = await get(cfg.liveUrl + last);
      samples = samples.concat(data.samples).filter((s) => s[0] > data.now - KEEP);
      if (data.target !== el('target').textContent) {
        if (el('target').textContent) {
          samples = data.samples;
          historyAt = 0;
          draw([], data.now - LIVE_VIEW, data.now, 4);
        }
        el('target').textContent = data.target;
      }
      badge(data.status, data.reason);
      tiles(data);
      if (range === 'live') {
        drawLive(data.now);
      } else if (Date.now() - historyAt > 60000) {
        await loadHistory();
      }
    } catch {
      badge('unavailable', 'offline');
      tiles({});
    } finally {
      busy = false;
    }
  }

  async function loadHistory() {
    const wanted = range;
    const data = await get(`${cfg.historyUrl}?range=${wanted}`);
    if (wanted !== range || data.target !== el('target').textContent) return;
    historyAt = Date.now();
    draw(data.points.map((p) => ({ x: p.t, rtt: p.avg, jitter: p.jitter, loss: p.loss })),
      data.start, data.end, data.step * 1.5);
  }

  function select(key) {
    range = key;
    card.querySelectorAll('[data-lat-range]').forEach((b) => {
      b.classList.toggle('active', b.dataset.latRange === key);
      b.setAttribute('aria-pressed', String(b.dataset.latRange === key));
    });
    el('note').textContent = key === 'live' ? t.live_note : t.history_note;
    if (key === 'live') drawLive(Date.now() / 1000);
    else {
      historyAt = 0;
      draw([], 0, 0, 0);
      loadHistory().catch(() => badge('unavailable', 'offline'));
    }
  }

  card.querySelectorAll('[data-lat-range]').forEach((b) => b.addEventListener('click', () => select(b.dataset.latRange)));
  document.addEventListener('visibilitychange', poll);
  select('live');
  poll();
  setInterval(poll, 1000);
})();
