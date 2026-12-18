"""Public calibration, conditional delivery and observed flood cost.

Only future probes score frozen coverage grids. Raw probe identities remain in private
analysis state. Packet-derived delivery is conditional on independently witnessed TX;
it cannot measure transmissions missed by every collector.
"""
from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timezone

from . import coverage as COV
from . import wardrive as WD
from .planner import Proj
from .signal import _q

VALIDATION_DAYS = 30
FORECAST_INTERVAL_S = 86400


def wilson(ok: float, n: float) -> list[float] | None:
    if n <= 0:
        return None
    z = 1.959963984540054
    p = ok / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, mid - half), min(1.0, mid + half)]


def metrics(rows: list[dict]) -> dict:
    """Proper binary scores, tied-rank AUC, reliability with raw/effective counts."""
    n = len(rows)
    sw = sum(r['w'] for r in rows)
    out = {'source': 'measured', 'n': n, 'n_effective': sw,
           'brier': None, 'log_loss': None, 'auc': None, 'ece': None, 'reliability': []}
    if not sw:
        return out
    out['brier'] = sum(r['w'] * (r['p'] - r['y']) ** 2 for r in rows) / sw
    out['log_loss'] = -sum(r['w'] * math.log(max(1e-12, r['p'] if r['y'] else 1 - r['p'])) for r in rows) / sw
    bins = defaultdict(list)
    for r in rows:
        bins[min(9, int(r['p'] * 10))].append(r)
    ece = 0.0
    for k, rs in sorted(bins.items()):
        w = sum(r['w'] for r in rs)
        p = sum(r['w'] * r['p'] for r in rs) / w
        y = sum(r['w'] * r['y'] for r in rs) / w
        ece += w * abs(p - y) / sw
        # Weighted groups are spatial/day deduplicated; interval is descriptive, not iid proof.
        out['reliability'].append({'bin': [k / 10, (k + 1) / 10], 'n': len(rs),
                                   'n_effective': w, 'predicted': p, 'observed': y,
                                   'ci95': wilson(y * w, w)})
    out['ece'] = ece
    tied = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        tied[r['p']][r['y']] += r['w']
    neg = sum(v[0] for v in tied.values())
    pos = sum(v[1] for v in tied.values())
    if pos and neg:
        below = wins = 0.0
        for _, (no, yes) in sorted(tied.items()):
            wins += yes * (below + no / 2)
            below += no
        out['auc'] = wins / (pos * neg)
    return out


def json_scope(scope):
    return json.loads(json.dumps(scope))


