# OVH gateway Implementation Plan

> Executed natively in one session (the owner asked on 2026-12-31 to go up to the pull request), then one review of the whole branch.

**Goal:** the OVH number answers with the team's line, through a gateway of ours instead of Telnyx.
**Architecture:** Asterisk registers at OVH; an AGI script asks the site what to do and does it; ElevenLabs is reached over TLS and SRTP.
**Tech stack:** Asterisk (chan_pjsip, res_agi), Python standard library, a local text-to-speech; no new dependency in the core.
**Spec:** `docs/superpowers/specs/2026-12-31-ovh-gateway-design.md`

## Global constraints

`AGENTS.md`. No network in tests. No number, word or secret in a log. Container: host network, own user, read-only, no capability. Version 2.104.0.

## Contract

`POST /api/v1/support/phone/call`, form fields: `CallSid`, `Caller` (64 hex, HMAC of the number in E.164; empty when hidden), `At` (`""`, `menu`, `notice`, `erase`, `sure`, `end`), `Digits`, `DialCallStatus` (`completed` or `failed`), `CallStatus=completed` once hung up. Headers `X-Line-Time` and `X-Line-Signature` = hex HMAC-SHA256(`derive(phone.key, "sign")`, time + `|` + body).
Answer: `<Response>` of `<Play>phone-menu-all-2</Play>`, `<Say language="fr">`, `<Gather action="notice" timeout="6" validDigits="10" numDigits="1">`, `<Dial action="end" timeLimit="360" timeout="20">+32…</Dial>`, `<Reject/>`, `<Hangup/>`.
SIP leg: user `gate`, password `derive(phone.key, "sip")`.

## Tasks

1. **Site** (`meshinsight/team/phone.py`, `team/__init__.py`, `support.py`, `render.py`; `tests/test_team_phone.py`, `tests/test_support_whole.py`): the contract above; `telnyx_key`, the unsigned first request and the per-minute price go; recordings move to `deploy/phone/sounds/`.
2. **Gateway** (`deploy/phone/gateway.py`, `tests/test_phone_gateway.py`): the AGI script against a scripted Asterisk: every element, hang-up at each point, site away, recording missing, early key, hidden and national numbers.
3. **Image** (`deploy/phone/Dockerfile`, `start.py`, configuration, `line.sh`): registers, dials ElevenLabs, logs nothing of a caller; tried with a SIP caller of ours.
4. **Suppliers** (`deploy/phone/setup.py`, `tests/test_phone_setup.py`): ElevenLabs only, `--gateway` address allowed.
5. **Texts**: `messages.json` version 2 and its recordings, `privacy-phone.json`, `SECURITY.md`, `docs/support.md`, `docs/architecture.md`, `deploy/{phone,home,vps}/README.md`, `CHANGELOG.md`.
6. **Proof**: a real call through OVH to the menu, the whole suite, the review.

## Review focus

- A key typed before the notice begins: not a consent.
- The site restarts in the middle of the menu: "closed", then hung up, never silence.
- Two people call at once: the second hears "busy" and nobody is cut.
- The caller hangs up during a request to the site: the end is still told, once.
- A password with `;` or `#`: Asterisk's files take `;` as a comment.
