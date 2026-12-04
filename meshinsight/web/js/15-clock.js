  // -------------------------------------------------------------------- clocks
  // category from the whole advert series (clock.py), offset = signed time − reception (+ = ahead)
  const CLOCK = {
    ok: { label: tr("ok"), color: "--good" }, drift: { label: tr("drift"), color: "--warning" }, wrong: { label: tr("wrong"), color: "--serious" },
    reset: { label: tr("reset at reboot"), color: "--idle" }, unset: { label: tr("never set"), color: "--critical" },
  };
  function fmtOffset(s) {
    if (s === null || s === undefined) return "—";
    const a = Math.abs(s), side = s > 0 ? tr("ahead") : tr("behind");
    if (a >= 365 * 86400) return `${fmt(a / 86400 / 365, 1)}${tr(" y")} ${side}`;
    if (a >= 2 * 86400) return `${fmt(a / 86400, 0)}${tr(" d")} ${side}`;
    if (a >= 3600) return `${fmt(a / 3600, 0)} h ${side}`;
    if (a >= 60) return `${fmt(a / 60, 0)} min ${side}`;
    return `${fmt(a, 0)} s ${side}`;
  }
  function clockTitle(c) {
    if (c.category === "reset") return tr`Rebooted and the clock restarted at the firmware's default date; it was ${fmtOffset(c.good_before)} before the reboot. Usually set again soon.`;
    if (c.category === "unset") return tr`Clock never set since boot (${fmtOffset(c.offset_s)})${c.uptime_h !== null && c.uptime_h !== undefined ? `; up ${ago(c.uptime_h)} at its last advert` : ""}.`;
    return tr`Median of its last adverts: ${fmtOffset(c.offset_s)}${c.drift_s_day !== null && c.drift_s_day !== undefined ? ` · drift ${fmtS(c.drift_s_day, 1)} s/day` : ""}`;
  }
  function clockCell(c) {
    if (!c) return tr('<span class="muted" title="No signed advert in the last 7 days">—</span>');
    const k = CLOCK[c.category] || { label: c.category, color: "--idle" };
    const txt = c.category === "drift" || c.category === "wrong" ? fmtOffset(c.offset_s) : k.label;
    const reb = c.reboots >= 2 ? tr` <span class="tag" title="reboots seen this week through clock resets">${c.reboots}× reboot</span>` : "";
    if (c.category === "ok") return `<span class="muted" title="${esc(clockTitle(c))}">${esc(k.label)}</span>${reb}`;
    return `<span class="pill" title="${esc(clockTitle(c))}">${dot(k.color)}${esc(txt)}</span>${reb}`;
  }
