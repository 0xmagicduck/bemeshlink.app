"""Render the self-contained dashboard (single HTML file, GitHub Pages friendly)."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path

WEB = Path(__file__).with_name("web")

TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<meta name="description" content="Packet-level, observer-debiased health analysis of the __REGION__ MeshCore mesh">
<style>__LEAFLET_CSS__</style>
<style>__CSS__</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div>
      <h1>__REGION__ MeshCore health · packet-level analysis</h1>
      <div class="sub">Generated <time id="gen" datetime="__GENERATED_ISO__">__GENERATED__</time> <span id="age"></span> · window __WINDOW__ h · __PACKETS__ packets, __OBS__ observations from __SOURCES__ · computed locally from raw packets</div>
    </div>
    <button class="btn" id="theme" title="Toggle light/dark"><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" style="vertical-align:-1px"><circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M6 1a5 5 0 0 1 0 10z" fill="currentColor"/></svg> Theme</button>
  </header>
  <div class="stale-banner" id="stale" hidden></div>

  <section class="hero">
    <div class="card score-tile" id="score"></div>
    <div class="card"><h2>Score pillars</h2><p class="cap">Click a pillar for how it is computed. Bars show the value, the dark tick the 90% bootstrap interval when available.</p><div class="pillars" id="pillars"></div></div>
  </section>
  <section class="kpis" id="kpis"></section>

  <nav class="tabs" role="tablist">
    <button data-tab="overview" role="tab">Overview</button>
    <button data-tab="repeaters" role="tab">Repeaters</button>
    <button data-tab="map" role="tab">Map &amp; topology</button>
    <button data-tab="signal" role="tab">Signal (debiased)</button>
    <button data-tab="traffic" role="tab">Traffic &amp; airtime</button>
    <button data-tab="observers" role="tab">Observers</button>
    <button data-tab="quality" role="tab">Data quality</button>
    <button data-tab="method" role="tab">Method</button>
  </nav>

  <section class="panel" id="tab-overview">
    <div class="grid2">
      <div class="card"><h2>Findings</h2><p class="cap">Ranked by severity. Names open the repeater's detail.</p><ul class="insights" id="insights"></ul></div>
      <div class="stack">
        <div class="card"><h2>Regional repeaters by status</h2><p class="cap">Status comes from each repeater's own relay rhythm, not from fixed hour thresholds.</p><div id="status-bar"></div></div>
        <div class="card"><h2>Composite score over time</h2><p class="cap">One point per run; hover for the pillars.</p><div id="history"></div></div>
        <div class="note"><h3>What changes compared with reading an analyzer</h3>
          Every packet is decoded here from its raw bytes and its hash is re-computed. Hops are attributed by a probabilistic model, not by matching hash prefixes. Liveness is judged against each repeater's own rhythm and against what its observers kept seeing meanwhile. Signal quality has the receiver's bias and the distance removed, and uses SNR written by repeaters themselves (discovery responses, traces). The analyzer is only one raw feed; MQTT brokers, your own radio or log files plug into the same store.</div>
      </div>
    </div>
  </section>

  <section class="panel" id="tab-repeaters">
    <div class="card">
      <div class="toolbar">
        <input type="search" id="rep-q" placeholder="Filter by name or key prefix…" aria-label="Filter repeaters">
        <select id="rep-scope" class="btn" aria-label="Scope"><option value="region">Region only</option><option value="all">Region + neighbours</option></select>
        <span id="rep-chips" style="display:flex;gap:6px;flex-wrap:wrap"></span>
      </div>
      <div id="rep-table"></div>
    </div>
  </section>

  <section class="panel" id="tab-map">
    <div class="card mapbox">
      <h2>Relay graph inferred from packet paths</h2>
      <p class="cap">Links are consecutive hops seen in paths, weighted by packets that crossed them. The orange lines are bridges (a single link holding part of the mesh). Ringed nodes are cut vertices. The dashed circle is the analysed region. Hover for details, click a node to open it.</p>
      <div class="legend">
        <span><i style="background:var(--good);border-radius:50%"></i>Up</span><span><i style="background:var(--warning);transform:rotate(45deg)"></i>Uncertain</span>
        <span><i style="background:var(--serious);clip-path:polygon(0 0,100% 0,50% 100%)"></i>Likely down</span><span><i style="background:var(--critical);clip-path:polygon(20% 0,50% 30%,80% 0,100% 20%,70% 50%,100% 80%,80% 100%,50% 70%,20% 100%,0 80%,30% 50%,0 20%)"></i>Down</span>
        <span><i style="border:2px solid var(--idle);background:transparent;border-radius:50%"></i>Advert only</span>
        <span><i style="border:1px solid var(--ink-2);background:transparent;border-radius:50%"></i>Outside the region</span>
        <span><i style="background:var(--s2);height:3px"></i>Bridge link</span><span><i style="border:1px solid var(--s3);background:transparent"></i>Observer (not a node)</span>
      </div>
      <div class="mapctl"><button class="btn" id="map-region">Region</button><button class="btn" id="map-reset">Whole graph</button></div>
      <div id="mapview"></div>
    </div>
    <div class="card" style="margin-top:16px"><h2>Single points of failure</h2><p class="cap">Cut vertices among live repeaters: removing one disconnects these nodes from the main mesh.</p><ul class="insights" id="cuts"></ul></div>
  </section>

  <section class="panel" id="tab-signal">
    <section class="kpis" id="sig-kpis"></section>
    <div class="grid2">
      <div class="card"><h2>What the observers show vs what the repeater is worth</h2>
        <p class="cap">Orange: median margin over the demod floor at the observers that heard it, which is what an analyzer displays. Blue: the debiased margin for an average receiver 5 km away. A long bar means the displayed signal was mostly the observer's placement or distance.</p>
        <div class="legend"><span><i style="background:var(--s2)"></i>At observers (naive)</span><span><i style="background:var(--s1)"></i>Debiased @5 km</span></div>
        <div id="sig-dumbbell"></div></div>
      <div class="card"><h2>Receiver bias of each observer</h2>
        <p class="cap">How many dB an observer adds to (or removes from) every signal it reports, compared with an average receiver at the same distance. ● marks observers in the region. Whiskers: 95% interval.</p>
        <div id="sig-obs"></div></div>
    </div>
    <div class="grid2" style="margin-top:16px">
      <div class="card"><h2>Transmit index of regional repeaters</h2>
        <p class="cap">dB above or below an average node at the same distance, heard by the same receivers. Negative values point to the antenna, cable, height or TX power. Click a row for the detail.</p>
        <div id="sig-tx"></div></div>
      <div class="stack">
        <div class="card"><h2>Link SNR vs distance</h2>
          <p class="cap">Median SNR per link touching the region. Blue: measured at observers. Orange: measured by repeaters (discovery/trace). Line: fitted distance trend.</p>
          <div class="legend"><span><i style="background:var(--s1)"></i>Observer-measured</span><span><i style="background:var(--s2)"></i>Repeater-measured</span></div>
          <div id="sig-scatter"></div></div>
        <div class="card"><h2>Sensitivity to one observer (leave-one-out)</h2>
          <p class="cap">|shift| when the observer is removed and everything recomputed. Orange: naive median SNR at observers. Blue: debiased margin. Hover for the liveness impact.</p>
          <div class="legend"><span><i style="background:var(--s2)"></i>Naive observer SNR</span><span><i style="background:var(--s1)"></i>Debiased margin</span></div>
          <div id="sig-loo"></div></div>
      </div>
    </div>
  </section>

  <section class="panel" id="tab-traffic">
    <div class="card"><h2>Relays by regional repeaters per hour</h2><p class="cap">Distinct packets relayed by a regional repeater (posterior-weighted).</p><div class="legend" id="tr-relays-legend"></div><div id="tr-relays"></div></div>
    <div class="grid2" style="margin-top:16px">
      <div class="card"><h2>Regional transmit airtime per hour</h2><p class="cap">LoRa time-on-air of every observed regional transmission (SF/BW/CR from the config). Lower bound: unseen relays are missing.</p><div id="tr-air"></div></div>
      <div class="card"><h2>Unique packets per hour, whole feed</h2><p class="cap">All packets in the store, for context.</p><div id="tr-net"></div></div>
    </div>
    <div class="grid3" style="margin-top:16px">
      <div class="card"><h2>Packet types</h2><p class="cap">Packets touching the region.</p><div id="tr-types"></div></div>
      <div class="card"><h2>Flood path length</h2><p class="cap">Longest observed path per regional flood.</p><div id="tr-hops"></div></div>
      <div class="card"><h2>Flood fan-out</h2><p class="cap">Distinct transmissions observed per flood (cost of one message).</p><div id="tr-fan"></div></div>
    </div>
    <div class="card" style="margin-top:16px"><h2>Path hash size in regional floods</h2><p class="cap">1-byte hashes are ambiguous (about 7 candidate nodes per hop in this mesh).</p><div id="tr-hash"></div><p class="muted" id="tr-notes"></p></div>
  </section>

  <section class="panel" id="tab-observers">
    <div class="card"><h2>Observers</h2><p class="cap">What each observer contributes and how much the analysis leans on it. "Repeaters relying on it" = repeaters that would lose their 'up' status if it disappeared (top contributors only).</p><div id="obs-table"></div></div>
  </section>

  <section class="panel" id="tab-quality">
    <section class="kpis" id="q-kpis"></section>
    <div class="grid2">
      <div class="card"><h2>Hop ambiguity by hash size</h2><p class="cap">Share of transmissions whose hash matches several relay-capable nodes.</p><div id="q-amb"></div></div>
      <div class="card"><h2>Sources</h2><p class="cap">Every packet is re-decoded and its hash recomputed; mismatches are rejected.</p><div id="q-sources"></div></div>
    </div>
    <div class="card" style="margin-top:16px"><h2>Hash collisions near the region</h2><p class="cap" id="q-coll-cap"></p><div id="q-coll"></div></div>
    <div class="card" style="margin-top:16px"><h2>Repeater clocks</h2><p class="cap">Offset between the time signed in each advert and when it was received, observer clocks calibrated against each other. The series is split wherever the clock jumps by more than an hour, and the current stretch is summarised by the median of its last adverts. One advert sent at boot with a reset clock therefore reads as a reboot, not as a broken clock. Thresholds match CoreScope (ON8AR): ≤5 min ok, ≤1 h drift. <span id="q-clock-cap"></span></p><div id="q-clock"></div></div>
  </section>

  <section class="panel method" id="tab-method">
    <div class="card">
__METHOD__
    </div>
  </section>

  <footer>meshinsight __VERSION__ · data: raw MeshCore packets (public mesh traffic, encrypted payloads are never decrypted) · computed in __COMPUTE__ s · <a href="report.json">report.json</a></footer>
</div>
<div id="tip" role="tooltip"></div>
<aside class="drawer" id="drawer" aria-label="Repeater detail"></aside>
<script id="report" type="application/json">__DATA__</script>
<script>__LEAFLET_JS__</script>
<script>__JS__</script>
</body>
</html>
"""

