"""Render the self-contained dashboard (single HTML file, GitHub Pages friendly)."""
from __future__ import annotations

import html
import json
import re
from urllib.parse import quote
from datetime import datetime, timezone
from pathlib import Path

from .api import MCP_PATH, PREFIX, openapi

WEB = Path(__file__).with_name("web")

TEMPLATE = """<!DOCTYPE html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="icon" type="image/svg+xml" href="__ICON__">
<link rel="manifest" href="manifest.webmanifest">
<link rel="apple-touch-icon" href="app-192.png">
<meta name="theme-color" content="#103b3b">
<link rel="alternate" hreflang="__OTHER_LANG__" href="__OTHER_PAGE__">
<meta name="description" content="Packet-level, observer-debiased health analysis of the __REGION__ MeshCore mesh">
<style>__LEAFLET_CSS__</style>
<style>__CSS__</style>
</head>
<body>
<a class="skip" href="#content">Skip to content</a>
<div class="wrap">
  <header class="top">
    <div class="brand">
      <img class="brand-mark" src="__ICON__" alt="" width="44" height="44">
      <div><h1>BruMesh <span>Insight</span></h1><p class="sub">__REGION__ · MeshCore network health</p></div>
    </div>
    <div class="header-tools dashboard-tools">
      <div class="freshness"><span class="age" id="age" aria-live="polite"></span><span class="sub">Last packet <time id="gen" datetime="__GENERATED_ISO__">__GENERATED__</time></span></div>
      <button class="btn" type="button" id="install" hidden>Install</button>
      <button class="btn" type="button" id="alerts" aria-pressed="false" hidden>Alerts</button>
      <nav class="dashboard-access" aria-label="API and MCP">
        <a class="btn locale" href="__API_PAGE__">API</a>
        <a class="btn locale dashboard-mcp" href="__API_PAGE__#mcp">Install MCP</a>
      </nav>
      <a class="btn locale" id="language" href="__OTHER_PAGE__" hreflang="__OTHER_LANG__" lang="__OTHER_LANG__" aria-label="__OTHER_LABEL__">__OTHER_LANG_SHORT__</a>
      <button class="btn" id="theme" aria-label="Dark theme" title="Toggle light and dark theme"><svg width="15" height="15" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M6 1a5 5 0 0 1 0 10z" fill="currentColor"/></svg></button>
    </div>
  </header>

  <nav class="tabs" role="tablist" aria-label="Dashboard views">
    <button data-tab="overview" role="tab">Overview</button>
    <button data-tab="repeaters" role="tab">Repeaters</button>
    <button data-tab="map" role="tab">Map &amp; topology</button>
    <button data-tab="signal" role="tab">Signal (debiased)</button>
    <button data-tab="radio" role="tab">Radio model</button>
    <button data-tab="planner" role="tab">Planner</button>
    <button data-tab="traffic" role="tab">Traffic &amp; airtime</button>
    <button data-tab="observers" role="tab">Observers</button>
    <button data-tab="quality" role="tab">Data quality</button>
    <button data-tab="method" role="tab">Method</button>
  </nav>
  <p class="notification-status" id="alert-status" role="status" hidden></p>
  <div class="stale-banner" id="stale" role="status" hidden></div>

  <main id="content">
  <noscript><p class="card">Enable JavaScript to view the dashboard. <a href="report.json">Download report JSON</a></p></noscript>
  <section class="panel" id="tab-overview">
    <div class="hero">
      <div class="card score-tile" id="score"></div>
      <div class="card"><h2>What drives the score</h2><div class="pillars" id="pillars"></div></div>
    </div>
    <section class="kpis" id="kpis" aria-label="Network indicators"></section>
    <div class="overview-grid">
      <div class="card">
        <h2>Network findings</h2><ul class="insights" id="insights"></ul>
        <details class="findings-more" id="findings-more" hidden><summary>More findings</summary><ul class="insights" id="other-insights"></ul></details>
      </div>
      <div class="stack">
        <div class="card"><div class="card-heading"><h2>Repeater status</h2><button class="btn" data-view="repeaters">View repeaters</button></div><div id="status-bar"></div></div>
        <div class="card"><h2>Composite score over time</h2><div class="legend" id="history-legend"></div><div id="history"></div></div>
      </div>
    </div>
  </section>

  <section class="panel" id="tab-repeaters">
    <div class="card">
      <h2>Repeater directory</h2>
      <div class="toolbar">
        <input type="search" id="rep-q" placeholder="Filter by name or key prefix…" aria-label="Filter repeaters">
        <select id="rep-scope" class="btn" aria-label="Scope"><option value="region">Region only</option><option value="all">Region + neighbours</option></select>
        <span id="rep-chips" style="display:flex;gap:6px;flex-wrap:wrap"></span>
      </div>
      <p id="rep-count" class="muted" role="status"></p><div id="rep-table"></div>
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

  <section class="panel" id="tab-radio">
    <div id="ra-body">
    <p class="card data-note" id="ra-terrain"></p>
    <section class="kpis" id="ra-kpis"></section>
    <div class="grid2">
      <div class="card"><h2>Path loss once the missing links are modelled</h2>
        <p class="cap">One dot per directed link touching the region: its mean SNR, estimated from what was decoded <em>and</em> what was not (failed attempts, saturated readings, pairs that never decoded). Black: fitted distance law. Dashed orange: the naive fit on decoded links only, flattened because weak links are never seen.</p>
        <div class="legend"><span><i style="background:var(--s1)"></i>Observer-measured</span><span><i style="background:var(--s2)"></i>Repeater-measured</span><span><i style="background:var(--ink-2)"></i>Never decoded</span>
          <label style="margin-left:auto"><input type="checkbox" id="ra-silent" checked> show never-decoded pairs</label></div>
        <div id="ra-scatter"></div></div>
      <div class="card"><h2>Chance that a link works, by distance</h2>
        <p class="cap">For a pair never measured: the chance that nothing blocks the path, times the chance that its signal clears the decode threshold over the unknown shadowing. The grey line is the blockage part alone; even short paths in a city meet a building now and then.</p>
        <div class="legend" id="ra-plink-legend"></div><div id="ra-plink"></div></div>
    </div>
    <div class="grid2" style="margin-top:16px">
      <div class="card"><h2>SNR as the radios report it</h2>
        <p class="cap">Every reception in the window. Nothing is logged below the decode threshold (truncation), and the estimate stops climbing in the low teens (saturation): above the orange line the model reads the signal from the RSSI and the receiver's noise floor instead.</p>
        <div id="ra-hist"></div></div>
      <div class="card"><h2>Does the model predict what gets decoded?</h2>
        <p class="cap">Compare fitted and calibrated packet probabilities with observed reception. The calibration for each transmitter is learned from other transmitter groups in this window.</p>
        <div id="ra-calib"></div></div>
    </div>
    <div class="grid2" style="margin-top:16px">
      <div class="card"><h2>Receiver noise above the thermal floor</h2>
        <p class="cap">Estimated receiver noise above the thermal floor and assumed noise figure. ● marks observers in the region.</p>
        <div id="ra-noise"></div></div>
      <div class="stack">
        <div class="card"><h2>Daily noise profile</h2><p class="cap">Median over observers of the hourly noise floor minus their own median floor.</p><div id="ra-diurnal"></div><p class="muted" id="ra-offband"></p></div>
      </div>
    </div>
    <div class="card" style="margin-top:16px"><h2>Receivers</h2><p class="cap">Calibration of every observer from its SNR and RSSI, and its part in the censored model.</p><div id="ra-recv"></div></div>
    <div class="card" style="margin-top:16px"><h2>Range of regional repeaters</h2><p class="cap">From the transmit effect of each repeater in the censored model, toward an average node and toward a handheld at street level. Click a row for the detail.</p><div id="ra-tx"></div></div>
    </div>
  </section>

  <section class="panel" id="tab-planner">
    <div id="pl-body">
    <section class="kpis" id="pl-kpis"></section>
    <div class="plan-grid">
      <div class="card mapbox">
        <h2>Where a new repeater or observer would help most</h2>
        <p class="cap">Green wash: chance that a handheld at street level reaches some repeater today. Dot colours: <span style="color:var(--good)">●</span> well connected, <span style="color:var(--warning)">●</span> hangs on a single repeater, <span style="color:var(--critical)">●</span> outside the main mesh. Numbered pins: the sites ranked for the chosen objective. <b>Click anywhere on the map</b> to test a repeater there.</p>
        <div class="toolbar" id="pl-obj">
          <button class="btn" data-o="greedy">Deployment plan</button><button class="btn" data-o="balanced">Balanced</button><button class="btn" data-o="resilience">Resilience</button><button class="btn" data-o="coverage">Coverage</button><button class="btn" data-o="observer">Observer sites</button>
          <label class="muted" style="margin-left:auto">Site tested on click <select id="pl-off" class="btn"><option value="-10">Window / street level (−10 dB)</option><option value="0">Average rooftop (0 dB)</option><option value="6">High roof, good antenna (+6 dB)</option><option value="12">Tower or hilltop (+12 dB)</option></select></label>
        </div>
        <div id="planmap"></div>
        <form class="toolbar coordinates" id="pl-coordinates">
          <label>Latitude <input name="lat" type="number" step="any" min="-90" max="90" required></label>
          <label>Longitude <input name="lon" type="number" step="any" min="-180" max="180" required></label>
          <button class="btn" type="submit">Test site</button>
        </form>
      </div>
      <div class="card" id="pl-side" aria-live="polite"></div>
    </div>
    <div class="card" style="margin-top:16px"><h2>Repeater deployment sequence</h2><p class="cap">Each step adds a site with predicted links, then reevaluates the remaining candidates. The resilience figures show freed dependencies, joins to the main mesh and second neighbours.</p><div id="pl-greedy"></div></div>
    <div class="card" style="margin-top:16px"><h2>Upgrades that pay off</h2><p class="cap">Each live regional repeater scored as if it gained the upgrade (better antenna, low-loss cable, more height): new links it would make, repeaters it would secure, handheld coverage it would add. Click a row for the repeater.</p><div id="pl-upg"></div></div>
    <p class="muted" id="pl-terrain"></p>
    <p class="muted" id="pl-assume" style="margin-top:10px"></p>
    </div>
  </section>

  <section class="panel" id="tab-traffic">
    <div class="card"><h2>Relays by regional repeaters per hour</h2><p class="cap">Distinct packets relayed by a regional repeater (posterior-weighted).</p><div class="legend" id="tr-relays-legend"></div><div id="tr-relays"></div></div>
    <div class="grid2" style="margin-top:16px">
      <div class="card"><h2>Regional transmit airtime per hour</h2><p class="cap">LoRa time-on-air of every observed regional transmission (SF/BW/CR of the selected profile). Lower bound: unseen relays are missing.</p><div id="tr-air"></div></div>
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

  </main>
  <footer><span>BruMesh Insight · __WINDOW__ h window · __SOURCES__ · computed in __COMPUTE__ s</span><a href="report.json">Download report JSON</a></footer>
</div>
<div id="tip" role="tooltip"></div>
<dialog class="drawer" id="drawer" aria-label="Repeater detail"></dialog>
<script id="report" type="application/json">__DATA__</script>
<script>__LEAFLET_JS__</script>
<script id="translations" type="application/json">__TRANSLATIONS__</script>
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
<p>Limit: only links that decode are ever seen (survivorship), which flattens the distance slope. This fixed-effects fit is therefore kept only as a comparison of slopes. Every node effect shown (transmit and receive index, 5 km margin, ranges, link predictions both ways) and the RF component of the score come from the censored radio model of section 9, which corrects for it.</p>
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
<p>The score is the weighted mean of the available pillars, each on a 0–100 scale.</p>
<ul>
  <li><b>Liveness (30)</b>: importance-weighted mean P(alive). Importance = centrality + traffic + isolation impact. Retired repeaters, with no evidence for 72 h, are excluded.</li>
  <li><b>Resilience (20)</b>: share of live repeaters with ≥2 live neighbours, share not hanging on a single cut vertex, share in the main component.</li>
  <li><b>RF margin (20)</b> is the importance-weighted median of the probability of decoding a packet at 5 km on a typical open path, using the estimated decoding threshold and packet fading. Sparse radio data fall back to the historical margin estimator.</li>
  <li><b>Traffic continuity (15)</b>: the last 3 h of regional relays against the median of the same hours on previous days (the window mean until history exists), plus the share of floods relayed at least once.</li>
  <li><b>Airtime &amp; congestion (15)</b>: p90 repeater duty cycle against the legal limit, and the median flood path length.</li>
</ul>
<p>Intervals are 90% bootstrap intervals, over repeaters for liveness and RF. The other pillars are taken as fixed.</p>
<h3>9. Radio model: what the decoded packets do not show</h3>
<p>Three things bend every signal statistic built on decoded packets alone. Nothing below the decode threshold is ever logged (truncation). The SX126x SNR estimate stops climbing in the low teens (saturation). Pairs that never decode do not appear at all. On this mesh the naive distance slope comes out near an exponent of 0.7, where free space is 2. The radio model repairs each of them:</p>
<ul>
  <li><b>Receiver calibration.</b> For every observer, the slope of RSSI on SNR at low SNR tells whether its RSSI is the packet's own power (slope ≈ 1) or the whole channel's. Its noise floor is the median of RSSI − SNR on weak receptions, and its desense is that floor minus kTB + a 6 dB noise figure. The hourly floor gives the daily profile.</li>
  <li><b>Saturation.</b> Above an SNR of 10 dB the reading is replaced by RSSI − noise floor. Without a usable RSSI, or when the front end compresses (RSSI above −45 dBm), the reading is only a lower bound (right-censored).</li>
  <li><b>Failed attempts.</b> Some observers log every copy of a flood they hear. Every transmission that another receiver heard and that such an observer, online and within 60 km, did not log is a failed attempt. Those failures enter the likelihood as censored readings below the threshold (Tobit), discounted by the observer's availability, since a busy repeater-observer misses copies while it transmits. Decoded readings from the other observers are truncated at the threshold.</li>
  <li><b>The model.</b> <code>y = μ + e[tx] + b[rx] + β·(log10 d − x̄) + u + ε</code>. Link shadowing <code>u</code> is Student-t (ν = 4), so a line-of-sight link 30 dB above the law, or a hop put at the wrong distance, does not drag the slope. Packet fading <code>ε</code> is Gaussian. The node effects are shrunk towards zero. A pair is blocked, and then never decodes, with probability <code>π(d) = logistic(a0 + a1·log10 d)</code>, as in line-of-sight / non-line-of-sight channel models.</li>
  <li><b>Fit.</b> EM accelerated by SQUAREM. Each link's mean gets its posterior moments under its own censored likelihood: quadrature for links with few packets, a closed probit-normal form for silent pairs. Then come the Student-t weights and blockage responsibilities, and a weighted ridge refit of the fixed effects. Each link counts once, whatever its packet count. A bootstrap over links gives the interval of the exponent. The effective decode threshold is the 0.3% quantile of all reported SNR, kept within 4 dB of the datasheet value.</li>
  <li><b>Convergence and warm start.</b> EM stops once two cycles in a row move every parameter by less than a negligible amount: 0.006 dB for the intercept, 0.015 dB per decade for the slope, 0.015 dB for each node effect. Blockage and a steep slope trade off along a flat ridge where EM creeps, so a looser rule stops part-way. Every run starts from the parameters of the previous one, saved in the store: a few dozen iterations then suffice instead of several hundred. The leave-one-observer-out check refits the transmit effects without that observer's links, starting from the full fit.</li>
</ul>
<p>Link predictions integrate blockage and shadowing through <code>P(link) = (1 − π(d))·T4((m − c)/τ)</code>. Packet predictions also integrate fading. The calibration chart compares predicted reception with counted attempts, with an empirical correction cross-fitted by transmitter in the same time window.</p>
<h3>10. Node planner</h3>
<p>A grid of candidate sites, 1.5 km apart, covers the region plus 3 km. For each site, a hypothetical repeater of average quality gets its predicted links: every live node it would reach both ways with P ≥ 50%. Three objectives are scored:</p>
<ul>
  <li><b>Resilience</b> is recomputed on the live relay graph with the new links: 3 × regional repeaters taken off a single point of failure + 4 × repeaters joined to the main mesh + 1 × repeaters given a second neighbour.</li>
  <li><b>Coverage</b> is the expected km² of the region where a handheld at street level (−10 dB) gains a working link, times the chance that the new repeater reaches the main mesh at all.</li>
  <li><b>Observation</b> counts the repeaters seen by 2 observers or fewer that an observer placed there would hear: these are the liveness blind spots.</li>
</ul>
<p>The plan takes the best balanced site, adds it with its links, re-scores the rest, and repeats three times. Each live regional repeater is also scored as if it gained 6 dB. Clicking the map runs the same computation in the page. When a terrain grid is available, the model uses its elevation profile to estimate diffraction. Buildings and exact antenna heights are not modelled. A site the planner likes is a place to look for a high, clear roof.</p>
<h3>Known limits</h3>
<ul>
  <li>Everything rests on packets that someone captured. The leave-one-out tables show how much each observer matters.</li>
  <li>Airtime and fan-out are lower bounds.</li>
  <li>Encrypted payloads are never decrypted.</li>
  <li>Positions are the ones nodes advertise.</li>
  <li>The radio model and planner use measured radio effects and the terrain grid where available. Receivers that do not log every copy only contribute truncated readings.</li>
</ul>
"""


