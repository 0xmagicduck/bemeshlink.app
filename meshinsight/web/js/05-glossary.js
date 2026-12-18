  // ------------------------------------------------------------------ glossary
  // Plain definitions, shown in Help and next to jargon: term("snr", "SNR") gives a button that
  // opens the definition (tap or click, Escape or a tap elsewhere closes it).
  const GLOSSARY = {
    repeater: [tr("Repeater"), tr("A fixed radio, usually on a roof, that passes messages on. The more repeaters hear each other, the further messages travel.")],
    companion: [tr("Companion"), tr("The radio you carry, paired with the MeshCore app on your phone. It sends and receives your messages but does not relay other people’s.")],
    observer: [tr("Observer"), tr("A receiver that forwards every packet it hears to the internet so this dashboard can analyse the mesh. It does not relay anything itself.")],
    hop: [tr("Hop"), tr("One jump of a message from one radio to the next. Crossing a region often takes several hops.")],
    flood: [tr("Flood"), tr("How MeshCore sends a message when no route is known yet: every repeater that hears it relays it once.")],
    advert: [tr("Advert"), tr("A signed message a node sends now and then to announce its name, position and key.")],
    path_hash: [tr("Path hash"), tr("The short address of each repeater a message went through, written into the message (1, 2 or 3 bytes). With 1 byte, many repeaters share the same address.")],
    snr: [tr("SNR"), tr("Signal-to-noise ratio, in dB: how far a signal stands above the background noise. LoRa still decodes signals a little below the noise, down to about −12 dB here.")],
    coverage: [tr("Coverage"), tr("Share of the area, or of the residents who live there, where a handheld radio at street level has at least an even chance of reaching the main mesh, according to the radio model. Residents come from the Kontur population grid.")],
    p_alive: [tr("P(alive)"), tr("Probability that a repeater works, from how regularly it usually relays and from what the observers that normally hear it receive now.")],
    main_mesh: [tr("Main mesh"), tr("The largest group of repeaters that can all reach each other.")],
    spof: [tr("Single point of failure"), tr("A repeater that alone links part of the mesh: if it stops, the nodes behind it are cut off.")],
    airtime: [tr("Airtime"), tr("The share of time a radio spends transmitting. On this band each device may transmit at most 10% of the time.")],
  };
  const STATE_HELP = {
    up: tr("Relays messages at its usual pace."),
    uncertain: tr("Quieter than usual, but not long enough to conclude: often temporary."),
    "likely-down": tr("Silent for much longer than its usual gaps, while the observers that normally hear it still receive other traffic."),
    down: tr("Silent for so long that a failure is almost certain."),
    idle: tr("Announces itself (adverts) but no relayed message from it has been seen."),
    retired: tr("No sign of life for 72 hours or more: switched off, moved or renamed."),
  };
  const term = (key, label) => `<button type="button" class="term" data-term="${key}" aria-expanded="false" aria-label="${esc(tr`${label}: definition`)}">${esc(label)}</button>`;
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest?.(".term");
    if (!b) return;
    ev.preventDefault();
    ev.stopPropagation();
    const [name, text] = GLOSSARY[b.dataset.term] || [b.textContent, ""];
    if (pinned === b) { hideTip(); return; }
    const r = b.getBoundingClientRect();
    hideTip();   // un-expands a term pinned before
    tip.setAttribute("aria-live", "polite");
    const html = `<b>${esc(name)}</b><div>${esc(text)}</div>`;
    showTip({ clientX: r.left, clientY: r.bottom - 6 }, html);
    b.setAttribute("aria-expanded", "true");
    pinned = b;
    // a live region that appears with its content stays silent: write it again once it is in the tree
    setTimeout(() => { if (pinned === b) tip.innerHTML = html; }, 100);
  });