METHOD = """
<h2>Method</h2>
<h3>1. Raw packets, decoded locally</h3>
<p>Collectors only bring raw evidence: packet bytes, who heard them, when, the per-observation path, SNR and RSSI. Sources: any CoreScope analyzer (only <code>raw_hex</code> and observations are used), a meshcoretomqtt broker, your own companion radio or a JSONL log. Each packet is decoded from its header (route, type, version, transport codes, path length with 1/2/3-byte hashes) and its hash is recomputed (<code>sha256(type ‖ payload)</code>, as in the firmware) and compared with the server's. Node identities come from adverts whose Ed25519 signature is verified here. A directory import is only used as a seed for nodes not heard yet, and is flagged <em>seed</em>.</p>
<h3>2. Who relayed what: probabilistic hop resolution</h3>
<p>A hop is a 1–3 byte prefix of the relay's key. All observations of a packet form a propagation tree: each distinct path prefix is one physical transmission. Hidden states are the candidate nodes for each transmission plus "unknown node". Link plausibility comes from the distance between candidates (mostly local, long tail for tower sites) and, in a second pass, from links already seen unambiguously. The origin (adverts and discovery responses carry the full key) and the observers that heard each transmission anchor the tree. Sum-product belief propagation gives each hop's posterior. Every downstream count is weighted by that posterior, and only ≥0.6 counts as "this node relayed".</p>
<h3>3. Liveness: is the repeater up?</h3>
<p>Fixed thresholds ("silent &gt; 2 h") ignore that a busy repeater relays every few seconds while a quiet one relays a few times a day. Two choices replace them:</p>
<ul>
  <li><b>Time is measured in observer exposure.</b> A silence counts as the packets captured, since the last evidence, by the observers that normally capture this repeater, weighted by how much each one sees it. An observer outage or collector lag therefore never looks like a repeater outage.</li>
  <li><b>Each repeater is compared with its own bursty rhythm.</b> The probability that a silence of length x happens while it works is the length-biased residual of its own inter-evidence gaps: Σ max(g−x,0) / Σ g, with a smooth tail.</li>
  <li><b>A failure has to happen during the silence.</b> The prior probability of being down is 1 − exp(−λ·t) for a silence of t hours of wall-clock time (λ = one outage per repeater per month). A 20-minute lull of a busy repeater is then not an alarm, while hours of silence from a node that usually relays every few minutes is. Bayes gives P(alive): ≥0.9 up, ≥0.5 uncertain, ≥0.1 likely down, otherwise down.</li>
</ul>
<p>The last 5 minutes are not judged, because late observations are still arriving.</p>
<h3>4. Signal without the observer bias</h3>
<p>An analyzer's SNR is always measured at an observer, so it mixes the transmitter's quality with the observer's antenna, height and distance. Here every directed link tx→rx contributes its median SNR to the model <code>snr = μ + a[tx] + b[rx] + β·log10(distance) + ε</code>, fitted with ridge shrinkage (empirical-Bayes random effects). <code>a</code> is the transmit index (observer-independent), <code>b</code> the receiver bias, which is exactly what pollutes naive SNR. Samples come from three kinds of measurement:</p>
<ul>
  <li>last hop → observer;</li>
  <li><b>DISCOVER_RESP</b>, which carries the SNR at which the <em>repeater</em> heard the request. The requester is inferred: when no observer logged the request, the requester is the observer that collected the most responses;</li>
  <li><b>TRACE</b>, where each repeater writes the SNR of the previous hop.</li>
</ul>
<p>The RF pillar is the importance-weighted median of the debiased margin over the demodulation floor at 5 km.</p>
<p>Limit: only links that decode are ever seen (survivorship), which flattens the distance slope.</p>
<h3>5. Topology and resilience</h3>
<p>Consecutive resolved hops are radio links. Links carrying ≥2 expected packets form the relay graph. The analysis computes:</p>
<ul>
  <li>betweenness centrality (Brandes);</li>
  <li>k-core;</li>
  <li>cut vertices and bridges (Tarjan);</li>
  <li>for each cut vertex, the nodes it would isolate from the main component.</li>
</ul>
<h3>6. Traffic and airtime</h3>
<p>Each distinct transmission gets a LoRa time-on-air (Semtech formula; MeshCore preamble of 32 symbols at SF≤8) at the length it had on air, since the path grows by one hash per hop. Summed per repeater, this gives an observed lower bound of its TX duty cycle, to compare with the 10% limit of the 869.4–869.65 MHz band. Flood fan-out is the number of distinct transmissions seen per packet.</p>
<h3>7. Repeater clocks</h3>
<p>Every advert carries the sender's clock, signed. Its offset is the signed time minus the moment the advert went on air: the median reception time among the observers that heard it with the fewest hops, each observer's own clock offset removed. Those offsets are calibrated on transmissions heard by several observers at once. Three readings are kept apart:</p>
<ul>
  <li><b>Reboot</b>: without a battery-backed RTC, the clock restarts at a firmware epoch on every boot (MeshCore's volatile clock starts at 2024-05-15 10:52:31 UTC, newer builds at their build date). The advert sent at boot then lags by years. When the clock was right before, the node is shown as <em>reset at reboot</em>, not as broken. Every such reset counts as a reboot, which reveals power problems.</li>
  <li><b>Never set</b>: the clock lags by more than a day and was never right in the last week. For the volatile epoch, the lag gives the uptime.</li>
  <li><b>Wrong / drift</b>: the clock runs but is off. ≤5 min is ok and ≤1 h is drift, as in CoreScope.</li>
</ul>
<p>The series is cut wherever the clock jumps by more than an hour. Only the current stretch is summarised, by the median of its last 5 adverts, so a clock that was just set is not averaged with what it was before.</p>
<h3>8. Composite score</h3>
<p>The score is the weighted sum of five pillars, each on a 0–100 scale:</p>
<ul>
  <li><b>Liveness (30)</b>: importance-weighted mean P(alive). Importance = centrality + traffic + isolation impact. Retired repeaters, with no evidence for 72 h, are excluded.</li>
  <li><b>Resilience (20)</b>: share of live repeaters with ≥2 live neighbours, share not hanging on a single cut vertex, share in the main component.</li>
  <li><b>RF margin (20)</b>: 3 dB → 0, 15 dB → 100.</li>
  <li><b>Traffic continuity (15)</b>: the last 3 h of regional relays against the median of the same hours on previous days (the window mean until history exists), plus the share of floods relayed at least once.</li>
  <li><b>Airtime &amp; congestion (15)</b>: p90 repeater duty cycle against the legal limit, and the median flood path length.</li>
</ul>
<p>Intervals are 90% bootstrap intervals, over repeaters for liveness and RF. The other pillars are taken as fixed.</p>
<h3>Known limits</h3>
<ul>
  <li>Everything rests on packets that someone captured. The leave-one-out tables show how much each observer matters.</li>
  <li>Airtime and fan-out are lower bounds.</li>
  <li>Encrypted payloads are never decrypted.</li>
  <li>Positions are the ones nodes advertise.</li>
</ul>
"""


