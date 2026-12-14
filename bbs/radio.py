"""Radio adapters: a MeshCore companion on USB serial (meshcore_py) and a simulated radio for tests.

Both send direct messages only: no method here can write to a channel.
"""
import asyncio
import logging
import threading
import time

log = logging.getLogger("bbs")
logging.getLogger("meshcore").setLevel(logging.WARNING)  # its debug lines carry message text and keys

# Belgian network as measured by BeMeshLink (report.json meta.radio.preset): 97.5 % of receptions use CR 4/8.
PRESET = {"freq": 869.618, "bw": 62.5, "sf": 8, "cr": 8}
PROBE_S = 30
RETRY_S = 2


class SimulatedRadio:
    kind = "simulated"

    def __init__(self, bbs):
        self.bbs = bbs
        self.sent = []

    def status(self):
        return {"mode": "simulated", "state": "simulated", "validated": False}

    def start(self):
        pass

    def deliver(self, sender, text, sender_ts=None):
        replies = self.bbs.handle(sender, int(sender_ts or time.time()), text)
        self.sent += [(sender, r) for r in replies]
        return replies

    def advert(self, flood=True):
        return "simulated"


class MeshCoreRadio:
    kind = "meshcore"

    def __init__(self, bbs, port):
        self.bbs = bbs
        self.port = port
        self.state = "starting"
        self.since = time.time()
        self.last_ok = None
        self._mc = None
        self._loop = None

    def status(self):
        return {"mode": "meshcore", "state": self.state, "since": int(self.since),
                "last_ok": int(self.last_ok) if self.last_ok else None}

    def _set(self, state):
        if state != self.state:
            log.info("radio: %s", state)
            self.state, self.since = state, time.time()

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._run()), name="radio", daemon=True).start()

    def advert(self, flood=True):
        mc, loop = self._mc, self._loop
        if mc is None:
            raise RuntimeError("radio not connected")
        result = asyncio.run_coroutine_threadsafe(mc.commands.send_advert(flood=flood), loop).result(15)
        return result.type.value

    async def _run(self):
        from meshcore import EventType, MeshCore
        delay = RETRY_S
        while True:
            mc = None
            try:
                mc = await MeshCore.create_serial(self.port, 115200)
                if mc is None:
                    raise ConnectionError("no companion answer")
                await mc.commands.set_time(int(time.time()))  # the Heltec has no RTC
                lost = asyncio.Event()
                mc.subscribe(EventType.DISCONNECTED, lambda _e: lost.set())
                mc.subscribe(EventType.CONTACT_MSG_RECV, lambda e: asyncio.create_task(self._on_dm(mc, e.payload)))
                self._mc, self._loop = mc, asyncio.get_running_loop()
                self._set("connected")
                self.last_ok, delay = time.time(), RETRY_S
                await mc.start_auto_message_fetching()
                while not lost.is_set():
                    try:
                        await asyncio.wait_for(lost.wait(), PROBE_S)
                    except asyncio.TimeoutError:
                        probe = await mc.commands.get_time()
                        if probe is None or probe.type == EventType.ERROR:
                            break
                        self.last_ok = time.time()
                        await self._drain(mc, EventType)
            except Exception as exc:  # serial unplugged, device busy, timeouts
                log.warning("radio: connection failed (%s)", type(exc).__name__)
            self._mc = None
            self._set("disconnected")
            if mc is not None:
                try:
                    await mc.disconnect()
                except Exception:
                    pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def _drain(self, mc, EventType):
        # A missed MESSAGES_WAITING push must not strand messages on the device.
        for _ in range(20):
            event = await mc.commands.get_msg(timeout=5)
            if event is None or event.type in (EventType.NO_MORE_MSGS, EventType.ERROR):
                return

    async def _on_dm(self, mc, msg):
        if msg.get("txt_type") != 0:  # plain text only: ignore CLI data and signed messages
            return
        sender = msg.get("pubkey_prefix", "")
        try:
            replies = self.bbs.handle(sender, int(msg.get("sender_timestamp", 0)), msg.get("text", ""))
        except Exception:
            log.exception("radio: handler failed")
            return
        for reply in replies:
            # Sent now or never: nothing is queued, so a reconnect cannot replay old answers.
            try:
                result = await mc.commands.send_msg_with_retry(sender, reply, max_attempts=3, max_flood_attempts=1)
                log.info("radio: reply %s", "acknowledged" if result else "not acknowledged")
            except Exception as exc:
                log.warning("radio: reply failed (%s)", type(exc).__name__)
                return


async def setup_radio(port, name):
    """One-shot configuration of the BBS companion (the service must be stopped: the port is exclusive)."""
    from meshcore import EventType, MeshCore
    mc = await MeshCore.create_serial(port, 115200)
    if mc is None:
        raise SystemExit("no companion answer on " + port)
    try:
        steps = [
            ("name", lambda: mc.commands.set_name(name)),
            ("radio", lambda: mc.commands.set_radio(PRESET["freq"], PRESET["bw"], PRESET["sf"], PRESET["cr"], repeat=0)),
            ("no location", lambda: mc.commands.set_coords(0, 0)),
            ("location policy", lambda: mc.commands.set_advert_loc_policy(0)),
            # Auto-add contacts: a direct message can only be decrypted from a known contact.
            ("auto-add contacts", lambda: mc.commands.set_manual_add_contacts(False)),
            ("time", lambda: mc.commands.set_time(int(time.time()))),
        ]
        failed = []
        for label, step in steps:
            result = await step()
            print(f"{label}: {result.type.value if result else 'timeout'}")
            if result is None or result.type == EventType.ERROR:
                failed.append(label)
        await mc.commands.send_appstart()
        info = mc.self_info
        print("name:", info.get("name"), "| key:", info.get("public_key"))
        print("radio:", info.get("radio_freq"), info.get("radio_bw"), info.get("radio_sf"), info.get("radio_cr"),
              "| tx:", info.get("tx_power"), "| lat/lon:", info.get("adv_lat"), info.get("adv_lon"),
              "| manual add:", info.get("manual_add_contacts"), "| location policy:", info.get("adv_loc_policy"))
        if failed:
            raise SystemExit("refused: " + ", ".join(failed))
    finally:
        await mc.disconnect()