def _script_json(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).replace(
        "<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _localize_template(template, messages):
    def translated(match):
        value = match["text"]
        key = html.unescape(value.strip())
        if key not in messages:
            return match.group()
        start, end = match.span("text")
        offset = match.start()
        left = value[:len(value) - len(value.lstrip())]
        right = value[len(value.rstrip()):]
        return match.group()[:start - offset] + left + html.escape(messages[key]) + right + match.group()[end - offset:]

    return re.sub(r'(>)(?P<text>[^<>]+)(<)', translated, re.sub(
        r'\b(?:aria-label|title|placeholder|content|data-copied|data-failed)="(?P<text>[^"]+)"', translated, template))


def render(report: dict, path: str | Path, lang: str = "fr"):
    french = lang == "fr"
    messages = json.loads((WEB / "fr.json").read_text(encoding="utf-8")) if french else {}
    icon = "data:image/svg+xml," + quote((WEB / "favicon.svg").read_text(encoding="utf-8").strip())
    css = (WEB / "style.css").read_text(encoding="utf-8")
    js = (WEB / "app.js").read_text(encoding="utf-8")
    data = _script_json(report)
    m = report["meta"]
    gen_dt = datetime.fromtimestamp(m["generated"], tz=timezone.utc)
    gen = gen_dt.strftime("%Y-%m-%d %H:%M UTC")
    sources = ", ".join(sorted({s["source"].split(":")[0] for s in m["sources"]}))
    region = "Bruxelles" if french and m["region"]["name"] == "Brussels" else m["region"]["name"]
    title = f"BruMesh Insight · Réseau MeshCore de {region}" if french else f"BruMesh Insight · {region} MeshCore health"
    other = "en" if french else "fr"
    out = _localize_template(TEMPLATE, messages) if french else TEMPLATE
    assets = {
        "__TITLE__": html.escape(title),
        "__REGION__": html.escape(region),
        "__LANG__": lang,
        "__OTHER_LANG__": other,
        "__OTHER_LANG_SHORT__": other.upper(),
        "__OTHER_LABEL__": "English" if french else "Français",
        "__OTHER_PAGE__": "index.en.html" if french else "index.html",
        "__API_PAGE__": "api.html" if french else "api.en.html",
        "__ICON__": icon,
        "__GENERATED_ISO__": gen_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "__GENERATED__": gen if m.get("last_reception", m["generated"]) is not None else "—",
        "__WINDOW__": f"{m['window_h']:g}",
        "__SOURCES__": html.escape(sources or ("base locale" if french else "local store")),
        "__COMPUTE__": str(m.get("compute_s", "")),
        "__METHOD__": (WEB / "method.fr.html").read_text(encoding="utf-8") if french else METHOD,
        "__CSS__": css,
        "__LEAFLET_CSS__": (WEB / "vendor" / "leaflet.css").read_text(encoding="utf-8"),
        "__LEAFLET_JS__": (WEB / "vendor" / "leaflet.js").read_text(encoding="utf-8").replace("</script", "<\\/script"),
        "__TRANSLATIONS__": _script_json(messages),
        "__JS__": js.replace("</script", "<\\/script"),
        "__DATA__": data,
    }
    # Substitute in one pass so names and embedded assets cannot trigger a second replacement.
    out = re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), out)
    Path(path).write_text(out, encoding="utf-8")


