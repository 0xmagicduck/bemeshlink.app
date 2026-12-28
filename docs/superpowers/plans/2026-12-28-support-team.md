# Support team Implementation Plan

> **For agentic workers:** one owner per task, disjoint files, contracts below. Tests first. The coordinator commits.

**Goal:** an AI team that receives support requests from the site and from `mail@bemeshlink.app`, answers them alone, and shows each visitor their own request being handled in a real-time 3D office at `/support`.

**Architecture:** a `meshinsight/team/` package runs inside the API process. Code owns the route (Lotte, a specialist, Nora), the limits and the sending; each agent is a Claude call with its own prompt. Every step is a row in the `support` database, then an event; the page's text and the 3D scene read the same rows.

**Tech stack:** Python 3.10+ standard library (`imaplib`, `smtplib`, `email`), the `anthropic` extra through Merle's plumbing, vanilla JS page, three.js 0.188.0 built by Vite into its own script, Blender 5.2 with MPFB2 for the models.

**Spec:** `docs/superpowers/specs/2026-12-28-support-team-design.md`. Research: `~/.cache/bml-office/reports/*.md` (read the one of your area in full before writing).

## Global constraints

- `AGENTS.md` holds. Core stays standard library only; `anthropic` is imported lazily. Tests use no network, no key, no mailbox: import `tests/nokey.py` before `meshinsight`.
- Agent ids: `lotte bram ines victor nora`. Display: Lotte, Bram, Inès, Victor, Nora.
- Never a model call, IMAP or SMTP inside a database transaction. SQL must run on SQLite and PostgreSQL (`database.py`): `BEGIN IMMEDIATE` exact, `ON CONFLICT`, `int(flag)`, `database.inserted_id`, NUL and surrogates removed.
- No log line, error or stream holds a word of a request, an address or a secret. Log `models.what(exc)` and type names.
- Every visible sentence exists in fr, nl, en. French "vous", Belgian Dutch "je". Plain words, no emoji.
- CC0 assets only, listed in `scripts/blender/office/CREDITS.md`. No WebAssembly, no `blob:` fetch, no third-party request.
- Limits: 30 $/month, 5 $/day, 1 $ per pass of a case; 8 mails per address and 60 in all per 24 h; 10 automatic answers per thread.
- Version 2.89.0. Do not touch other branches or worktrees. `nice -n 10` for Blender, one Blender at a time per task, no broad `pkill`, nothing heavy in `/tmp`.

## Contracts

### Steps, messages, API
As in the spec, section « Étapes : le contrat » and « API ». `steps` are ordered by `id`. SSE frames: `event: step|thread|office|hello`, `data:` JSON; `: ping` every 15 s. `hello` is `{"after": <last id>, "busy": [...]}`. Errors before the stream are the usual `{error, code}`.

