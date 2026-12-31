// One call, run by tests/test_support_whole.py: the real server, page, office and /admin; the test plays the gateway, ElevenLabs and Claude.
import assert from "node:assert/strict";
import { errors, origin, sleep, text, view, visitor } from "./browser.mjs";

const stage = async (what, body = {}) => {
  const answer = await fetch(`${origin}/stage/${what}`, { method: "POST", body: JSON.stringify(body) });
  assert.ok(answer.ok, what);
  return answer.json();
};
const someone = (host, more = {}) => visitor({ gl: "real", headers: { "X-Forwarded-For": `203.0.113.${host}` }, ...more });
const live = `document.getElementById("su-stage").dataset.live === ""`, now = text("su-now"), standing = text("su-state"), story = text("su-story");
const caller = await someone(1), other = await someone(2, { theme: "dark" });      // the same request in a second browser, in the evening
const owner = await visitor({ headers: { "X-Forwarded-For": "203.0.113.99", Authorization: "Basic " + btoa("owner:" + "a".repeat(43)) } });
const shoot = async (name, id) => { for (const [v, theme] of [[caller, "light"], [other, "dark"]]) for (const [size, w, h] of [["phone", 390, 844], ["desktop", 1440, 900]]) {
  await v.resize(w, h);
  if (id) await v.run(`document.getElementById("${id}").scrollIntoView({ block: "center" })`); else await v.run("scrollTo(0, 0)");
  await v.shot(`${name}-fr-${theme}-${size}`);
} };
const both = async (what, why, seconds) => { for (const v of [caller, other]) await v.until(what, why, seconds); };
const facts = text("team-facts");

for (const v of [caller, other]) {
  await v.go("/support?lang=fr");
  await v.until(live, "the real office opens", 60);
  await v.click("su-code-get");
  await v.until(`document.querySelector(".su-digits b")`);
}
await shoot("block", "su-code");
await owner.go("/admin#support", `!document.getElementById("team")?.hidden`);
await owner.run(`document.querySelector("#team details").open = true`);
await owner.until(`${facts}.includes("Téléphone +3220000000\u00a0: ouvert")`);

const digits = `document.querySelector(".su-digits b").textContent.replace(/\\D/g, "")`;
// the code is typed: the page follows the call; the second browser opens its private link
const code = await caller.run(digits), { secret } = await caller.run(`JSON.parse(localStorage.getItem("mi-support-code"))`);
assert.match(await stage("gate"), /menu-all/);
assert.match(await stage("gate", { at: "menu", Digits: code }), /notice-fr/);
await caller.until(`${view} === "request" && ${now}.endsWith("Lotte (IA) entend le téléphone sonner.")`, "the telephone rings");
await other.run(`location.hash = "#support=${secret}"`);
await other.until(`${view} === "request" && ${now}.endsWith("Lotte (IA) entend le téléphone sonner.")`);
await caller.shot("ring-fr-light-desktop");
assert.match(await stage("gate", { at: "notice", Digits: "1" }), /<Dial/);
await both(`${now}.endsWith("Lotte (IA) est au téléphone avec vous.")`);
assert.equal(await caller.run(standing), "L’appel est en cours. Si vous laissez une demande, elle s’affichera ici quand vous aurez raccroché.");
await owner.until(`${facts}.includes("Téléphone +3220000000\u00a0: en communication")`, "/admin says so", 40);
await sleep(2500);
await shoot("call-lotte");

const said = await stage("hears", { words: "Bonjour, je suis Alphonse et mon répéteur Colline ne répond plus." });
assert.match(said, /<LotteFR>Bram connaît les pannes\.<\/LotteFR>.*<BramFR>.*Voici ce que je propose\..*je suis Alphonse/);
await both(`${story}.includes("Prend le relais au téléphone.") || ${story}.includes("A pris le relais au téléphone.")`, "Bram has the line");
assert.ok(!(await caller.run(story)).includes("Alphonse"), "nothing of what is said is on the page");
await sleep(3500);
await shoot("call-bram");
await stage("hears", { words: "Oui." });
await stage("hangup");
await both(`${story}.includes("Bonjour, je suis Alphonse et mon répéteur Colline ne répond plus.")`, "the request, once the caller hung up");
await caller.until(`document.querySelectorAll('.su-said[data-from="agent"]').length === 1`, "the answer of the team that writes", 60);
await other.until(`document.querySelectorAll('.su-said[data-from="agent"]').length === 1`);
assert.match(await caller.run(standing), /L’équipe a répondu/);
assert.match(await caller.run(story), /Bonjour Alphonse,/);
assert.match(await caller.run(`document.querySelector(".su-route").textContent`), /A entendu le téléphone sonner\..*A pris le relais au téléphone\..*A raccroché\.$/);
assert.ok(await caller.run(`!document.getElementById("su-reply").hidden && localStorage.getItem("mi-support-code") === null`));
await sleep(1500);
await shoot("answered");

for (const v of [caller, other]) await v.click("su-replay");
await both(`${now}.startsWith("Rediffusion") && ${now}.endsWith("Lotte (IA) est au téléphone avec vous.")`, "the replay begins with the call", 60);
await sleep(1500);
await shoot("replay-call");
await both(`${now}.startsWith("Rediffusion") && ${now}.includes("Nora (IA)")`, "and goes on to the answer", 180);
await both(`!${now}.startsWith("Rediffusion")`, "it ends", 180);

await owner.until(`${facts}.includes("Téléphone +3220000000\u00a0: ouvert") && ${facts}.includes("1 appel en 24 heures")`, "the line is free again", 40);
const picture = async (name) => { for (const theme of ["light", "dark"]) {
  await owner.run(`document.documentElement.dataset.theme = "${theme}"`);
  for (const [size, w, h] of [["phone", 390, 844], ["desktop", 1440, 900]]) { await owner.resize(w, h); await owner.shot(`admin-${name}-fr-${theme}-${size}`, true); }
} };
await picture("line");
await owner.run(`document.querySelector("#support-queue button").click()`);
await owner.until(`document.getElementById("thread-messages").textContent.includes("Alphonse")`);
await owner.run(`document.getElementById("thread-steps").open = true`);
assert.match(await owner.run(`document.getElementById("thread-facts").textContent`), /, par téléphone/);
const steps = await owner.run(text("thread-steps"));
for (const words of ["Le téléphone de Lotte sonne", "Lotte est en ligne", "Bram prend l’appel", "Bram raccroche"]) assert.ok(steps.includes(words), steps);
await picture("request");

// the code of the second browser still waits: a call that ends before its caller agreed leaves nothing, and the page says so
await other.run(`location.hash = "#new"`);
await other.until(`document.getElementById("su-phone").checkVisibility() && document.querySelector(".su-digits")`);
await stage("gate", { CallSid: "c2" });
await stage("gate", { CallSid: "c2", at: "menu", Digits: await other.run(digits) });
await other.until(`${view} === "request" && ${now}.endsWith("Lotte (IA) entend le téléphone sonner.")`);
await stage("hangup", { CallSid: "c2" });
await other.until(`${text("su-notice")} === "Cet appel a été effacé, ou s’est terminé avant que vous parliez. Nous ne gardons rien de vos paroles. Si vous avez parlé, notre fournisseur vocal efface sa copie d’ici un jour."`);
assert.equal(await other.run(`JSON.parse(localStorage.getItem("mi-support")).threads.length`), 1);
assert.deepEqual(errors, []);
process.exit(0);
