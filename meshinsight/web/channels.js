(function() {
	// src/lib/logic/wardrive-live.js
	var hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
	var utf8$1 = (s) => new TextEncoder().encode(s);
	async function sha256(bytes) {
		return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
	}
	async function channelSecret(name) {
		return (await sha256(utf8$1(name))).slice(0, 16);
	}
	async function aesEcbDecrypt(key, data) {
		if (!data.length || data.length % 16) return null;
		const k = ArrayBuffer.isView(key) ? await crypto.subtle.importKey("raw", key, "AES-CBC", false, ["encrypt", "decrypt"]) : key;
		const iv = /* @__PURE__ */ new Uint8Array(16), lastC = data.slice(-16), pad = (/* @__PURE__ */ new Uint8Array(16)).fill(16);
		const tail = new Uint8Array(await crypto.subtle.encrypt({
			name: "AES-CBC",
			iv
		}, k, pad.map((b, j) => b ^ lastC[j]))).slice(0, 16);
		const joined = new Uint8Array(data.length + 16);
		joined.set(data);
		joined.set(tail, data.length);
		const p = new Uint8Array(await crypto.subtle.decrypt({
			name: "AES-CBC",
			iv
		}, k, joined));
		for (let j = 16; j < p.length; j++) p[j] ^= data[j - 16];
		return p;
	}
	// src/lib/logic/channels.js
	/** The channel every radio starts with: its key is published (docs/companion_protocol.md, "Channel Types"). */
	var PUBLIC_KEY = "8b3387e9c5cdea6ac9e5edbaa115cd72";
	var NAME_BYTES = 32;
	var PAYLOAD_MAX = 184;
	var UNSAFE = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069]/g;
	var unhex = (text) => Uint8Array.from(text.match(/../g) ?? [], (pair) => parseInt(pair, 16));
	var unbase64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
	/** "#name" as MeshCore derives it, or null: the name as typed, capitals included. */
	function hashtag(text) {
		const name = "#" + text.trim().replace(/^#+/, "");
		return name.length > 1 && !/\s/.test(name) && new TextEncoder().encode(name).length < NAME_BYTES ? name : null;
	}
	/** What somebody pastes as a key: 32 hexadecimal characters, the same 16 bytes in base64, or a "meshcore://channel/add"
	link. Returns { secret, name } or { error: "long" | "zero" | "format" }. */
	function readKey(text) {
		let key = text.trim(), name = "";
		if (/^meshcore:\/\/channel\/add\?/i.test(key)) {
			const link = new URLSearchParams(key.slice(key.indexOf("?") + 1));
			key = (link.get("secret") ?? "").trim();
			name = (link.get("name") ?? "").trim();
		}
		let secret = null;
		if (/^[0-9a-f]{32}$/i.test(key)) secret = unhex(key);
		else if (/^[A-Za-z0-9+/]{22}(==)?$/.test(key)) secret = unbase64(key.replace(/=+$/, ""));
		else return { error: /^([0-9a-f]{64}|[A-Za-z0-9+/]{43}=?)$/i.test(key) ? "long" : "format" };
		return secret.some((b) => b) ? {
			secret,
			name
		} : { error: "zero" };
	}
	/** The keys of a channel in a form no page can read back, and its one-byte hash. */
	async function channelKeys(secret) {
		return {
			hash: (await sha256(secret))[0],
			aes: await crypto.subtle.importKey("raw", secret, "AES-CBC", false, ["encrypt", "decrypt"]),
			mac: await crypto.subtle.importKey("raw", secret, {
				name: "HMAC",
				hash: "SHA-256"
			}, false, ["sign"])
		};
	}
	function utf8(bytes) {
		try {
			return new TextDecoder("utf-8", { fatal: true }).decode(bytes, { stream: true });
		} catch {
			return null;
		}
	}
	var clean = (text) => text.replace(/[\t\n\r]+/g, " ").replace(UNSAFE, "").trim();
	/** The message of ``payload`` if it belongs to the channel of ``keys``, else null.
	* @returns {Promise<{ sender: string, text: string, sent: number } | null>} sender: "" when the message names none */
	async function openMessage(payload, keys) {
		const cipher = payload.slice(3);
		if (payload.length > PAYLOAD_MAX || !cipher.length || cipher.length % 16 || payload[0] !== keys.hash) return null;
		const mac = new Uint8Array(await crypto.subtle.sign("HMAC", keys.mac, cipher));
		if (mac[0] !== payload[1] || mac[1] !== payload[2]) return null;
		const plain = await aesEcbDecrypt(keys.aes, cipher);
		if (plain[4] >> 2) return null;
		const end = plain.indexOf(0, 5), body = plain.subarray(5, end < 0 ? plain.length : end);
		const at = body.findIndex((b, i) => b === 58 && body[i + 1] === 32), named = at > 0 && at <= NAME_BYTES;
		const said = utf8(named ? body.subarray(at + 2) : body);
		if (said === null) return null;
		const sender = named ? clean(new TextDecoder().decode(body.subarray(0, at))) : "", text = clean(said);
		return sender || text ? {
			sender,
			text,
			sent: new DataView(plain.buffer, plain.byteOffset).getUint32(0, true)
		} : null;
	}
	/** What names a message to the publisher: its packet hash (decoder.py: packet_hash). */
	async function reference(payload) {
		return hex((await sha256(Uint8Array.of(5, ...payload))).slice(0, 8));
	}
	/** The digest of a name the publisher keeps out of the public channels (channels.py: name_digest). */
	async function nameDigest(name) {
		return hex(await sha256(new TextEncoder().encode(name.normalize("NFKC").trim().toLowerCase())));
	}
	// src/pages/channels.js
	var T = (s) => CHANNEL_MESSAGES[s] || s;
	var fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
	var $ = (id) => document.getElementById(id);
	var LOCALE = PAGE_LANG === "en" ? "en-GB" : PAGE_LANG + "-BE";
	var API = "/api/v1/channels";
	var DAY = 86400;
	var OVERLAP_S = 21600;
	var OPEN_MS = 2e4;
	var HIDDEN_MS = 6e4;
	var FRESH_S = 3600;
	var STEP = 100;
	var KEEP = 1e3;
	/** @typedef {{ id: string, kind: "public" | "hashtag" | "private", name: string, hash: number, aes: CryptoKey, mac: CryptoKey, added: number, read: number, synced: number }} Channel */
	/** @type {Channel[]} */
	var channels = [];
	var messages = /* @__PURE__ */ new Map();
	var batch = [];
	var from = 1e400;
	var cursor = "";
	var hidden = /* @__PURE__ */ new Set();
	var current = "";
	var shown = STEP;
	var since = 0;
	var timer = 0;
	var loading = null;
	var wholeAt = 0;
	var wanted = 1e400;
	var days = 7;
	var asked = (request) => new Promise((resolve, reject) => {
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});
	var opened = null;
	var database = () => opened ??= (() => {
		const request = indexedDB.open("bemeshlink-channels", 1);
		request.onupgradeneeded = () => {
			request.result.createObjectStore("channels", { keyPath: "id" });
			request.result.createObjectStore("kept", { keyPath: ["channel", "ref"] });
		};
		return asked(request);
	})();
	async function store(work) {
		const tx = (await database()).transaction(["channels", "kept"], "readwrite");
		const done = new Promise((resolve, reject) => {
			tx.oncomplete = resolve;
			tx.onabort = tx.onerror = () => reject(tx.error);
		});
		const result = work(tx.objectStore("channels"), tx.objectStore("kept"));
		await done;
		return result?.result;
	}
	var ofChannel = (id) => IDBKeyRange.bound([id], [id, []]);
	var unsaved = /* @__PURE__ */ new Set();
	/** Writes a channel, and messages of it, only while the device still holds it: one forgotten in another window, or
	during a reading, never comes back. */
	async function save(channel, rows = []) {
		if (unsaved.has(channel.id)) return;
		if (!await store((all, kept) => {
			const request = all.get(channel.id);
			request.onsuccess = () => {
				if (!request.result) return;
				channel.read = Math.max(channel.read, request.result.read);
				all.put(channel);
				for (const row of rows) kept.put(row);
			};
			return request;
		}).catch(() => {
			noStorage();
			return true;
		})) drop(channel);
	}
	function drop(channel) {
		channels = channels.filter((c) => c !== channel);
		messages.delete(channel.id);
		if (current === channel.id) choose(channels[0]?.id ?? "");
	}
	async function read(channel, items, { keep = channel.kind === "private", found = messages.get(channel.id) } = {}) {
		const fresh = [];
		for (const item of items) {
			if (item.payload[0] !== channel.hash) continue;
			const said = await openMessage(item.payload, channel);
			if (!said) continue;
			if (channel.kind !== "private" && said.sender && hidden.has(await nameDigest(said.sender))) continue;
			const ref = await reference(item.payload);
			if (found.has(ref)) continue;
			found.set(ref, {
				ts: item.ts,
				sender: said.sender,
				text: said.text
			});
			fresh.push({
				channel: channel.id,
				ref,
				ts: item.ts,
				payload: item.payload
			});
		}
		if (keep && fresh.length) await save(channel, fresh);
	}
	function need() {
		const day = Date.now() / 1e3 - DAY;
		return Math.floor(Math.max(0, Math.min(wanted, ...channels.map((c) => c.kind === "private" ? Math.min(day, c.synced - OVERLAP_S) : day))) / 3600) * 3600;
	}
	/** One reading of the site at a time; a second call waits for the first, then looks again. */
	async function load() {
		clearTimeout(timer);
		while (loading) await loading;
		if (!channels.length) return;
		loading = (async () => {
			const older = need() < from, start = Math.min(need(), from);
			const whole = older || !cursor || !document.hidden && Date.now() / 1e3 - wholeAt > FRESH_S;
			if (older) say("wait", T("Loading the messages…"));
			try {
				const answer = await fetch(API + (whole ? `?since=${start}` : `?after=${cursor}&since=${from}`), { cache: "no-store" });
				if (!answer.ok) throw Object.assign(/* @__PURE__ */ new Error(), { status: answer.status });
				const doc = await answer.json(), came = Date.now() / 1e3;
				const items = doc.items.map(([ts, payload]) => ({
					ts,
					payload: unbase64(payload)
				}));
				({cursor, days} = doc);
				hidden = new Set(doc.hidden_names);
				const oldest = came - days * DAY;
				if (doc.whole) {
					batch = items;
					wholeAt = came;
					if (whole) from = start;
				} else batch = [...batch.filter((item) => item.ts >= oldest), ...items];
				for (const channel of [...channels]) {
					if (!channels.includes(channel)) continue;
					if (channel.kind === "private") {
						await read(channel, items);
						if (from <= Math.max(0, channel.synced - OVERLAP_S)) channel.synced = came;
					} else if (doc.whole) {
						const found = /* @__PURE__ */ new Map();
						await read(channel, items, { found });
						if (channels.includes(channel)) messages.set(channel.id, found);
					} else {
						const found = messages.get(channel.id);
						for (const [ref, { ts }] of found) if (ts < oldest) found.delete(ref);
						await read(channel, items);
					}
					await save(channel);
				}
				say("done", fill(T("Up to date at {time}. New messages appear by themselves."), { time: (/* @__PURE__ */ new Date()).toLocaleTimeString(LOCALE, {
					hour: "2-digit",
					minute: "2-digit"
				}) }));
			} catch (error) {
				say("error", T(error.status === 404 ? "The channels are not available on this site." : error.status ? "The site does not answer right now. This page tries again by itself." : "No connection. This page tries again by itself."));
			}
		})();
		await loading;
		loading = null;
		draw();
		clearTimeout(timer);
		timer = setTimeout(load, document.hidden ? HIDDEN_MS : OPEN_MS);
	}
	async function follow(kind, name, secret) {
		const keys = await channelKeys(secret);
		const same = channels.find((c) => c.kind === kind && c.name === name);
		if (same && kind !== "private") {
			choose(same.id);
			$("ch-title").focus();
			return;
		}
		/** @type {Channel} */
		const channel = {
			id: crypto.randomUUID(),
			kind,
			name,
			...keys,
			added: Date.now(),
			read: 0,
			synced: 0
		};
		channels.push(channel);
		messages.set(channel.id, /* @__PURE__ */ new Map());
		await store((all) => all.put(channel)).catch(() => {
			unsaved.add(channel.id);
			noStorage();
		});
		if (kind === "private") navigator.storage?.persist?.().catch(() => {});
		await read(channel, batch);
		choose(channel.id);
		$("ch-title").focus();
		await load();
	}
	async function forget(channel) {
		if (!confirm(fill(T(channel.kind === "private" ? "Forget {name}? Its key and the messages kept on this device are erased. You will need the key to follow it again." : "Stop following {name}?"), { name: channel.name }))) return;
		try {
			if (!unsaved.has(channel.id)) await store((all, kept) => {
				all.delete(channel.id);
				kept.delete(ofChannel(channel.id));
			});
		} catch {
			say("error", T("This browser refused to erase the channel. Delete the data of this site in its settings."));
			return;
		}
		drop(channel);
		$(channels.length ? "ch-title" : "ch-public").focus();
	}
	function choose(id) {
		current = id;
		shown = STEP;
		since = channels.find((c) => c.id === id)?.read ?? 0;
		draw();
	}
	function say(kind, text) {
		$("ch-state").setAttribute("aria-live", kind === "done" && $("ch-state").dataset.kind === "done" ? "off" : "polite");
		$("ch-state").dataset.kind = kind;
		if ($("ch-state").textContent !== text) $("ch-state").textContent = text;
	}
	function noStorage() {
		$("ch-storage").hidden = false;
	}
	var el = (tag, className, ...children) => {
		const node = document.createElement(tag);
		if (className) node.className = className;
		node.append(...children);
		return node;
	};
	/** Puts the nodes in the list, keeping those that did not change: a new node loses the focus and the selection. */
	function put(list, nodes) {
		const there = new Map([...list.children].map((node) => [node.dataset.key, node]));
		const wanted = nodes.map((node) => there.get(node.dataset.key)?.isEqualNode(node) ? there.get(node.dataset.key) : node), keep = new Set(wanted);
		for (const node of [...list.children]) if (!keep.has(node)) node.remove();
		wanted.forEach((node, i) => {
			if (list.children[i] !== node) list.insertBefore(node, list.children[i] ?? null);
		});
	}
	var unread = (channel) => {
		let n = 0;
		for (const { ts } of messages.get(channel.id).values()) if (ts > channel.read) n++;
		return n;
	};
	function row([ref, { ts, sender, text }], isNew) {
		const time = el("time", "", (/* @__PURE__ */ new Date(ts * 1e3)).toLocaleTimeString(LOCALE, {
			hour: "2-digit",
			minute: "2-digit"
		}));
		time.dateTime = (/* @__PURE__ */ new Date(ts * 1e3)).toISOString();
		const about = el("details", "ch-about", el("summary", "", T("Reference")), el("code", "", ref));
		const item = el("li", "ch-row", el("p", "ch-by", el("b", "", sender || T("No name")), " ", time, ...isNew ? [" ", el("span", "ch-new", T("New"))] : []), el("p", "ch-text", text), about);
		item.dataset.key = ref;
		return item;
	}
	function draw() {
		const channel = channels.find((c) => c.id === current);
		$("ch-view").hidden = !channels.length;
		$("ch-public").hidden = channels.some((c) => c.kind === "public");
		if (channel && !document.hidden) {
			const last = Math.max(0, ...[...messages.get(channel.id).values()].map((m) => m.ts));
			if (last > channel.read) {
				channel.read = last;
				save(channel);
			}
		}
		const focused = document.activeElement?.closest("#ch-list li")?.dataset.key;
		put($("ch-list"), channels.map((c) => {
			const n = unread(c), kind = T({
				public: "public",
				hashtag: "public, by name",
				private: "private"
			}[c.kind]);
			const button = el("button", "ch-channel", el("b", "", c.name), el("small", "", kind), ...n ? [el("span", "ch-count", fill(T("New: {n}"), { n }))] : []);
			button.type = "button";
			if (c.id === current) button.setAttribute("aria-current", "true");
			button.addEventListener("click", () => choose(c.id));
			const item = el("li", "", button);
			item.dataset.key = c.id;
			return item;
		}));
		if (focused) [...$("ch-list").children].find((item) => item.dataset.key === focused)?.firstChild.focus();
		const waiting = channels.reduce((n, c) => n + unread(c), 0);
		document.title = (waiting ? `(${waiting}) ` : "") + title;
		if (!channel) {
			$("ch-title").textContent = "";
			$("ch-messages").replaceChildren();
			return;
		}
		$("ch-title").textContent = channel.name;
		$("ch-forget").textContent = T(channel.kind === "private" ? "Forget this channel" : "Stop following");
		const all = [...messages.get(channel.id)].sort((a, b) => b[1].ts - a[1].ts), open = new Set([...document.querySelectorAll(".ch-row:has([open])")].map((r) => r.dataset.key));
		const rows = [];
		let day = "";
		for (const entry of all.slice(0, shown)) {
			const date = (/* @__PURE__ */ new Date(entry[1].ts * 1e3)).toLocaleDateString(LOCALE, {
				weekday: "long",
				day: "numeric",
				month: "long"
			});
			if (date !== day) {
				rows.push(el("li", "ch-day", day = date));
				rows.at(-1).dataset.key = date;
			}
			const item = row(entry, since > 0 && entry[1].ts > since);
			if (open.has(entry[0])) item.querySelector("details").open = true;
			rows.push(item);
		}
		put($("ch-messages"), rows);
		const whole = from <= Date.now() / 1e3 - days * DAY + 3600;
		$("ch-none").hidden = all.length > 0 || from === 1e400 || channel.kind === "private" && !channel.synced;
		$("ch-none").textContent = channel.kind === "private" ? fill(T("No message of this channel in the last {days} days. If there should be some, check the key: a wrong key gives no error, only silence."), { days }) : whole ? fill(T("No message of this channel in the last {days} days. Check the spelling: capitals count."), { days }) : T("No message of this channel in the last 24 hours.");
		$("ch-older").hidden = all.length <= shown && whole;
	}
	$("ch-public").addEventListener("click", () => follow("public", "Public", unhex(PUBLIC_KEY)));
	$("ch-hashtag").addEventListener("submit", async (event) => {
		event.preventDefault();
		const name = hashtag($("ch-hashtag-name").value);
		$("ch-hashtag-error").textContent = name ? "" : T("Type the name of the channel, without spaces, 30 letters at most (an accented letter counts as two).");
		if (!name) return;
		$("ch-hashtag-name").value = "";
		await follow("hashtag", name, await channelSecret(name));
	});
	$("ch-private").addEventListener("submit", async (event) => {
		event.preventDefault();
		const given = readKey($("ch-key").value), name = ($("ch-name").value.trim() || given.name || "").slice(0, 32);
		$("ch-private-error").textContent = T(given.error ? {
			long: "This key is twice as long as a channel key: MeshCore channels use 16 bytes.",
			zero: "This key is made of zeros: it protects nothing.",
			format: "This is not a channel key: 32 characters from 0 to 9 and a to f, or 24 in base64."
		}[given.error] : name ? "" : "Give this channel a name.");
		if (given.error || !name) {
			$(given.error ? "ch-key" : "ch-name").focus();
			return;
		}
		$("ch-key").value = $("ch-name").value = "";
		$("ch-private-box").open = false;
		const is = (other) => String(other) === String(given.secret), tag = hashtag(given.name || name);
		if (is(unhex("8b3387e9c5cdea6ac9e5edbaa115cd72"))) await follow("public", "Public", given.secret);
		else if (tag && is(await channelSecret(tag))) await follow("hashtag", tag, given.secret);
		else await follow("private", name, given.secret);
		given.secret.fill(0);
	});
	$("ch-forget").addEventListener("click", () => forget(channels.find((c) => c.id === current)));
	$("ch-older").addEventListener("click", async () => {
		shown += STEP;
		wanted = 0;
		if (need() < from) await load();
		else draw();
	});
	var title = document.title;
	(async () => {
		try {
			channels = (await store((all) => all.getAll())).sort((a, b) => a.added - b.added);
			const kept = await store((_, all) => all.getAll());
			for (const channel of channels) {
				messages.set(channel.id, /* @__PURE__ */ new Map());
				const mine = kept.filter((k) => k.channel === channel.id).sort((a, b) => b.ts - a.ts);
				await read(channel, mine.slice(0, KEEP), { keep: false });
				if (mine.length > KEEP) await store((_, all) => {
					for (const old of mine.slice(KEEP)) all.delete([old.channel, old.ref]);
				});
			}
		} catch {
			noStorage();
		}
		$("ch-add").hidden = false;
		choose(channels[0]?.id ?? "");
		document.addEventListener("visibilitychange", () => {
			if (!document.hidden) load();
		});
		load();
	})();
})();
