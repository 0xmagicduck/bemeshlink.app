// Plain definitions of the mesh's jargon (web/js/05-glossary.js): opened from a <Term> next to the
// word, listed in Help. Read when drawn, once the page language is set.
import { tr } from "./i18n";
import type { Status } from "./report";

export type TermId = "meshcore" | "repeater" | "followed" | "companion" | "observer" | "hop" | "flood" | "advert" | "path_hash" | "snr" | "coverage"
  | "p_alive" | "main_mesh" | "spof" | "airtime" | "log_loss" | "brier" | "auc" | "ece";

/** Each term: [name, definition]. */
export const glossary = (): Record<TermId, [string, string]> => ({
  meshcore: ["MeshCore", tr("The radio system this site watches: short messages from one small radio to another, passed on by repeaters, without internet or a mobile network. The mesh is the radios and repeaters that use it here.")],
  repeater: [tr("Repeater"), tr("A fixed radio, usually on a roof, that passes messages on. The more repeaters hear each other, the further messages travel.")],
  followed: [tr("Followed repeater"), tr("A repeater heard often enough for an outage to show within a day. The figures of this site count these; the others are heard too rarely to judge.")],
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
  log_loss: [tr("Log loss"), tr("How badly a forecast was wrong, counted in nats: being sure and wrong costs the most. Lower is better, and always answering 50% scores 0.693.")],
  brier: [tr("Brier"), tr("The average squared gap between the predicted chance and what happened (0 or 1). Lower is better, and always answering 50% scores 0.25.")],
  auc: ["AUC", tr("How often a case that came true had been given a higher chance than one that did not: 1 is perfect, 0.5 is a coin toss.")],
  ece: ["ECE", tr("The average gap between the predicted chances and the share that came true. A forecast of 70% should come true 7 times in 10.")],
});

/** What each repeater state means, in plain words. */
export const stateHelp = (): Record<Status, string> => ({
  up: tr("Relays messages at its usual pace."),
  uncertain: tr("Quieter than usual, but not long enough to conclude: often temporary."),
  "likely-down": tr("Silent for much longer than its usual gaps, while the observers that normally hear it still receive other traffic."),
  down: tr("Silent for so long that a failure is almost certain."),
  idle: tr("Announces itself (adverts) but no relayed message from it has been seen."),
  retired: tr("Silent for 72 hours without ever being heard often enough to be followed, or replaced by a newer key under the same name. After 7 days without a sign of life, it leaves the site."),
});