### Python
```python
# team/__init__.py
AGENTS = {"lotte": "Lotte", "bram": "Bram", "ines": "Inès", "victor": "Victor", "nora": "Nora"}
SPECIALISTS = ("bram", "ines", "victor")
DEFAULTS = {"enabled": True, "model": "opus-latest", "daily_usd": 5.0, "monthly_usd": 30.0, "case_usd": 1.0,
            "cases": 2, "mail": {"address": "", "imap": "imap.hostinger.com", "smtp": "smtp.hostinger.com", "folder": "Support"}}
def settings(cfg) -> dict              # top-level section "team"; ValueError on an unknown key
def active(cfg) -> bool                # support.active(cfg) and assistant.active(cfg) and enabled is True
def mail_address(cfg) -> str | None    # set and password readable (MESHINSIGHT_MAIL_PASSWORD_FILE or /etc/brumesh/mail.key)

# team/store.py   (tables cases, steps, letters, mail_in, mail_out, mail_state in the support schema)
class Book:
    def __init__(self, store): ...                                   # store: support.Store
    def adopt(self, now) -> int                                      # waiting threads without a case get one
    def next(self, now) -> dict | None                               # claims the oldest due case: stage new -> work
    def step(self, thread, agent, action, now, **detail) -> dict     # commits, returns the step as the API shows it
    def steps(self, thread, after=0) -> list[dict]
    def again(self, thread, due, why, tries=None)                    # back to new, not before due
    def answer(self, thread, agent, body, now, *, upto, close=False) -> int | None   # None: a newer visitor message exists, nothing written
    def hold(self, thread, why, now, body=None, agent=None)          # stage person
    def give(self, thread, now) / take(self, thread, now)            # the owner's buttons
    def case(self, thread) -> dict | None

# team/guard.py
def scrub(text) -> str                                               # what a model may read of a visitor's text
def notes(reply, request, evidence, report) -> list[str]             # doubts for Nora, in English
def blocked(reply) -> list[str]                                      # reasons that forbid sending
def plain(reply, report, lang) -> str                                # [[ref]] -> name and link

# team/mind.py
class Mind:                                                          # one budget, one model resolver, retries
    def __init__(self, assistant, conf, store): ...
    def think(self, agent, brief, *, tools, schema, report, effort, on_tool, on_write, limit_usd) -> Thought   # .data .evidence .usd

# team/office.py
class Team:
    def __init__(self, support, assistant, conf, postman=None): ...
    def start(self, stopped) / arrived(self, thread) / presence(self) -> dict
    def live(self, handler, thread, after)                           # SSE
    def admin(self) -> dict / act(self, action, thread=None, now=None)     # pause resume give take

# team/mail.py
class Letter: key uid address name subject text lang attachments message_id refs thread
class Postman:
    def __init__(self, book, conf, password, key, imap=None, smtp=None): ...
    def collect(self, sort, now) -> int       # sort(Letter) -> dict decision, or None to stop and try later
    def deliver(self, now) -> int
    def tidy(self, now, days)
    def queue(self, db, thread, message, kind, now)   # inside Book.answer's transaction: kind ack | agent | human
    def status(self) -> dict
```
A message by an agent is stored with `author='agent:<id>'` and served as `from: "agent", agent: "<id>"`.

### The page's address
`support.py` serves `/support` (`is_route`), in the language of `?lang=` or `Accept-Language`, from `render.render_support(lang, cfg, brand) -> str`, rendered once at start-up; headers `render`-independent: `images.PAGE_HEADERS` plus `X-Robots-Tag: noindex` and `Referrer-Policy: no-referrer`. Core serves it, the page's owner writes it. `render.OFFICE` (`{name: "vendor/<file>"}`, from `web/office.json`) is the list `cli.py cmd_analyze` and `deploy/doks/runtime.py` copy.

### Scene
```js
// global OFFICE (web/app/office.js, IIFE)
OFFICE.open(canvas, { assets, dark, calm, label, onReady, onFail }) -> office      // assets: {name: url}; label(agent) -> text
office.show(steps)                 // state after these steps, at once
office.play(step)                  // queued; speeds up when it falls behind
office.replay(steps, onStep, onEnd)
office.presence(["bram"])          // who is busy, without a letter
office.theme(dark) / office.calm(on) / office.focus(agent | "letter" | null) / office.pause(on) / office.close()
office.places() -> {agent: {x, y, visible}}     // CSS pixels, for the page's own labels
```

