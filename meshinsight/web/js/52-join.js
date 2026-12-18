  // ---------------------------------------------------------------------- join
  // How to join the mesh, from what the analysis measured: the radio profile the region's
  // receptions use, how its repeaters are named and how far 2-byte path hashes have spread.
  function joinView() {
    const R = D.meta.radio, P = R.preset || { mhz: null, bw_khz: R.bw_khz, sf: R.sf, cr: R.cr, cr_share: null };
    const freq = P.mhz ? `${fmt(P.mhz, 3)} MHz` : "—";
    const line = `${freq} · ${fmt(P.bw_khz, 1)} kHz · SF${P.sf} · CR${P.cr}`;
    $("#join-preset").innerHTML = `<h2>${esc(tr("Radio settings used in the region"))}</h2>
      <p class="cap">${esc(tr("Every radio of the mesh must use exactly these values, or it will hear nothing."))}</p>
      <dl class="preset">
        <div><dt>${esc(tr("Frequency"))}</dt><dd>${esc(freq)}</dd></div>
        <div><dt>${esc(tr("Bandwidth"))}</dt><dd>${esc(fmt(P.bw_khz, 1))} kHz</dd></div>
        <div><dt>${esc(tr("Spreading factor"))}</dt><dd>SF${esc(P.sf)}</dd></div>
        <div><dt>${esc(tr("Coding rate"))}</dt><dd>CR${esc(P.cr)}</dd></div>
      </dl>
      <p class="node-links"><button type="button" class="btn" id="join-copy">${esc(tr("Copy the settings"))}</button>${P.cr_share ? `<span class="muted small">${esc(tr`Measured on ${pct(P.cr_share)} of the receptions in the window.`)}</span>` : ""}</p>`;
    $("#join-copy").onclick = async (ev) => {
      try { await navigator.clipboard.writeText(line); ev.target.textContent = tr("Copied"); } catch { ev.target.textContent = line; }
    };
    // #BEmesh repeater settings (2026): EU/UK Narrow, 2-byte path hashes, 17 dBm, 10 % duty cycle,
    // flood adverts every 47 h, no zero-hop advert, unscoped floods kept to 4 hops
    const cli = ["set radio 869.618,62.5,8,8", "set path.hash.mode 1", "set tx 17", "set dutycycle 10", "set loop.detect moderate",
      "set flood.advert.interval 47", "set advert.interval 0", "set flood.max.unscoped 4"].join("\n");
    $("#join-cli").textContent = cli;
    $("#join-cli-copy").onclick = async (ev) => {
      try { await navigator.clipboard.writeText(cli); ev.target.textContent = tr("Copied"); } catch { ev.target.textContent = tr("Select the commands above to copy them"); }
    };
    const reg = D.nodes.filter((n) => n.region && n.status !== "retired");
    const named = reg.filter((n) => /^BE-[A-Z0-9]+-/i.test(n.name));
    const example = (named.filter((n) => /^BE-BRU-/i.test(n.name)).sort((a, b) => b.importance - a.importance)[0] || named[0])?.name;
    const steps = [
      [tr("Get a radio"), `${esc(tr("A LoRa radio for the 868 MHz band that MeshCore supports. To chat from your phone, a small companion radio. To extend the mesh, a repeater installed outdoors and as high as possible."))} <a href="#map?reach=1">${esc(tr("Check first whether a handheld works where you live"))}</a>`],
      [tr("Install MeshCore"), `${esc(tr("Use the official web flasher, linked from the MeshCore documentation: the companion firmware for a phone, the repeater firmware for a fixed site."))} <a href="https://docs.meshcore.io/" target="_blank" rel="noopener noreferrer">docs.meshcore.io ↗</a>`],
      [tr("Set the radio"), esc(tr`Enter the settings above (${line}) in the app or in the repeater settings.`)],
      [tr("Choose a name"), esc(named.length >= reg.length / 3 && example ? tr`${named.length} of the ${reg.length} repeaters in the region follow the BE-AREA-NAME pattern, for example ${example}. Following it makes your node easy to place.` : tr("Pick a name that says where the node is, so others can place it."))],
      [tr("Repeaters: pick a free prefix"), `${esc(tr("Before installing a repeater, give it a key whose first bytes no repeater nearby uses."))} <button type="button" class="link" id="join-to-prefix">${esc(tr("Pick a prefix below"))}</button>`],
      [tr("Check that you are heard"), `${esc(tr("Send an advert. If an observer hears it, your node appears here at the next update (every 15 minutes): search for it with the magnifier (Ctrl+K)."))} <a href="#heard">${esc(tr("Or follow it live: Am I heard?"))}</a>`],
    ];
    $("#join-steps").innerHTML = steps.map(([title, body]) => `<li><b>${esc(title)}</b><span>${body}</span></li>`).join("");
    $("#join-to-prefix").onclick = () => { $("#join-prefix").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); $("#px-locate").focus({ preventScroll: true }); };
    prefixPanel();
    const hs = D.traffic.hash_size_mix || {}, total = (hs["1"] || 0) + (hs["2"] || 0) + (hs["3"] || 0);
    const multi = total ? ((hs["2"] || 0) + (hs["3"] || 0)) / total : null;
    $("#join-hash").innerHTML = `<h2>${tr`${term("path_hash", tr("Path hashes"))}: 1 or 2 bytes?`}</h2>
      ${multi === null ? "" : `<p class="join-share"><b>${pct(multi)}</b> ${esc(tr("of the region’s floods already use 2- or 3-byte path hashes."))}</p>`}
      <ul class="plain-list">
        <li>${esc(tr("With 1 byte, many repeaters share the same address, so routes are ambiguous. 2 bytes remove almost all of the confusion."))}</li>
        <li>${esc(tr("MeshCore 1.14 and later relay 2- and 3-byte path hashes; older repeaters drop those packets. Repeater owners: update first."))}</li>
        <li>${esc(tr("The sender chooses the size. In the companion app, the preferred path hash size is in the experimental settings. On a repeater, the command set path.hash.mode 1 makes its own adverts use 2 bytes."))}</li>
      </ul>
      <p class="muted small">${esc(tr("Source: MeshCore blog, “Path diagnostics improvements”, March 2026."))} <a href="https://blog.meshcore.io/2026/03/06/path-diagnostics-improvements" target="_blank" rel="noopener noreferrer">blog.meshcore.io ↗</a></p>`;
  }
