// packets.json as meshinsight/packets.py writes it: nodes and observers are tables, a packet refers to
// them by index; tx = [parent, hash, node, confidence %, candidates, runner-up node, runner-up %],
// rx = [transmission (-1: the sender), observer, ms after the first reception, SNR, RSSI].
export const GENERATED = 1766053800;

export const packetsDoc = () => ({
  generated: GENERATED, window_h: 24, count: 3,
  nodes: [
    ["aa11aa11aa11", "Gent Noord", 51.07, 3.72], ["bb22bb22bb22", "Brugge Zuid", 51.19, 3.22],
    ["cc33cc33cc33", "Kortrijk", 50.83, 3.26], ["dd44dd44dd44", "Somewhere", null, null],
  ],
  observers: [["o1", "Obs Gent", 51.05, 3.7], ["o2", "Obs Brugge", 51.2, 3.2]],
  packets: [
    { h: "a1b2c3d4e5f60718", t: GENERATED - 30, type: "TXT_MSG", route: "flood", scope: false, hs: 2, o: 0, len: 42,
      tx: [[-1, "bb22", 1, 92, 1, null, 0], [0, "cc33", 2, 61, 3, 3, 30]],
      rx: [[-1, 0, 0, -3.5, -101], [0, 1, 850, 2.25, -95], [1, 0, 1500, null, null]], nobs: 4, cut: 0 },
    { h: "ffee000011112222", t: GENERATED - 90, type: "ADVERT", route: "flood", scope: true, hs: 1, o: 1, len: 100,
      tx: [], rx: [[-1, 1, 0, 5, -90]], nobs: 1, cut: 0 },
    { h: "0011223344556677", t: GENERATED - 200, type: "TRACE", route: "direct", scope: false, hs: 1, o: null, len: 12,
      tx: [[-1, "aa", 0, 88, 2, 1, 10]], rx: [[0, 0, 0, 1, -100]], nobs: 1, cut: 2, trace_snr: [4.25, -1] },
  ],
});

/** n packets, for the long list. */
export function manyPackets(n: number) {
  const doc = packetsDoc();
  const types = ["TXT_MSG", "ADVERT", "GRP_TXT", "REQ"];
  doc.packets = Array.from({ length: n }, (_, i) => ({
    h: i.toString(16).padStart(16, "0"), t: GENERATED - 10 * i, type: types[i % 4], route: "flood", scope: false, hs: 1,
    o: i % 3, len: 20, tx: [[-1, "bb22", 1, 80, 1, null, 0]], rx: [[0, 0, 0, 1, -100]], nobs: 1, cut: 0,
  }));
  doc.count = n;
  return doc;
}
