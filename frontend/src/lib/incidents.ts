// What an outage's codes mean in words (incidents.py): the same sentences as the pages to share (pages.py: CAUSES,
// CHECKS). A cause is what was seen at that moment, never a proof; "unknown" is the usual one.
import { pct } from "./format";
import { tr } from "./i18n";
import type { ActionCode, Incident } from "./report";

export function causeText({ code, evidence = {} }: Incident["cause"]) {
  const e = evidence as Record<string, number>;
  switch (code) {
    case "observer": return tr("The observer that heard it went silent at the same moment: the repeater may still be working.");
    case "radio_settings": return tr("It reports another radio setting than the network's.");
    case "restart": return tr("It came back with its clock reset: it restarted.");
    case "neighbours": return e.of === 1 ? tr("Its only known neighbour was silent at the same moment: it may only be out of earshot.")
      : tr`${e.n} of its ${e.of} known neighbours were silent at the same moment: it may only be out of earshot.`;
    case "reboots": return tr`It restarted ${e.n} times in ${e.days} days.`;
    case "night": return tr`It often goes silent in the evening and returns in the morning (${e.nights} nights in 30 days): a weak battery, or little traffic at night.`;
    case "busy": return tr`It was transmitting at least ${pct(e.duty_1h)} of the time just before.`;
    case "flapping": return tr`It had ${e.n} outages in ${e.days} days.`;
    default: return tr("Cause unknown. That is the usual case: nothing else was seen to change at that moment.");
  }
}

export const checkText = (code: ActionCode) => ({
  check_observer: tr("Check the observer's power and connection first."),
  check_radio: tr("Compare its frequency and radio profile with the network's."),
  check_power: tr("Check its power supply, then set its clock."),
  check_neighbours: tr("Look at its neighbours first."),
  check_battery: tr("Check the battery, and the solar panel if it has one."),
  lower_traffic: tr("Limit what it relays: set flood.max.unscoped 4, and a region scope."),
  check_power_antenna: tr("Check its power and antenna, then restart it."),
})[code];
