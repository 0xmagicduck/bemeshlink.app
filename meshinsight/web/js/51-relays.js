  // ------------------------------------------------------------ relay stories
  // A repeater's state in plain words, from its silence and its usual pace (table rows, record).
  function every(rateH) {
    if (!(rateH > 0)) return null;
    const min = 60 / rateH;
    return min < 1 ? `${fmt(Math.max(5, Math.round(min * 12) * 5), 0)} s` : min < 90 ? `${fmt(min, 0)} min` : `${fmt(min / 60, 1)} h`;
  }
  function relayStory(n) {
    const usual = every(n.rate_h);
    switch (n.status) {
      case "up": return usual ? tr`Relays normally, about every ${usual}. Last relay ${ago(n.gap_h)} ago.` : tr`Relays normally. Last relay ${ago(n.gap_h)} ago.`;
      case "uncertain": return usual ? tr`Quieter than usual: silent for ${ago(n.gap_h)} while it usually relays every ${usual}.` : tr`Quieter than usual: silent for ${ago(n.gap_h)}.`;
      case "likely-down": return usual ? tr`Silent for ${ago(n.gap_h)} while it usually relays every ${usual}: probably out of service.` : tr`Silent for ${ago(n.gap_h)}: probably out of service.`;
      case "down": return usual ? tr`Silent for ${ago(n.gap_h)} while it usually relays every ${usual}: out of service.` : tr`Silent for ${ago(n.gap_h)}: out of service.`;
      case "idle": return tr`Announces itself (last advert ${ago(n.last_advert_h)} ago) but no relayed message has been seen.`;
      default: return tr`No sign of life for ${ago(n.last_advert_h ?? n.gap_h)}.`;
    }
  }
