"""MeshCore wire-format decoder (no third-party dependency).

Mirrors upstream MeshCore ``src/Packet.{h,cpp}`` / ``Mesh.cpp``:

    header      1 byte  route(2) | payload type(4) | payload version(2)
    transport   4 bytes only for TRANSPORT_FLOOD / TRANSPORT_DIRECT
    path_len    1 byte  hash size-1 (bits 6-7) | hop count (bits 0-5)
    path        hop_count * hash_size bytes   (TRACE: one SNR byte per hop)
    payload     rest

The packet hash is ``sha256(type [+ path_len as uint16 LE for TRACE] + payload)[:8]``,
identical to the firmware and to CoreScope, so a packet coming from different
collectors (CoreScope, MQTT, a local radio) is one packet. Its receptions are
matched across sources by ``Store.ingest`` (packet, observer, path, direction).
"""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field

ROUTE_NAMES = {0: "TRANSPORT_FLOOD", 1: "FLOOD", 2: "DIRECT", 3: "TRANSPORT_DIRECT"}
PAYLOAD_NAMES = {
    0: "REQ", 1: "RESPONSE", 2: "TXT_MSG", 3: "ACK", 4: "ADVERT", 5: "GRP_TXT",
    6: "GRP_DATA", 7: "ANON_REQ", 8: "PATH", 9: "TRACE", 10: "MULTIPART",
    11: "CONTROL", 15: "RAW_CUSTOM",
}
ADV_TYPES = {0: "none", 1: "chat", 2: "repeater", 3: "room", 4: "sensor"}
RELAY_CAPABLE_ADV_TYPES = {2, 3}  # repeaters and room servers forward floods

PT_ADVERT, PT_ANON_REQ, PT_TRACE, PT_CONTROL = 4, 7, 9, 11


class DecodeError(ValueError):
    pass


@dataclass
class Packet:
    raw: bytes
    header: int
    route_type: int
    payload_type: int
    payload_ver: int
    transport_codes: tuple[int, int] | None
    path_len_byte: int
    hash_size: int
    hop_count: int
    path: list[str]               # hop hashes as lower-case hex (empty for TRACE)
    payload: bytes
    hash: str
    fields: dict = field(default_factory=dict)

    @property
    def route_name(self) -> str:
        return ROUTE_NAMES.get(self.route_type, str(self.route_type))

    @property
    def type_name(self) -> str:
        return PAYLOAD_NAMES.get(self.payload_type, f"TYPE_{self.payload_type}")

    @property
    def is_flood(self) -> bool:
        return self.route_type in (0, 1)

    @property
    def origin_pubkey(self) -> str | None:
        return self.fields.get("pubkey") if self.payload_type == PT_ADVERT else None

    def wire_length(self, hops: int | None = None) -> int:
        """On-air length in bytes when the path holds ``hops`` entries."""
        hops = self.hop_count if hops is None else hops
        per_hop = 1 if self.payload_type == PT_TRACE else self.hash_size
        return 2 + (4 if self.transport_codes is not None else 0) + hops * per_hop + len(self.payload)


def packet_hash(payload_type: int, payload: bytes, path_len_byte: int = 0) -> str:
    h = hashlib.sha256()
    h.update(bytes([payload_type]))
    if payload_type == PT_TRACE:
        h.update(struct.pack("<H", path_len_byte))
    h.update(payload)
    return h.hexdigest()[:16]


def decode(raw: bytes | str) -> Packet:
    if isinstance(raw, str):
        try:
            raw = bytes.fromhex(raw.strip())
        except ValueError as exc:
            raise DecodeError(f"bad hex: {exc}") from exc
    if len(raw) < 2:
        raise DecodeError("packet too short")
    header = raw[0]
    route_type = header & 0x03
    payload_type = (header >> 2) & 0x0F
    payload_ver = (header >> 6) & 0x03
    i = 1
    transport = None
    if route_type in (0, 3):
        if len(raw) < 6:
            raise DecodeError("truncated transport codes")
        transport = struct.unpack_from("<HH", raw, 1)
        i = 5
    if i >= len(raw):
        raise DecodeError("missing path_len")
    plb = raw[i]
    i += 1
    hash_size = (plb >> 6) + 1
    hop_count = plb & 63
    if payload_type == PT_TRACE:
        # TRACE: path holds one SNR byte per traversed hop
        path_bytes = raw[i:i + hop_count]
        if len(path_bytes) != hop_count:
            raise DecodeError("truncated trace path")
        i += hop_count
        path: list[str] = []
        trace_snr = [struct.unpack("b", bytes([b]))[0] / 4.0 for b in path_bytes]
    else:
        if hash_size == 4:
            raise DecodeError("reserved hash size")
        nbytes = hop_count * hash_size
        path_bytes = raw[i:i + nbytes]
        if len(path_bytes) != nbytes:
            raise DecodeError("truncated path")
        i += nbytes
        path = [path_bytes[k:k + hash_size].hex() for k in range(0, nbytes, hash_size)]
        trace_snr = []
    payload = raw[i:]
    pkt = Packet(
        raw=raw, header=header, route_type=route_type, payload_type=payload_type,
        payload_ver=payload_ver, transport_codes=transport, path_len_byte=plb,
        hash_size=hash_size if payload_type != PT_TRACE else 1, hop_count=hop_count,
        path=path, payload=payload, hash=packet_hash(payload_type, payload, plb),
    )
    try:
        pkt.fields = _decode_payload(payload_type, payload)
    except (struct.error, IndexError, UnicodeDecodeError) as exc:
        pkt.fields = {"error": f"payload decode: {exc}"}
    if payload_type == PT_TRACE:
        pkt.fields["hop_snr"] = trace_snr
    return pkt


