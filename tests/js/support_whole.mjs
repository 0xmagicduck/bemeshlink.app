// The support team from end to end, run by tests/test_support_whole.py: the real server, page, office and /admin, a scripted Claude, an invented mailbox.
import assert from "node:assert/strict";
import { errors, origin, sleep, text, view, visitor } from "./browser.mjs";

const stage = async (what, body = {}) => {
  const answer = await fetch(`${origin}/stage/${what}`, { method: "POST", body: JSON.stringify(body) });
  assert.ok(answer.ok, what);
  return answer.json();
};
/** The real office, which also tells which steps it was given to play. */
const LISTEN = `let kept; Object.defineProperty(globalThis, "OFFICE", { configurable: true, get: () => kept, set: (real) => { globalThis.PLAYED = [];
  kept = { ...real, open: (...more) => { const office = real.open(...more), { play } = office; office.play = (step) => { PLAYED.push(step.id); return play.call(office, step); }; return office; } }; } })`;
const someone = (host, more = {}) => visitor({ gl: "real", before: LISTEN, headers: { "X-Forwarded-For": `203.0.113.${host}` }, ...more });
const live = `document.getElementById("su-stage").dataset.live === ""`;
const at = (who) => `document.querySelector('.su-route:last-of-type li[data-step="now"] b, .su-route li[data-step="now"] b')?.textContent.startsWith("${who}")`;
const count = (from) => `document.querySelectorAll('.su-said[data-from="${from}"]').length`;
const PHONE = /t[eé]l[eé]phone|telefo|\bappel|oproep|\b112\b/i;
const story = text("su-story"), standing = text("su-state");
const ask = async (v, words) => { await v.type("su-message", words); await v.click("su-send"); await v.until(`${view} === "request"`); };
const secret = (v) => v.run(`JSON.parse(localStorage.getItem("mi-support")).threads[0].secret`);
const scene = async (name, play) => { const began = Date.now(); try { await play(); } catch (error) { error.message = `${name}: ${error.message}`; throw error; } console.log(`${name}: ${((Date.now() - began) / 1000).toFixed(1)} s`); };

const owner = await visitor({ headers: { "X-Forwarded-For": "203.0.113.99", Authorization: "Basic " + btoa("owner:" + "a".repeat(43)) } });
const alphonse = await someone(1), wannes = await someone(2, { size: [390, 844], theme: "dark" }), idle = await someone(3, { theme: "dark" });
const first = `document.querySelector("#support-queue button")`;