def render(report: dict, path: str | Path):
    css = (WEB / "style.css").read_text(encoding="utf-8")
    js = (WEB / "app.js").read_text(encoding="utf-8")
    data = json.dumps(report, default=list, separators=(",", ":"), ensure_ascii=False)
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    m = report["meta"]
    gen_dt = datetime.fromtimestamp(m["generated"], tz=timezone.utc)
    gen = gen_dt.strftime("%Y-%m-%d %H:%M UTC")
    sources = ", ".join(sorted({s["source"].split(":")[0] + ":" + s["source"].split(":")[-1] for s in m["sources"]})) or "local store"
    out = TEMPLATE
    for k, v in {
        "__TITLE__": html.escape(f"{m['region']['name']} MeshCore health · packet-level"),
        "__REGION__": html.escape(m["region"]["name"]),
        "__GENERATED_ISO__": gen_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), "__GENERATED__": gen, "__WINDOW__": f"{m['window_h']:g}",
        "__PACKETS__": f"{m['counts']['packets']:,}", "__OBS__": f"{m['counts']['observations']:,}",
        "__SOURCES__": html.escape(sources), "__VERSION__": html.escape(m["version"]),
        "__COMPUTE__": str(m.get("compute_s", "")), "__METHOD__": METHOD,
        "__CSS__": css,
    }.items():
        out = out.replace(k, v)
    # script first, data strictly last: node names are user-controlled and must not hit a placeholder
    # Leaflet 1.9.4 (BSD-2-Clause) is inlined so the page stays a single file; only map tiles are fetched
    leaflet_js = (WEB / "vendor" / "leaflet.js").read_text(encoding="utf-8")
    leaflet_css = (WEB / "vendor" / "leaflet.css").read_text(encoding="utf-8")
    out = out.replace("__LEAFLET_CSS__", leaflet_css, 1)
    out = out.replace("__LEAFLET_JS__", leaflet_js.replace("</script", "<\\/script"), 1)
    out = out.replace("__JS__", js.replace("</script", "<\\/script"), 1)
    head, tail = out.split("__DATA__", 1)
    out = head + data + tail
    Path(path).write_text(out, encoding="utf-8")