def temporal(report: dict, samples: list[dict], state: dict | None, now: float, band=None) -> tuple[dict, dict]:
    """Score only probes emitted after a frozen grid's computation (never refit).

    Campaign = UTC day. MeshMapper uploads currently establish street posture only;
    window/roof remain unavailable rather than borrowing street measurements.
    """
    state = state or {}
    if state.get('version') not in (2, 3, 4):
        state = {}
    if state.get('version') != 4:
        # Rows scored before success-only uploads were left out (wardrive.success_only): the
        # frozen grids are kept and the probes still in the wardrive window are scored again.
        state = {**state, 'rows': []}
    scope = {'region': {k: report['meta']['region'][k] for k in ('lat', 'lon', 'radius_km')}, 'band': band}
    if state.get('scope') and state['scope'] != json_scope(scope):
        state = {}
    since = now - VALIDATION_DAYS * FORECAST_INTERVAL_S
    rows = [r for r in state.get('rows', []) if since <= r['ts'] <= now]
    seen = {r['id'] for r in rows}
    anchors = state.get('anchors', [])
    if state.get('version') == 2 and state.get('anchor'):
        anchors = [state['anchor']]
    cutoffs = [anchor['computed_at'] for anchor in anchors]
    # Keep one forecast before the window for samples from its first day.
    start = max(bisect_left(cutoffs, since - FORECAST_INTERVAL_S), bisect_left(cutoffs, since) - 1)
    anchors, cutoffs = anchors[start:], cutoffs[start:]
    decoded = {}
    if anchors:
        region = scope['region']
        center = (region['lat'], region['lon'])
        proj = Proj(*center)
        kept, _ = WD.kept_samples(samples, center, region['radius_km'], band, 0)
        probes = [s for s in kept if s['type'] == 'TX' and s['ok'] is not None] + WD.probes(kept)
        for s in probes:
            if not since <= s['ts'] <= now or s.get('external_antenna'):
                continue
            i = bisect_left(cutoffs, s['ts']) - 1
            if i < 0:
                continue
            uid = hashlib.sha256(str((s.get('contact') or s['contributor'], s['ts'], s['lat'], s['lon'])).encode()).hexdigest()
            if uid in seen:
                continue
            anchor = anchors[i]
            grid = anchor['grid']
            if i not in decoded:
                decoded[i] = COV.grid_bytes(grid)
            raw, size = decoded[i], grid['size']
            x, y = proj.xy(s['lat'], s['lon'])
            c = math.floor(x / grid['step_km'] + size / 2)
            r = math.floor(size / 2 - y / grid['step_km'])
            if not (0 <= c < size and 0 <= r < size) or raw[r * size + c] == COV.GRID_NODATA:
                continue
            # Nearest main-mesh repeater in the frozen snapshot, not nearest heard success.
            distance = min((math.hypot(x - nx, y - ny) for nx, ny in anchor['nodes']), default=None)
            group = hashlib.sha256(str((s.get('contact') or s['contributor'], int(s['ts'] // 86400),
                                       round(x / .1), round(y / .1))).encode()).hexdigest()
            rows.append({'id': uid, 'group': group, 'ts': s['ts'], 'p': raw[r * size + c] / 250,
                         'y': int(s['ok']), 'distance': distance, 'device': 'street', 'w': 1.0,
                         'forecast_at': cutoffs[i]})
            seen.add(uid)
    counts = defaultdict(int)
    for r in rows:
        counts[r['group']] += 1
    for r in rows:
        r['w'] = 1 / counts[r['group']]
    campaigns = defaultdict(list)
    for r in rows:
        campaigns[datetime.fromtimestamp(r['ts'], timezone.utc).strftime('%Y-%m-%d')].append(r)
    by_device = {d: metrics([r for r in rows if r['device'] == d]) for d in ('street', 'window', 'roof')}
    distances = []
    for lo, hi in ((0, 1), (1, 3), (3, 10), (10, None)):
        distances.append({'km': [lo, hi], **metrics([r for r in rows if r['distance'] is not None
                                                     and r['distance'] >= lo and (hi is None or r['distance'] < hi)])})
    cov = report.get('coverage') or {}
    forecasts = sorted({r['forecast_at'] for r in rows if 'forecast_at' in r})
    out = {'source': 'measured', 'method': 'prospective-frozen-grid', 'ok': bool(rows),
           'reason': None if rows else ('awaiting-future-probes' if anchors or cov.get('ok') else 'no-frozen-grid'),
           'window_days': VALIDATION_DAYS,
           'forecasts': {'count': len(forecasts), 'first': forecasts[0] if forecasts else None,
                         'last': forecasts[-1] if forecasts else None},
           'overall': metrics(rows), 'by_device': by_device, 'by_distance': distances,
           'campaigns': [{'day': day, **metrics(rs)} for day, rs in sorted(campaigns.items())],
           'limitations': ['Street probes only; window and roof require labelled campaigns.',
                           'Probes require a retained daily forecast preceding their emission.',
                           'Grid probabilities are spatially quantized; intervals are descriptive.',
                           'Distance is to the nearest frozen main-mesh repeater, not the heard repeater.']}
    if cov.get('ok') and (not cutoffs or now >= cutoffs[-1] + FORECAST_INTERVAL_S):
        reg = report['meta']['region']
        proj = Proj(reg['lat'], reg['lon'])
        nodes = report['planner']['nodes']
        # Ingest accepts small clock advances. A probe already present during this
        # fit must never become a future test merely because its timestamp is ahead.
        cutoff = max([now, report['meta'].get('last_reception') or now]
                     + [s['ts'] for s in samples])
        grid = cov['grid']
        anchors.append({'computed_at': cutoff,
                        'grid': {key: grid[key] for key in ('size', 'step_km', 'data', 'encoding') if key in grid},
                        'nodes': [proj.xy(nodes[k][0], nodes[k][1]) for k in cov['main'] if k in nodes]})
    return out, {'version': 4, 'rows': rows, 'anchors': anchors, 'scope': json_scope(scope)}


def delivery(links: list[dict]) -> dict:
    out, emitters = [], defaultdict(list)
    for link in links:
        n, k = link.get('att'), link.get('succ')
        if not n or k is None or not 0 <= k <= n:
            continue
        row = {'source': 'measured', 'tx': link['tx'], 'rx': link['rx'], 'attempts': n,
               'delivered': k, 'pdr': k / n, 'ci95': wilson(k, n)}
        out.append(row)
        emitters[link['tx']].append(row)
    return {'source': 'measured', 'method': 'independently-witnessed-transmissions',
            'conditional': True, 'links': out,
            'emitters': [{'source': 'measured', 'tx': tx, 'receivers': len(ls),
                          'receiver_opportunities': sum(l['attempts'] for l in ls),
                          'pdr': sum(l['delivered'] for l in ls) / sum(l['attempts'] for l in ls),
                          'redundancy_receivers': sum(l['delivered'] > 0 for l in ls)} for tx, ls in sorted(emitters.items())],
            'limitations': ['Conditional on another observer witnessing TX and receiver activity.',
                           'Emitter PDR pools receiver opportunities, not unique packet delivery.',
                           'Receiver count is observed redundancy; correlated losses prevent an independent-path guarantee.']}


def path_reliability(probabilities: list[float | None]) -> float | None:
    """Directed path reliability under independent hops; missing evidence stays unknown."""
    if not probabilities or any(p is None or not 0 <= p <= 1 for p in probabilities):
        return None
    return math.prod(probabilities)


def enrich(analyzer, report: dict) -> None:
    """Add public evidence sections without changing existing scores or report readers."""
    report['delivery'] = delivery(analyzer.radio.get('links', []))
    margin_links = []
    for (tx, rx), samples in analyzer.links.samples.items():
        margins = [s - analyzer.floor for s in samples]
        margin_links.append({'source': 'measured', 'tx': tx, 'rx': rx, 'n': len(margins),
                             'median_db': _q(margins, .5), 'p10_db': _q(margins, .1)})
    report['link_margins'] = {'source': 'measured', 'threshold_db': analyzer.floor,
                              'method': 'received-snr-minus-configured-sf-floor', 'links': margin_links}
    band = analyzer.band
    subband = 'unknown'
    if band:
        freq = band['mhz']
        subband = '869.4-869.65 MHz' if 869.4 <= freq <= 869.65 else f'{freq:g} MHz (sub-band unspecified)'
    costs = [p for p in analyzer.pkt_stats if p['region'] and p['route'] in (0, 1)]
    total = sum(p['airtime_s'] for p in costs)
    overhead = sum(p['relay_airtime_s'] for p in costs)
    user_s = sum(p['airtime_s'] for p in costs if p['type'] in (2, 5, 6))
    report['airtime_accounting'] = {'source': 'measured', 'lower_bound': True, 'subband': subband,
        'floods': len(costs), 'total_s': total, 'relay_s': overhead,
        'relay_share': overhead / total if total else None,
        'application_s': user_s, 'other_s': total - user_s,
        'application_share': user_s / total if total else None,
        'application_types': [2, 5, 6],
        'mean_flood_s': total / len(costs) if costs else None,
        'by_type': [{'type': t, 'airtime_s': sum(p['airtime_s'] for p in costs if p['type'] == t)}
                    for t in sorted({p['type'] for p in costs})],
        'repeaters': [{'source': 'measured', 'pk': n['pk'], 'subband': subband,
                       'duty_1h': n['duty_1h'], 'duty_window': n['duty_24h']} for n in report['nodes']],
        'limitations': ['Observed transmissions only, including inferred relays; unseen transmissions are missing.',
                       'Relay share is flooding overhead; packet types are shown separately from user traffic.',
                       'One configured radio profile; unknown bands are not assigned a regulatory limit.']}
    # Directed path products remain unknown if any hop lacks a measured denominator.
    pdr = {(l['tx'], l['rx']): l['pdr'] for l in report['delivery']['links']}
    paths = {}
    for packet in analyzer.packets.values():
        if len(paths) >= 250:
            break
        if packet['route'] not in (0, 1) or 'res_tree' not in packet:
            continue
        for observer, _, _, _, hops in packet['obs']:
            chain = [analyzer._origin(packet)]
            chain += [packet['res_tree'].get(tuple(hops[:i + 1]), (None, 0, 0))[0]
                      for i in range(len(hops))]
            chain.append(observer)
            if any(k is None for k in chain):
                continue
            key = tuple(chain)
            paths[key] = {'source': 'predicted', 'nodes': chain,
                          'p': path_reliability([pdr.get(pair) for pair in zip(chain, chain[1:])]),
                          'assumption': 'independent directed hops'}
    report['delivery']['paths'] = list(paths.values())[:250]
    report['delivery']['path_limit'] = 250
    samples = analyzer._wardrive_samples() or []
    validation, state = temporal(report, samples, analyzer.store.get_state('coverage_validation'), analyzer.now,
                                  (band['mhz'], band['bw_khz'], band['sf']) if band else None)
    report['validation'] = validation
    analyzer.persist_out['coverage_validation'] = state
    report['meta']['field_sources'] = {
        'nodes': {'source': 'position provenance', 'status': 'predicted',
                  'radio_margin_db': 'predicted', 'duty_1h': 'measured'},
        'edges': {'snr_ab': 'measured', 'snr_ba': 'measured',
                  'pred_ab': 'predicted', 'pred_ba': 'predicted'},
    }
    # Separate feature collections: a declared position is never evidence of coverage.
    cells = (report.get('wardrive') or {}).get('cells') or {}
    measured_cells = {'source': 'measured', 'step_m': cells.get('step_m'),
                      'columns': ['lat', 'lon', 'pings', 'answered'],
                      'rows': [r[:4] for r in cells.get('rows', [])]}
    report['evidence_layers'] = {
        'declared': {'source': 'declared', 'nodes': [{'source': 'declared', 'pk': n['pk'],
            'lat': analyzer.nodes[n['pk']].lat, 'lon': analyzer.nodes[n['pk']].lon}
            for n in report['nodes'] if n['pk'] in analyzer.nodes and analyzer.nodes[n['pk']].loc
            and not analyzer.locations.get(n['pk'], {}).get('applied')]},
        'measured': {'source': 'measured', 'cells': measured_cells},
        'predicted': {'source': 'predicted', 'grid_ref': 'coverage.grid'},
    }
    for n in report['nodes']:
        n['source'] = 'predicted' if n.get('location_estimate', {}).get('applied') else 'declared'

    for e in report['edges']:
        e['source'] = 'measured'
        e['prediction_source'] = 'predicted'

    if report.get('coverage'):
        report['coverage']['source'] = 'predicted'