def _api_field(parameter, messages):
    name = parameter["name"]
    description = parameter["description"]
    description = html.escape(messages.get(description, description))
    schema = parameter["schema"]
    if schema["type"] == "boolean" or "enum" in schema:
        choices = schema.get("enum", ("true", "false"))
        any_value = html.escape(messages.get("Any", "Any"))
        options = [f'<option value="">{any_value}</option>']
        options += [f'<option value="{value}">{html.escape(messages.get(value, value))}</option>' for value in choices]
        control = f'<select name="{name}">{"".join(options)}</select>'
    elif schema["type"] == "integer":
        control = (f'<input type="number" name="{name}" min="{schema["minimum"]}" '
                   f'max="{schema["maximum"]}" placeholder="{schema["default"]}">')
    elif parameter["required"]:
        control = f'<input type="text" name="{name}" required pattern="(?!\\.{{1,2}}$).+">'
    else:
        control = f'<input type="text" name="{name}" maxlength="{schema["maxLength"]}">'
    return f'<label><code>{name}</code><span class="sub">{description}</span>{control}</label>'


def render_api(lang="fr", origin=""):
    french = lang == "fr"
    messages = json.loads((WEB / "api.fr.json").read_text(encoding="utf-8")) if french else {}
    template = _localize_template((WEB / "api.html").read_text(encoding="utf-8"), messages)
    routes = []
    open_response = html.escape(messages.get("Open JSON response", "Open JSON response"))
    for path, methods in openapi()["paths"].items():
        operation = methods["get"]
        title = operation["summary"]
        title = html.escape(messages.get(title, title))
        fields = "".join(_api_field(parameter, messages) for parameter in operation["parameters"])
        routes.append(
            '<details class="api-route">'
            f'<summary><span class="verb">GET</span><code class="route-path">{path}</code>'
            f'<span class="route-title">{title}</span></summary>'
            f'<form data-endpoint="{html.escape(origin + path, quote=True)}">'
            f'<div class="api-fields">{fields}</div>'
            f'<button type="submit" class="btn" hidden>{open_response}</button></form></details>'
        )
    assets = {
        "__LANG__": lang,
        "__OTHER_LANG__": "en" if french else "fr",
        "__OTHER_LANG_SHORT__": "EN" if french else "FR",
        "__OTHER_LABEL__": "English" if french else "Français",
        "__OTHER_PAGE__": "api.en.html" if french else "api.html",
        "__DASHBOARD__": "index.html" if french else "index.en.html",
        "__NODES_URL__": html.escape(f"{origin}{PREFIX}/nodes", quote=True),
        "__MCP_URL__": html.escape(origin + MCP_PATH, quote=True),
        "__ROUTES__": "\n".join(routes),
        "__CSS__": (WEB / "style.css").read_text(encoding="utf-8"),
        "__API_CSS__": (WEB / "api.css").read_text(encoding="utf-8"),
        "__API_JS__": (WEB / "api.js").read_text(encoding="utf-8"),
    }
    return re.sub(r"__[A-Z_]+__", lambda m: assets.get(m[0], m[0]), template)