await scene("two visitors at once", async () => {
  await alphonse.go("/support?lang=fr");
  await wannes.go("/support?lang=nl");
  await idle.go("/support?lang=fr");
  for (const v of [alphonse, wannes, idle]) await v.until(live, "the real office opens", 60);
  // no line: nobody hears about a telephone, neither from the page nor from the API
  for (const v of [alphonse, wannes]) assert.doesNotMatch(await v.run("document.body.innerText"), PHONE);
  assert.deepEqual(await idle.run(`Promise.all([fetch("/api/v1/support").then((r) => r.text()), fetch("/api/v1/support/phone", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((r) => r.status)])
    .then(([about, status]) => [about.includes("phone"), status])`), [false, 404]);
  await idle.shot("whole-idle-fr-dark");
  await stage("hold", { who: "bram" });
  await Promise.all([ask(alphonse, "Bonjour, je suis Alphonse et mon répéteur Colline ne répond plus."), ask(wannes, "Dag, ik ben Wannes en mijn repeater zwijgt.")]);
  await alphonse.until(at("Bram (IA)"), "Bram has the letter");
  await wannes.until(at("Bram (AI)"));
  assert.match(await alphonse.run(story), /Alphonse demande une panne/, "what Lotte says is seen");
  await idle.until(`${text("su-now")}.startsWith("Bram (IA)")`, "who is busy, without a word of the request", 40);
  await alphonse.shot("whole-live-fr-light");
  await wannes.shot("whole-live-nl-dark-phone");
  await stage("release", { who: "bram" });
  await Promise.all([alphonse, wannes].map((v) => v.until(`${count("agent")} === 1`, "the answer")));
  assert.match(await alphonse.run(story), /Bonjour Alphonse,/);
  assert.match(await wannes.run(story), /Dag Wannes,/);
  assert.match(await alphonse.run(standing), /L’équipe a répondu/);
  for (const v of [alphonse, wannes]) {
    const played = await v.run("PLAYED");
    assert.ok(played.length > 5 && new Set(played).size === played.length, "each step is played once: " + played);
  }
  await alphonse.shot("whole-answered-fr-light", true);
  await wannes.shot("whole-answered-nl-dark-phone", true);
  // word for word, what the server sent to each
  const [one, two, three] = await Promise.all([1, 2, 3].map((n) => stage("received", { network: `203.0.113.${n}` }))), keys = [await secret(alphonse), await secret(wannes)];
  assert.ok(one.includes("Bonjour Alphonse") && one.includes("event: step") && two.includes("Dag Wannes") && three.includes('"busy"'), "the wire was listened to");
  assert.ok(!/Wannes|zwijgt|Dag /.test(one) && !one.includes(keys[1]), "nothing of Wannes reaches Alphonse");
  assert.ok(!/Alphonse|Colline ne répond|Bonjour/.test(two) && !two.includes(keys[0]), "nothing of Alphonse reaches Wannes");
  assert.ok(!/Alphonse|Wannes|^data: /m.test(three) && !keys.some((key) => three.includes(key)), "nor anything of both the third");
  const steps = (all) => new Set([...all.matchAll(/^data: \{"id": (\d+)/gm)].map(([, id]) => id));
  assert.ok(steps(one).size > 5 && steps(one).isDisjointFrom(steps(two)), "nor a step");
});

await scene("the replay", async () => {
  for (const [v, word] of [[alphonse, "Rediffusion"], [wannes, "Herhaling"]]) await v.click("su-replay");
  await alphonse.until(`${text("su-now")}.startsWith("Rediffusion")`);
  await wannes.until(`${text("su-now")}.startsWith("Herhaling")`);
  await alphonse.until(at("Bram (IA)"), "the story follows", 60);
  await alphonse.shot("whole-replay-fr-light");
  await alphonse.until(`!${text("su-now")}.startsWith("Rediffusion")`, "it ends", 180);
  await wannes.until(`!${text("su-now")}.startsWith("Herhaling")`, "it ends", 180);
  assert.equal(await alphonse.run(count("agent")), 1);
});

await scene("a letter", async () => {
  await stage("letter", { n: 1, text: "Bonjour, je suis Jean. Mon répéteur ne répond plus." });
  let post;
  for (let t = 0; t < 300 && (post = await stage("post")).sent.length < 2; t++) await sleep(100);
  assert.deepEqual(post.sent.map(({ to }) => to), ["jean@example.be", "jean@example.be"]);
  const [received, answered] = post.sent.map((mail) => mail.text), [, link] = /(\/support\?lang=fr#support=[\w-]{43})/.exec(received) ?? [];
  assert.ok(link, received);
  assert.match(answered, /Bonjour Jean,\n\nVotre répéteur est muet/);
  const jean = await someone(4);
  await jean.go(link);
  await jean.until(`${count("agent")} === 1`);
  assert.match(await jean.run(story), /je suis Jean[^]*Bonjour Jean,/);
  assert.ok(!/Alphonse|Wannes/.test(await jean.run("document.body.innerText")));
  await jean.run(`document.querySelector(".su-route summary").click()`);
  assert.match(await jean.run(story), /La réponse est partie par e-mail/);
  await jean.shot("whole-by-mail-fr-light", true);
  // he writes again by mail: the same request, and one more answer
  await stage("letter", { n: 2, text: "Merci, je suis Jean, et la batterie ?", extra: `In-Reply-To: ${post.sent[1].id}\r\n` });
  await jean.until(`${count("visitor")} === 2 && ${count("agent")} === 2`, "the second letter joins the request", 45);
  for (let t = 0; t < 100 && (post = await stage("post")).sent.length < 3; t++) await sleep(100);
  await sleep(2500);
  post = await stage("post");
  assert.equal(post.sent.length, 3, "one acknowledgement, one answer to each letter");
  assert.deepEqual([post.folders.INBOX, post.folders["INBOX.Support"]], [0, 2], JSON.stringify(post.folders));
  await jean.close();
});

await scene("a person please", async () => {
  await alphonse.click("su-person");
  await alphonse.until(`${standing}.includes("Une personne répondra")`);
  await owner.go("/admin#support", `!document.getElementById("support")?.hidden && ${first}`);
  assert.doesNotMatch(await owner.run("document.body.innerText"), PHONE);
  await owner.until(`${first}?.querySelector(".whose")?.textContent === "Pour vous\u00a0: la personne veut un humain"`, "first in the list");
  await owner.click("support-queue");
  await owner.run(`${first}.click()`);
  await owner.until(`document.getElementById("thread-messages").textContent.includes("Alphonse")`);
  await owner.shot("whole-admin-request", true);
  await owner.type("thread-text", "Je passe voir Colline demain.");
  await owner.run(`document.querySelector('#thread-form button[value="reply"]').click()`);
  await alphonse.until(`${count("human")} === 1`, "the visitor sees it", 45);
  assert.match(await alphonse.run(standing), /Une personne a répondu/);
  assert.match(await alphonse.run(story), /Je passe voir Colline demain/);
  await alphonse.shot("whole-person-fr-light", true);
});

const paused = `document.getElementById("team-state").textContent.startsWith("En pause\u00a0: rien ne part.")`;
await scene("a pause while a request is handled", async () => {
  for (const [host, who, name] of [[5, "bram", "Paul"], [6, "nora", "Rose"]]) {
    const v = await someone(host);
    await v.go("/support?lang=fr");
    await stage("hold", { who });
    await ask(v, `Bonjour, je suis ${name}, mon répéteur se tait.`);
    await v.until(at(who === "bram" ? "Bram" : "Nora"), who);
    await owner.click("team-switch");
    await owner.until(paused);
    await stage("release", { who });
    await v.until(`${text("su-now")}.includes("L’équipe est à l’arrêt pour l’instant")`, `paused at ${who}'s desk`);
    await sleep(2500);
    assert.equal(await v.run(count("agent")), 0, "nothing leaves");
    if (who === "bram") { await v.shot("whole-paused-fr-light"); await owner.shot("whole-admin-paused", true); }
    await owner.click("team-switch");
    await owner.until(`!${paused}`);
    await v.until(`${count("agent")} === 1`, "the answer, after the pause", 30);
    await v.close();
  }
});

await scene("the budget is reached", async () => {
  await stage("spend", { usd: 100 });
  const v = await someone(7);
  await owner.until(`document.getElementById("team-state").textContent.startsWith("Arrêtée\u00a0: le budget est atteint.")`, "/admin says so", 40);
  await v.go("/support?lang=fr");
  await v.until(`document.getElementById("content").dataset.team === "off"`);
  assert.match(await v.run(`document.getElementById("content").innerText`), /Les demandes attendent : les agents les lisent et y répondent à leur retour[^]*Votre message est transmis à Anthropic/, "said before anything is sent");
  await ask(v, "Bonjour, je suis Zoé, mon répéteur se tait.");
  await v.until(`${standing} === "L’équipe est à l’arrêt pour l’instant. La demande attend, et une personne peut y répondre."`);
  await v.shot("whole-budget-fr-light", true);
  await owner.shot("whole-admin-budget", true);
  await sleep(2000);
  assert.equal(await v.run(count("agent")), 0);
  await stage("spend", { usd: -100 });
  await v.until(`${count("agent")} === 1`, "taken up the next day", 60);
  await v.close();
});

await scene("a page of the version before", async () => {
  const v = await someone(9), said = "Bonjour, je suis Omer et j'écris à une personne.";
  await v.go("/support?lang=fr");
  const api = (path, more) => v.run(`fetch("/api/v1/support${path}", { ...${JSON.stringify(more)}, headers: { "Content-Type": "application/json", Authorization: "Bearer ${"O".repeat(43)}" } }).then((r) => r.json())`);
  await api("", { method: "POST", body: JSON.stringify({ secret: "O".repeat(43), category: "help", message: said, lang: "fr" }) });
  await sleep(4000);
  const { stage: whose, state, steps, messages } = await api("/thread", {});
  assert.deepEqual([whose, state, messages.length], ["person", "waiting", 1], "it said that a person answers: no agent reads it");
  assert.ok(!steps.some(({ agent }) => agent !== "owner"), JSON.stringify(steps));
  await owner.until(`[...document.querySelectorAll("#support-queue li")].some((row) => row.textContent.includes("Omer") && row.textContent.includes("Pour vous"))`, "in /admin, for the owner", 40);
  await v.close();
});

await scene("the server stops in the middle", async () => {
  const v = await someone(8);
  await v.go("/support?lang=fr");
  await stage("hold", { who: "bram" });
  await ask(v, "Bonjour, je suis Luce, mon répéteur se tait.");
  await v.until(at("Bram"));
  for (const [how, who] of [["SIGTERM", "bram"], ["SIGKILL", "nora"]]) {
    await stage("stop", { how });
    await v.until(`${standing}.includes("Pas de connexion au serveur")`, "the page says so", 30);
    assert.match(await v.run(story), /je suis Luce/, "and keeps the request");
    if (how === "SIGTERM") { await v.shot("whole-stopped-fr-light"); await stage("hold", { who: "nora" }); }
    await stage("release", { who });
    await stage("start");
    if (how === "SIGTERM") await v.until(at("Nora"), "the next start takes the request up again", 60);
  }
  await v.until(`${count("agent")} === 1 && ${standing}.includes("L’équipe a répondu")`, "the answer after two stops", 60);
  await sleep(3000);
  assert.equal(await v.run(count("agent")), 1, "a single answer");
  const played = await v.run("PLAYED");
  assert.equal(new Set(played).size, played.length, "each step is played once: " + played);
  await v.shot("whole-after-stops-fr-light", true);
});

assert.deepEqual(errors, []);
process.exit(0);
