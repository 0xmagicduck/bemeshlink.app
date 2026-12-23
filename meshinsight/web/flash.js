// T-Deck web flasher: reads the stable release manifest (/firmware/, published by bemeshlink-tdeck's release.py),
// downloads its factory image (bootloader, partition table and app merged at 0x0), checks its size and SHA-256,
// then writes it over Web Serial with esptool-js (vendor/, loaded on the first install only).

// MD5 (RFC 1321) of a Uint8Array, as lower-case hex: esptool-js compares it with the flash's own MD5 after
// each write, and Web Crypto has no MD5. Global so tests/js/flash_md5.mjs can check it against Node's.
function flashMd5(bytes) {
  const K = Array.from({ length: 64 }, (_, i) => Math.floor(Math.abs(Math.sin(i + 1)) * 2 ** 32) | 0);
  const S = [7, 12, 17, 22, 5, 9, 14, 20, 4, 11, 16, 23, 6, 10, 15, 21];
  const n = bytes.length, size = Math.ceil((n + 9) / 64) * 64;
  const padded = new Uint8Array(size);
  padded.set(bytes);
  padded[n] = 0x80;
  const view = new DataView(padded.buffer);
  view.setUint32(size - 8, (n * 8) >>> 0, true);
  view.setUint32(size - 4, Math.floor(n / 2 ** 29), true);
  const h = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476];
  const M = new Int32Array(16);
  for (let off = 0; off < size; off += 64) {
    for (let j = 0; j < 16; j++) M[j] = view.getInt32(off + 4 * j, true);
    let [a, b, c, d] = h;
    for (let i = 0; i < 64; i++) {
      let f, g;
      if (i < 16) { f = (b & c) | (~b & d); g = i; }
      else if (i < 32) { f = (d & b) | (~d & c); g = (5 * i + 1) % 16; }
      else if (i < 48) { f = b ^ c ^ d; g = (3 * i + 5) % 16; }
      else { f = c ^ (b | ~d); g = (7 * i) % 16; }
      const x = (a + f + K[i] + M[g]) | 0, r = S[(i >> 4) * 4 + (i % 4)];
      [a, d, c] = [d, c, b];
      b = (b + ((x << r) | (x >>> (32 - r)))) | 0;
    }
    h[0] = (h[0] + a) | 0; h[1] = (h[1] + b) | 0; h[2] = (h[2] + c) | 0; h[3] = (h[3] + d) | 0;
  }
  return h.map((w) => Array.from({ length: 4 }, (_, k) => ((w >>> (8 * k)) & 255).toString(16).padStart(2, "0")).join("")).join("");
}