def _decode_payload(pt: int, p: bytes) -> dict:
    if pt == PT_ADVERT:
        return decode_advert(p)
    if pt in (0, 1, 2, 8):  # REQ, RESPONSE, TXT_MSG, PATH
        if len(p) < 4:
            return {"error": "short"}
        return {"dest_hash": p[0:1].hex(), "src_hash": p[1:2].hex(), "mac": p[2:4].hex(), "cipher_len": len(p) - 4}
    if pt == PT_ANON_REQ:  # a login: MeshCore puts the sender's own public key here, not an ephemeral one
        if len(p) < 35:
            return {"error": "short"}
        return {"dest_hash": p[0:1].hex(), "sender_pubkey": p[1:33].hex(), "mac": p[33:35].hex(), "cipher_len": len(p) - 35}
    if pt in (5, 6):  # GRP_TXT / GRP_DATA
        if len(p) < 3:
            return {"error": "short"}
        return {"channel_hash": p[0:1].hex(), "mac": p[1:3].hex(), "cipher_len": len(p) - 3}
    if pt == 3:
        return {"ack_crc": p[:4].hex()}
    if pt == PT_TRACE:
        if len(p) < 9:
            return {"error": "short"}
        tag, auth = struct.unpack_from("<II", p, 0)
        flags = p[8]
        sz = 1 << (flags & 0x03)
        rest = p[9:]
        hops = [rest[k:k + sz].hex() for k in range(0, len(rest) - len(rest) % sz, sz)]
        return {"tag": tag, "auth": auth, "flags": flags, "trace_hash_size": sz, "trace_hops": hops}
    if pt == PT_CONTROL:
        return decode_control(p)
    if pt == 10 and p:
        return {"remaining": p[0] >> 4, "inner_type": p[0] & 0x0F}
    return {}


def decode_advert(p: bytes) -> dict:
    if len(p) < 101:
        return {"error": "short advert"}
    pubkey = p[0:32]
    (ts,) = struct.unpack_from("<I", p, 32)
    sig = p[36:100]
    app = p[100:]
    out = {"pubkey": pubkey.hex(), "timestamp": ts, "signature": sig.hex(), "appdata": app.hex()}
    if not app:
        return out
    flags = app[0]
    out["flags"] = flags
    out["adv_type"] = flags & 0x0F
    i = 1
    if flags & 0x10 and len(app) >= i + 8:
        lat, lon = struct.unpack_from("<ii", app, i)
        i += 8
        out["lat"], out["lon"] = lat / 1e6, lon / 1e6
    if flags & 0x20 and len(app) >= i + 2:
        (out["feat1"],) = struct.unpack_from("<H", app, i)
        i += 2
    if flags & 0x40 and len(app) >= i + 2:
        (out["feat2"],) = struct.unpack_from("<H", app, i)
        i += 2
    if flags & 0x80 and len(app) > i:
        out["name"] = app[i:].split(b"\0", 1)[0].decode("utf-8", errors="replace")
    return out


def decode_control(p: bytes) -> dict:
    if not p:
        return {}
    kind = p[0] & 0xF0
    if kind == 0x80 and len(p) >= 6:
        out = {"ctrl": "DISCOVER_REQ", "prefix_only": bool(p[0] & 1), "filter": p[1], "tag": struct.unpack_from("<I", p, 2)[0]}
        if len(p) >= 10:
            out["since"] = struct.unpack_from("<I", p, 6)[0]
        return out
    if kind == 0x90 and len(p) >= 6:
        return {
            "ctrl": "DISCOVER_RESP",
            "node_type": p[0] & 0x0F,
            "inbound_snr": struct.unpack("b", p[1:2])[0] / 4.0,
            "tag": struct.unpack_from("<I", p, 2)[0],
            "pubkey": p[6:].hex(),   # full key (32 B) or 8-byte prefix
        }
    return {"ctrl": f"0x{kind:02x}"}


def advert_signed_message(fields: dict) -> bytes:
    return bytes.fromhex(fields["pubkey"]) + struct.pack("<I", fields["timestamp"]) + bytes.fromhex(fields.get("appdata", ""))


def parse_radio(radio: str | None) -> tuple[float, float, int, int] | None:
    """CoreScope 'radio' string 'freq,bw,sf,cr' -> (MHz, kHz, sf, cr)."""
    if not radio:
        return None
    try:
        f, bw, sf, cr = [x.strip() for x in str(radio).split(",")[:4]]
        return float(f), float(bw), int(float(sf)), int(float(cr))
    except (ValueError, TypeError):
        return None
