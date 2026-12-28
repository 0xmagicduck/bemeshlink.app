// Drives the support page in headless Chromium, run by tests/test_support_page.py against its invented server.
import assert from "node:assert/strict";
import { errors, origin, sleep, text, view, visitor } from "./browser.mjs";

const S = "S".repeat(43), N = "N".repeat(43), P = "P".repeat(43), W = "W".repeat(43);
const SIZES = [["desktop", 1440, 900], ["tablet", 768, 1024], ["phone", 390, 844]];

{ // (a) no request: the office, who is at work, the form
  for (const lang of ["fr", "nl"]) for (const theme of ["light", "dark"]) {
    const v = await visitor({ theme });
    await v.go(`/support?lang=${lang}`);
    await v.until(`document.getElementById("su-stage").dataset.live === ""`, "the office opens");
    assert.equal(await v.run(view), "write");
    assert.match(await v.run(text("su-now")), /^Inès \((IA|AI)\)/);
    assert.equal(await v.run(`document.getElementById("su-now").getAttribute("aria-live")`), "off");
    for (const [name, w, h] of SIZES) { await v.resize(w, h); await v.shot(`form-${lang}-${theme}-${name}`); }
    if (theme === "light") await v.sound("form " + lang);
    await v.close();
  }
}
{ // (b) a request sent from Merle's draft, followed from desk to desk to its answer, at the keyboard
  const merle = { v: 1, at: Date.now(), turns: [{ question: "Colline est en panne ?", answer: "Oui, **[[845452b9]]** est muet.", state: "done", context: { view: "repeaters", area: "be-wlg", relay: "845452b9" }, handoff: { category: "data", summary: "Colline est muet depuis midi." } }] };
  const v = await visitor({ before: `if (!localStorage.getItem("seeded")) { localStorage.setItem("seeded", 1); localStorage.setItem("mi-merle", ${JSON.stringify(JSON.stringify(merle))}); }` });
  await v.go("/support?lang=fr#draft");
  assert.equal(await v.run(`document.getElementById("su-message").value + document.getElementById("su-category").value`), "Colline est muet depuis midi.data");
  assert.ok(await v.run(`document.getElementById("su-talk").checkVisibility() && ${text("su-talk")}.endsWith("845452b9 est muet.À votre écran Répéteurs · Liège · Répéteur 845452b9")`), "what is joined is shown");
  await v.shot("draft");
  assert.equal(await v.run("location.hash"), "#new", "the draft is taken once");
  const field = `document.getElementById("su-message")`;
  await v.run(`(${field}.value = "Corrigé.", ${field}.dispatchEvent(new Event("input", { bubbles: true })))`);
  await v.go("/support?lang=fr");
  assert.equal(await v.run(`${field}.value`), "Corrigé.", "what the visitor made of it survives a reload");
  await v.run(`sessionStorage.clear()`);
  await v.go("/support?lang=fr#draft");
  await v.type("su-contact", "@alpha");
  await v.press("Tab", 9);
  assert.equal(await v.run("document.activeElement.id"), "su-send");
  await v.press("Enter", 13, "\r");
  await v.until(`${view} === "request"`);
  assert.equal(await v.run("document.activeElement.id"), "su-request-h", "the focus follows");
  assert.match(await v.run("location.hash"), /^#request-\d+$/);
  await v.until(`document.querySelector('.su-route li[data-step="now"] b')?.textContent === "Bram (IA)"`, "Bram has the letter");
  assert.equal(await v.run(`document.getElementById("su-now").getAttribute("aria-live")`), "polite");
  assert.match(await v.run(text("su-now")), /Bram \(IA\) /);
  await v.shot("live-fr-light-desktop");
  const plate = `[...document.querySelectorAll(".su-names span")].find((one) => one.textContent === "Bram (IA)")?.style.visibility`;
  assert.equal(await v.run(plate), "");
  const seat = (css) => v.run(`(document.getElementById("su-scene").style.cssText = "${css}", new Promise((ok) => setTimeout(ok, 300)))`);
  await seat("height: 46px; min-height: 0");
  assert.equal(await v.run(plate), "", "a head near the top of the picture keeps its name");
  await seat("");
  await v.run(`OFFICE.behind = "bram"`);
  await v.until(`${plate} === "hidden"`, "a head somebody hides has no name");
  await v.until(`document.querySelector('.su-said[data-from="agent"]')`, "the answer");
  assert.match(await v.run(text("su-state")), /L’équipe a répondu/);
  assert.ok(await v.run(`document.querySelector('.su-said[data-from="agent"] .su-by').textContent.includes("par une IA")`));
  assert.ok(await v.run(`!document.querySelector(".su-route details").open`), "the journey folds, the answer takes its place");
  assert.equal(await v.run(`document.querySelectorAll('.su-said[data-from="agent"] a[href^="https://bemeshlink.app/"]').length`), 1);
  assert.deepEqual(await v.run(`OFFICE.said.filter(([what]) => what === "play").map(([, id]) => id)`), Array.from({ length: 13 }, (_, i) => i + 1), "the office played each step once");
  assert.equal(await v.run(`localStorage.getItem("mi-merle")`), null);
  assert.ok(await v.run(`JSON.parse(localStorage.getItem("mi-support")).threads[0].seen > 0`), "read");

  // again: more messages, a person, close, delete
  await v.click("su-replay");
  await v.until(`${text("su-now")}.startsWith("Rediffusion")`, "the replay says so");
  await v.until(`!${text("su-now")}.startsWith("Rediffusion")`, "and ends");
  await v.run(`document.getElementById("su-reply").requestSubmit()`);
  assert.match(await v.run(text("su-more-error")), /Écrivez/);
  await v.type("su-more", "Et demain ?");
  const push = async (id) => { await v.run(`document.getElementById("${id}").focus()`); await v.press("Enter", 13, "\r"); }, focus = "document.activeElement.id";
  await push("su-person");
  await v.until(`document.querySelectorAll('.su-said[data-from="visitor"]').length === 2`);
  assert.ok(await v.run(`document.querySelectorAll('.su-said[data-from="visitor"] .su-text')[1].textContent === "Je voudrais qu’une personne me réponde.\\n\\nEt demain ?"`));
  assert.equal(await v.run(focus), "su-person");
  await v.until(`document.getElementById("su-person").hidden`, "held for a person, a moment later");
  assert.match(await v.run(text("su-state")), /Une personne répondra/);
  assert.equal(await v.run(focus), "su-request-h", "the button is gone: the focus does not go back to the top of the page");
  await v.sound("request");
  // offline, what has no text says that nothing was changed
  const online = (on) => v.page("Network.emulateNetworkConditions", { offline: !on, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
  await online(false);
  await push("su-close");
  await v.until(`${text("su-said")} === "Pas de connexion. Rien n’a changé : réessayez une fois de nouveau en ligne."`);
  assert.equal(await v.run(focus), "su-close");
  await online(true);
  await push("su-close");
  await v.until(`${text("su-state")}.includes("Vous avez fermé cette demande. Elle sera supprimée le")`);
  assert.ok(await v.run(`document.getElementById("su-reply").hidden`));
  assert.equal(await v.run(focus), "su-request-h");
  await v.click("su-delete");
  assert.equal(await v.run("document.activeElement.id"), "su-keep");
  await v.shot("delete");
  await v.click("su-erase");
  await v.until(`${view} === "write"`);
  assert.ok(await v.run(`document.getElementById("su-jump").hidden`), "no answer to read there");
  assert.match(await v.run(text("su-notice")), /supprimée/);
  assert.equal(await v.run(`localStorage.getItem("mi-support")`), null);
  await v.close();
}
{ // (d) a private link from a mail, then (c) several requests, (g) the replay
  for (const theme of ["light", "dark"]) {
    const v = await visitor({ theme });
    await v.go(`/support?lang=fr#support=${S}`);
    assert.ok(!(await v.run("location.href")).includes(S), "the secret left the address bar");
    await v.until(`document.querySelector('.su-said[data-from="agent"]')`);
    assert.ok(!(await v.run("location.href")).includes(S));
    for (const [name, w, h] of SIZES) { await v.resize(w, h); await v.shot(`answered-fr-${theme}-${name}`); }
    await v.resize(390, 844);
    await v.shot(`answered-fr-${theme}-phone-whole`, true);
    await v.resize(1440, 900);
    await v.run(`document.querySelector(".su-route summary").click()`);
    await v.shot(`journey-fr-${theme}`, true);
    await v.run(`OFFICE.said.length = 0; document.getElementById("su-replay").click()`);
    await v.until(`document.querySelector('.su-route li[data-step="now"] b')?.textContent === "Bram (IA)"`);
    await v.shot(`replay-fr-${theme}`);
    await v.until(`!${text("su-now")}.startsWith("Rediffusion")`);
    await v.run(`location.hash = "#support=${N}"`);
    await v.until(`document.querySelector('#su-story .su-text')?.textContent.includes("<img")`, "markup stays text");
    await v.go(`/support?lang=nl#support=${P}`);
    await v.until(`${text("su-state")}.includes("Een mens zal antwoorden")`);
    await v.shot(`person-nl-${theme}`);
    await v.run(`document.querySelector('#su-request-back a[href="#requests"]').click()`);
    await v.until(`document.querySelectorAll("#su-rows .pg-state").length === 3 && [...document.querySelectorAll("#su-rows .pg-state")].every((e) => e.textContent)`);
    await v.shot(`list-nl-${theme}`);
    if (theme === "light") await v.sound("list");
    await v.run(`document.querySelector("#su-rows a").click()`);
    await v.until(`${view} === "request"`);
    await v.run("history.back()");
    await v.until(`${view} === "list"`, "back is back");
    await v.close();
  }
}
{ // without WebGL, with less motion: the picture and the words, and the replay in words
  const v = await visitor({ gl: false, calm: true });
  await v.go(`/support?lang=nl#support=${N}`);
  await v.until(`document.querySelector('.su-said[data-from="agent"]')`);
  assert.equal(await v.run("typeof OFFICE"), "undefined", "the office is not fetched");
  assert.ok(await v.run(`document.getElementById("su-pause").hidden`));
  await v.click("su-replay");
  await v.until(`${text("su-now")}.startsWith("Herhaling van")`);
  await v.shot("replay-nl-words");
  await v.click("su-replay");
  assert.ok(!(await v.run(text("su-now"))).startsWith("Herhaling"));
  await v.close();
}
{ // the links that lead nowhere, and refusals
  const v = await visitor();
  await v.go(`/support?lang=fr#support=${"Z".repeat(43)}`);
  await v.until(`${text("su-notice")}.includes("n’existe plus")`);
  assert.equal(await v.run(view), "write");
  await v.go("/support?lang=fr#support=abc");
  assert.match(await v.run(text("su-notice")), /pas complet/);
  await v.type("su-message", "Un texte à garder");
  await v.go("/support?lang=nl");
  assert.equal(await v.run(`document.getElementById("su-message").value`), "Un texte à garder", "what was typed survives a change of language");
  await v.run(`document.getElementById("su-message").value = ""; document.getElementById("su-form").requestSubmit()`);
  assert.equal(await v.run(`document.activeElement.id + document.getElementById("su-message").getAttribute("aria-invalid")`), "su-messagetrue");
  await v.type("su-message", "Hallo");
  await v.page("Network.emulateNetworkConditions", { offline: true, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
  await v.run(`document.getElementById("su-form").requestSubmit()`);
  await v.until(`${text("su-form-state")}.includes("Geen verbinding")`);
  await v.shot("offline-nl");
  await v.close();
}
const fake = (body) => fetch(origin + "/fake", { method: "POST", body: JSON.stringify(body) });
{ // the server goes away in the middle of a request, then the team stops: what is said at the top is true, and comes back
  const v = await visitor({ size: [390, 844] }), heading = `document.querySelector(".su-route summary b").textContent`, standing = text("su-state");
  await v.go(`/support?lang=fr#support=${W}`);
  await v.until(`${standing} === "L’équipe s’occupe de votre demande."`);
  assert.equal(await v.run(text("su-request-h")), "Mon répéteur · Bonjour, je suis Jean et il se tait depuis…", "named by its first words");
  assert.equal(await v.run(heading), "Au bureau en ce moment");
  const down = "unavailable";
  await fake({ refuse: { "GET ": down, "GET /thread": down }, streams: false });
  await v.until(`${standing}.startsWith("Pas de connexion au serveur")`, "the state says it");
  assert.deepEqual(await v.run(`(() => { const e = document.getElementById("su-state"), r = e.getBoundingClientRect(); return [e.dataset.kind, r.bottom < innerHeight, ${heading}, ${text("su-said")}]; })()`), ["warn", true, "Le trajet", ""]);
  await v.shot("away-fr-phone");
  await fake({ refuse: {}, streams: true });
  await v.until(`${standing} === "L’équipe s’occupe de votre demande." && ${heading} === "Au bureau en ce moment"`, "and is back", 20);
  await fake({ about: { team: { open: false, busy: [], mail: null } } });
  await v.until(`${heading} === "La demande attend" && ${standing}.startsWith("L’équipe est à l’arrêt")`, "a team that stops", 15);
  await v.shot("stopped-fr-phone");
  // over the form: nobody is said to be free, and who works is seen within ten seconds
  await fake({ about: { team: { open: true, busy: [], mail: null } } });
  await v.run(`document.querySelector('#su-request-back a[href="#new"]').click()`);
  await v.until(`${text("su-now")} === "Le bureau est ouvert et attend les demandes."`);
  await fake({ about: { team: { open: true, busy: ["bram"], mail: null } } });
  await v.until(`${text("su-now")} === "Bram (IA) travaille sur une demande."`, "at work", 11);
  await fake({ refuse: { "GET ": down } });
  await v.until(`${text("su-now")}.startsWith("Pas de connexion au serveur")`, "nothing is known", 11);
  await fake({ refuse: {} });
  await v.run(`location.hash = "#requests"`);
  await v.until(`document.querySelector("#su-rows a")?.textContent.startsWith("Mon répéteur · ")`, "in the list too");
  await v.close();
}
{ // (e) no team, or a team that rests: a person answers, and the page says so before anything else
  const team = { open: true, busy: [], mail: "support@example.org" };
  await fake({ about: { team: null } });
  for (const theme of ["light", "dark"]) {
    const v = await visitor({ theme });
    await v.go("/support?lang=fr");
    await v.until(`document.getElementById("content").dataset.team === "person"`);
    assert.ok(await v.run(`!document.getElementById("su-stage").checkVisibility() && !document.getElementById("su-team").checkVisibility() && !document.querySelector(".su-head").innerText.includes("IA")`));
    await v.shot(`nobody-fr-${theme}`);
    if (theme === "light") await v.sound("no team");
    await v.close();
  }
  await fake({ about: { team: { ...team, open: false } } });
  const v = await visitor();
  await v.go("/support?lang=nl");
  await v.until(`document.getElementById("content").dataset.team === "off" && document.getElementById("su-stage").dataset.live === ""`);
  assert.equal(await v.run(text("su-now")), "Het kantoor is voorlopig dicht. De aanvragen wachten.");
  const seen = (all) => v.run(`[...document.querySelectorAll("${all}")].filter((e) => e.checkVisibility()).map((e) => e.textContent).join(" ")`);
  assert.match(await seen(".su-head p"), /^Het team van AI-agents ligt even stil\. Aanvragen wachten: de agents lezen en beantwoorden ze als ze terug zijn, tenzij een mens eerst antwoordt\./);
  assert.match(await seen("#su-write [data-when]"), /^Je bericht gaat naar Anthropic/, "who reads it, team at rest or not");
  await v.shot("closed-nl");
  await v.type("su-message", "Wacht even");
  await v.click("su-send");
  await v.until(`${view} === "request"`);
  // (f) refused, then let through; the streams refused, the page looks by itself
  await fake({ about: { team }, refuse: { "POST ": "rate" }, streams: false });
  await v.go("/support?lang=en#new");
  await v.type("su-message", "Hello");
  await v.run(`document.getElementById("su-form").requestSubmit()`);
  await v.until(`${text("su-form-state")}.includes("Wait a minute")`);
  await v.shot("refused-en");
  await fake({ refuse: {} });
  await v.run(`document.getElementById("su-form").requestSubmit()`);
  await v.until(`document.querySelector('.su-said[data-from="agent"]')`, "the answer, without a stream");
  assert.equal(await v.run(text("su-request-h")), "Hello", "no subject was chosen");
  await fake({ streams: true });
  // the office breaks while the request is open: the picture and the words stay
  await v.run(`OFFICE.fail("lost")`);
  await v.until(`!document.querySelector("#su-scene canvas")`);
  assert.ok(await v.run(`document.getElementById("su-pause").hidden && ${text("su-now")} !== ""`));
  await v.click("su-replay");
  await v.until(`${text("su-now")}.startsWith("Replay")`);
  await v.close();
}
{ // the office breaks before it is ready: it does not come back over the picture
  const v = await visitor({ before: "globalThis.BROKEN = true" });
  await v.go("/support?lang=fr");
  await v.until(`globalThis.OFFICE`);
  await sleep(400);
  assert.ok(await v.run(`document.getElementById("su-stage").dataset.live === undefined && document.getElementById("su-pause").hidden`));
  await v.close();
}
{ // less data: the office waits to be asked for
  const v = await visitor({ size: [390, 844], before: `Object.defineProperty(navigator, "connection", { value: { saveData: true } })` });
  await v.go("/support?lang=fr");
  await v.until(`document.getElementById("su-pause").textContent === "Voir en 3D"`);
  assert.equal(await v.run("typeof OFFICE"), "undefined");
  await v.shot("save-data-fr-phone");
  const asked = `document.getElementById("su-pause").focus()`, focus = `document.activeElement.id + document.getElementById("su-pause").textContent`;
  await v.page("Network.setBlockedURLs", { urls: ["*/office-1.*.js"] });
  await v.run(asked);
  await v.press("Enter", 13, "\r");
  await v.until(`document.querySelector('script[src*="office-1."]') && ${focus} === "su-pauseVoir en 3D"`, "what could not be loaded can be asked for again");
  assert.equal(await v.run("typeof OFFICE"), "undefined");
  await v.page("Network.setBlockedURLs", { urls: [] });
  await v.press("Enter", 13, "\r");
  await v.until(`document.getElementById("su-stage").dataset.live === ""`);
  assert.equal(await v.run(focus), "su-pause", "the button comes back with the focus");
  await v.click("su-pause");
  assert.ok(await v.run(`document.getElementById("su-pause").getAttribute("aria-label") === "Reprendre l’animation" && OFFICE.said.at(-1).join() === "pause,true"`));
  await v.close();
}
{ // the keys: six requests, six keys, and a dead link costs none; a browser that keeps nothing says so
  await fake({ about: { team: null } });
  const keys = `JSON.parse(localStorage.getItem("mi-support"))?.threads.length`, ask = async (v, words) => { await v.type("su-message", words); await v.click("su-send"); await v.until(`${view} === "request" && ${text("su-story")}.includes("${words}")`); };
  const v = await visitor();
  await v.go("/support?lang=en");
  await v.until(`document.getElementById("content").dataset.team === "person"`);
  for (let i = 1; i <= 6; i++) { await v.run(`location.hash = "#new"`); await v.until(`${view} === "write"`); await ask(v, "Request " + i); }
  assert.equal(await v.run(keys), 6);
  await v.run(`location.hash = "#support=${"Z".repeat(43)}"`);
  await v.until(`${text("su-notice")}.includes("no longer exists")`);
  assert.equal(await v.run(keys), 6);
  await v.close();
  const none = await visitor({ before: `Object.defineProperty(window, "localStorage", { get() { throw new Error("denied"); } })` });
  await none.go("/support?lang=en");
  await ask(none, "Hello");
  assert.equal(await none.run(text("su-notice")), "This browser refuses to keep anything. Copy the private link before you leave this page.");
  assert.ok(await none.run(`![...document.querySelectorAll(".su-kept")].some((e) => e.checkVisibility())`), "nor the contrary under it");
  await none.close();
  await fake({ about: { team: { open: true, busy: [], mail: null } } });
}
{ // two requests: what is typed in one stays there, even while a message leaves
  const v = await visitor({ before: `if (!localStorage.getItem("mi-support")) localStorage.setItem("mi-support", '${JSON.stringify({ v: 1, threads: [{ secret: S, at: 1, category: "data", seen: 9 }, { secret: N, at: 2, category: "data", seen: 9 }] })}')` });
  const field = `document.getElementById("su-more").value`, said = text("su-said"), left = `!document.getElementById("content").dataset.sending`, send = () => v.run(`document.getElementById("su-reply").requestSubmit()`);
  const open = async (secret, words) => { await v.run(`location.hash = "#request-" + Math.round(JSON.parse(localStorage.getItem("mi-support")).threads.find((one) => one.secret === "${secret}").at)`); await v.until(`${text("su-story")}.includes("${words}")`); };
  await v.go("/support?lang=fr#requests");
  await open(N, "antwoordt niet");
  await v.type("su-more", "Pour le premier");
  await fake({ refuse: { "POST /thread": "rate" } });
  await send();
  await v.until(`${said}.startsWith("Trop d’essais")`);
  await open(S, "ne répond plus");
  assert.equal(await v.run(`${field} + ${said}`), "", "nothing of the other request");
  await v.type("su-more", "Pour le second");
  await open(N, "antwoordt niet");
  assert.equal(await v.run(field), "Pour le premier");
  await fake({ refuse: {} });
  await v.page("Network.emulateNetworkConditions", { offline: false, latency: 700, downloadThroughput: -1, uploadThroughput: -1 });
  await send();
  await v.type("su-more", ", encore");
  await v.until(left);
  assert.equal(await v.run(field), "Pour le premier, encore", "typed while the message left");
  await send();
  await open(S, "ne répond plus");
  await v.until(left);
  assert.equal(await v.run(field), "Pour le second");
  await open(N, "Pour le premier, encore");
  assert.equal(await v.run(field), "", "it left: it is not proposed again");
  await v.close();
}
for (const size of [[1440, 900], [390, 844]]) { // with the keyboard alone: every control is reached, and shows that it has the focus
  const v = await visitor({ size });
  await v.go(`/support?lang=fr#support=${S}`);
  await v.until(`document.querySelector('.su-said[data-from="agent"]') && document.getElementById("su-stage").dataset.live === ""`);
  const seen = [];
  for (let i = 0; i < 40; i++) {
    await v.press("Tab", 9);
    const one = await v.run(`(() => { const e = document.activeElement, s = getComputedStyle(e), r = e.getBoundingClientRect(), top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return e === document.body ? null : { name: e.id || e.textContent.trim().slice(0, 30), ring: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2, covered: !(e.contains(top) || top?.contains(e)) }; })()`);
    if (!one || one.name === seen[0]?.name) break;
    seen.push(one);
  }
  assert.deepEqual(seen.filter((one) => !one.ring || one.covered), []);
  const names = seen.map((one) => one.name);
  for (const id of ["su-replay", "su-pause", ...(size[0] < 1000 ? ["su-jump"] : []), "su-more", "su-person", "su-copy", "su-close", "su-delete"]) assert.ok(names.includes(id), `${id} in ${names}`);
  await v.close();
}
assert.deepEqual(errors, []);
process.exit(0);