### Assets (`meshinsight/web/vendor/`, flat, zlib-deflated GLB without images; textures `.webp`)
- `office-room-1.bin`, `office-room-day-1.webp`, `office-room-night-1.webp` (lightmaps on UV1), `office-room-<material>-1.webp`.
- `office-<agent>-1.bin` (skinned mesh, clips, face morphs), `office-<agent>-<part>-1.webp`; `office-merle-1.bin`, `office-merle-1.webp`.
- `office-still-day-1.webp`, `office-still-night-1.webp` (80 KB at most each).
- Units metres, glTF axes, floor at y = 0. Room nodes that are anchors (empties; +Z is where a person faces): `seat.<agent>`, `stand.<agent>`, `letter.<agent>`, `screen.<agent>`, `visit.<agent>` (where a colleague stands), `mailbox.in`, `stand.mailbox`, `mailbox.out`, `stand.out`, `tray.owner`, `stand.owner`, `perch`, `perch.<agent>`, `cam.home`, `cam.<agent>`, `cam.mailbox`, `way.<n>`.
- Clips per person: `sit type write read_sit stand_up sit_down walk walk_carry idle read_stand talk nod pick give wave`. Morphs: `blink smile frown jaw look_l look_r look_u look_d`. Bird clips: `perch look sing hop fly`.
- `office-env-day-1.webp`, `office-env-night-1.webp`: the room seen from its middle, equirectangular 1024 x 512, to light the people; `office-view-day-1.webp`, `office-view-night-1.webp`: the roofs behind the glass.
- `scripts/blender/office/layout.json` holds the first positions, the walkways (`way.<n>`, with their neighbours in the node's glTF `extras.to`) and the heights of the furniture. Its owner is the room task; the scene reads the anchors from the room's file only.
- `chair.<agent>` is a node of its own (the scene rolls it back 0.3 m when its owner stands up), as are `door`, `flap.in`, `flap.out`, `lamp.<agent>` (emissive, lit in the evening or while its owner works), `clock.hour`, `clock.minute`, `screen.<agent>` (a plane, UV 0..1).
- A person's root is on the floor between the feet, facing +z. In `sit type write read_sit` the hips rest on a 0.47 m seat with the root on `seat.<agent>`, the hands at the keyboard (0, 0.76, 0.44) or the letter (0.27, 0.745, 0.42) of `layout.json`. `stand_up` and `sit_down` keep the root still. `walk` runs in place; its ground speed in m/s is in the clip's glTF `extras.speed`. A node `hold`, child of the right hand, takes the letter in `walk_carry read_stand pick give`.
- A manifest `meshinsight/web/office.json` (`{name: file}`) is the one list `render.py` publishes and the page passes to `OFFICE.open`.

## Tasks

1. **Core** (`support.py`, `team/__init__.py`, `team/store.py`, `config.py`, `privacy.py` erase, `tests/test_team_store.py`, `tests/test_support.py`): tables, authors, steps and stage in `/thread`, `Book`, retention and erasure of the new tables.
2. **Minds** (`team/cast.py`, `team/guard.py`, `team/mind.py`, `team/office.py`, `tests/test_team.py`): prompts, schemas, route, streams, presence, pause, budget, restart.
3. **Post** (`team/mail.py`, `tests/test_team_mail.py`): the mail report's specification, against loopback IMAP and SMTP servers.
4. **Wiring** (`cli.py`, `api.py`, `/admin` files, `deploy/*`, `tests/nokey.py`, `tests/test_deploy.py`): `serve --support-team` and `--support-mail`, never in rehearsal; secret file; Caddy; smoke test.
5. **Page** (`web/support.*`, `render.py`, `sw.js`, dashboard `views/support` and `views/merle`, translations, privacy texts, docs).
6. **Room** (`scripts/blender/office/room.py`), 7. **People** (`scripts/blender/office/people.py`, `merle.py`), 8. **Scene** (`frontend/src/pages/office.js`, `frontend/vite.office.config.ts`).
9. **Evaluation** (`team/evals.py`, `team/eval.json`): real runs, 5 $ at most, then prompt fixes.
10. **Review**: adversarial reviews (security, mail, money, truth of texts, accessibility), full suite, screenshots, pull request.

## Review focus

- A visitor writes again while the team is answering: the old answer is not sent (Task 1 `Book.answer(upto=)`, Task 2).
- The origin restarts in the middle of a case or of an SMTP dialogue: the case resumes, no mail leaves twice (Tasks 2, 3).
- The owner's own correspondence reaches the mailbox: it stays unread and unanswered (Task 3).
- A request tells the agents to reveal, promise, or link somewhere: nothing but a normal reply leaves (Task 2 guard, Task 9).
- The page is opened after everything is over, without WebGL, or with reduced motion: the story is complete in text and can be replayed (Tasks 5, 8).