(() => {
  const T = (s) => FLASH_MESSAGES[s] || s;
  const MANIFEST = new URL("firmware/tdeck-plus/stable/manifest.json", location.href);
  const ESPTOOL = "./vendor/esptool-js-0.7.1.js";
  const ESPRESSIF_USB = 0x303a;   // the ESP32-S3's own USB (JTAG/serial), which the T-Deck exposes
  // nvs (0x9000-0xE000, partitions.csv) holds the device's settings: left alone unless the user asks to erase
  const NVS = [0x9000, 0xe000];
  const $ = (id) => document.getElementById(id);
  const go = $("fl-go");
  let release = null;

  function state(text, kind = "") {
    $("fl-state").textContent = text;
    $("fl-state").dataset.kind = kind;
  }

  function log(line) {
    $("fl-log").textContent += line + "\n";
  }

  function progress(fraction) {
    $("fl-progress").hidden = fraction === null;
    $("fl-bar").style.width = `${Math.round((fraction || 0) * 100)}%`;
  }

  async function loadRelease() {
    let m;
    try {
      const response = await fetch(MANIFEST, { cache: "no-cache" });
      if (!response.ok) throw response.status;
      m = await response.json();
    } catch (error) {
      $("fl-release").textContent = error === 404 ? T("No firmware is published yet.")
        : T("The version could not be read. Check your connection, then reload the page.");
      return;
    }
    const date = Date.parse(m.date), lang = document.documentElement.lang;
    $("fl-release").textContent = `BeMeshLink ${m.version}` + (isNaN(date) ? "" :
      ` · ${T("published")} ${new Date(date).toLocaleDateString(lang === "en" ? "en-GB" : lang + "-BE", { dateStyle: "long" })}`);
    const own = m.notes_i18n?.[lang], notes = own || m.notes;     // notes: French, as the release script writes them
    if (notes) {
      $("fl-notes").textContent = notes;
      $("fl-news").hidden = false;
      if (!own && lang !== "fr") {
        $("fl-notes").lang = "fr";
        $("fl-news").open = false;
        $("fl-news").firstElementChild.textContent = T("What is new (in French)");
      }
    }
    if (!m.factory || !m.factory_size || !/^[0-9a-f]{64}$/.test(m.factory_sha256 || "")) {
      state(T("This version has no installation image: install it from a computer with PlatformIO, or wait for the next release."), "error");
      return;
    }
    release = m;
    go.disabled = !("serial" in navigator);
  }

  async function download(m) {
    const response = await fetch(new URL(m.factory, MANIFEST));
    if (!response.ok) throw new Error(`${T("download failed")} (${response.status})`);
    const image = new Uint8Array(await response.arrayBuffer());
    const digest = [...new Uint8Array(await crypto.subtle.digest("SHA-256", image))]
      .map((b) => b.toString(16).padStart(2, "0")).join("");
    if (image.length !== m.factory_size || digest !== m.factory_sha256) throw new Error(T("the downloaded image is damaged"));
    return image;
  }

  // The reset into download mode re-enumerates the S3's USB when the app is running: the chosen port is gone
  // and a new one, already granted, shows up a moment later.
  async function reappeared() {
    for (let i = 0; i < 20; i++) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      const ports = (await navigator.serial.getPorts()).filter((p) => p.getInfo().usbVendorId === ESPRESSIF_USB);
      if (ports.length) return ports[ports.length - 1];
    }
    throw new Error(T("the T-Deck did not come back after its restart"));
  }

  async function install() {
    let port;
    try {
      // first, while the click still counts as a user gesture
      port = await navigator.serial.requestPort({ filters: [{ usbVendorId: ESPRESSIF_USB }] });
    } catch (error) {
      state(T("No T-Deck chosen."));
      return;
    }
    go.disabled = true;
    $("fl-log").textContent = "";
    let transport = null;
    try {
      state(T("Downloading the firmware…"));
      const image = await download(release);
      log(`${release.factory}: ${image.length} bytes, SHA-256 ${release.factory_sha256}`);
      const { ESPLoader, Transport } = await import(ESPTOOL);
      const terminal = { clean() {}, writeLine: log, write: (text) => { $("fl-log").textContent += text; } };
      const connect = async () => {
        transport = new Transport(port);
        // USB-Serial/JTAG ignores the baud rate; one rate for ROM and stub spares a port reopen
        const esp = new ESPLoader({ transport, baudrate: 115200, romBaudrate: 115200, terminal });
        await esp.main();
        return esp;
      };
      state(T("Connecting to the T-Deck…"));
      let loader;
      try {
        loader = await connect();
      } catch (error) {
        log(String(error));
        await transport.disconnect().catch(() => {});
        transport = null;
        state(T("The T-Deck restarted in download mode, connecting again…"));
        port = await reappeared();
        loader = await connect();
      }
      if (loader.chip.CHIP_NAME !== "ESP32-S3") throw new Error(`${T("this device is not a T-Deck")} (${loader.chip.CHIP_NAME})`);
      const erase = $("fl-erase").checked;
      state(erase ? T("Erasing the memory, then writing… Keep the cable plugged in.") : T("Writing… Keep the cable plugged in."));
      progress(0);
      const parts = [{ data: image.subarray(0, NVS[0]), address: 0 }, { data: image.subarray(NVS[1]), address: NVS[1] }];
      const done = (index) => parts.slice(0, index).reduce((sum, part) => sum + part.data.length, 0);
      await loader.writeFlash({
        fileArray: parts,
        flashMode: "keep", flashFreq: "keep", flashSize: "keep",   // the image's own header is already right
        eraseAll: erase, compress: true,
        reportProgress: (index, written, total) => progress((done(index) + parts[index].data.length * written / total) / image.length),
        calculateMD5Hash: flashMd5,   // read back: esptool-js fails the write if the flash differs
      });
      // EN pulse with IO0 high: esptool-js's hard_reset only drops RTS, which the S3's USB-Serial/JTAG ignores
      await loader.after("custom_reset", false, "D0|R1|W100|R0");
      progress(1);
      state(T("Done: the T-Deck restarts on BeMeshLink {version}. You can unplug it.").replace("{version}", release.version), "done");
    } catch (error) {
      log(String(error && error.stack || error));
      progress(null);
      state(`${T("Installation failed:")} ${error && error.message || error}. ${T("See the help below, then try again.")}`, "error");
    } finally {
      if (transport) await transport.disconnect().catch(() => {});
      go.disabled = false;
    }
  }

  if (!("serial" in navigator)) $("fl-unsupported").hidden = false;
  go.addEventListener("click", install);
  loadRelease();
})();
