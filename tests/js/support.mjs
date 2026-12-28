// The support page's pure parts, run in a context without a document. argv: support.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
const context = vm.createContext({ Intl, URL, SUPPORT_MESSAGES: {}, PAGE_LANG: "en" });
vm.runInContext(readFileSync(process.argv[2], "utf8") + "\nglobalThis.Support = Support;", context);
const { words, told, calling, sentence, story, stops, events, linked, took } = context.Support;
const same = (got, wanted, what) => assert.deepEqual(JSON.parse(JSON.stringify(got)), wanted, what);

// every step of the contract has words, now and once done; an agent's name always says it is an AI
const step = (action, more = {}) => ({ id: 1, at: 1, agent: "bram", action, ...more });
for (const one of [step("arrive", { by: "mail" }), step("arrive", { by: "site" }), step("arrive", { by: "phone" }), step("ring"), step("talk"), step("hangup"), step("collect"), step("read"), step("pass", { to: "ines" }), step("pass", { to: "owner" }), step("search", { what: "search_site" }), step("web", { what: "search_web" }),
  step("ask", { what: "relay" }), step("ask", { what: "a tool of tomorrow" }), step("write"), step("check"), step("send", { by: "site" }), step("sent", { by: "mail" }), step("sent", { by: "site" }), step("close"),
  ...["busy", "budget", "error", "pause"].map((why) => step("wait", { why })), ...["person", "legal", "security", "proof", "unsure", "limit"].map((why) => step("hold", { why }))]) {
  assert.match(sentence(one), /^[A-Z].*\.$/, JSON.stringify(one));
  assert.doesNotMatch(sentence(one) + words(one, true).text, /[{}]|undefined/, JSON.stringify(one));
}
assert.equal(sentence(step("read")), "Bram (AI) is reading the request.");
assert.equal(words(step("read"), true).text, "read the request");
assert.deepEqual([sentence(step("web")), words(step("web"), true).text], ["Bram (AI) is searching the internet.", "searched the internet"]);
assert.equal(sentence(step("pass", { agent: "nora", to: "bram" })), "Nora (AI) is giving the answer back to Bram (AI).");
assert.equal(new Set(["busy", "budget", "error", "pause"].map((why) => sentence(step("wait", { why })))).size, 4, "each wait says why");
assert.equal(sentence(step("dance")), "", "a step of tomorrow is left out");
assert.equal(sentence(step("hold", { why: "constructor" })), "A person will answer. No delay is promised.", "a reason of tomorrow keeps the fact");

// each journey stands between the message that began it and the answer; writing again opens another one
const said = (id, at, from) => ({ id, at, from }), at = (id, when) => ({ id, at: when, agent: "lotte", action: "read" });
same(story([said(1, 10, "visitor"), said(2, 20, "agent"), said(3, 30, "visitor"), said(4, 40, "human")], [at(1, 10), at(2, 19), at(3, 20), at(4, 30), at(5, 35)]).map((p) => [p.key, p.steps?.map((s) => s.id)]),
  [["m1", null], ["s1", [1, 2, 3]], ["m2", null], ["m3", null], ["s3", [4, 5]], ["m4", null]].map(([k, v]) => (v ? [k, v] : [k, null])));
same(story([said(1, 10, "visitor")], []).map((p) => p.key), ["m1"], "a request nobody took yet");

// a call: who takes it over, how it ends, and its place before the letter that it leaves in the very second it ends
const line = (...acts) => acts.map(([agent, action], i) => ({ id: i + 1, at: 10 + i, agent, action }));
const call = line(["lotte", "ring"], ["lotte", "talk"], ["bram", "search"], ["bram", "talk"], ["bram", "talk"], ["bram", "hangup"], ["bram", "close"]);
same(told(call, []).map(sentence), ["Lotte (AI) hears the telephone ring.", "Lotte (AI) is on the telephone with you.", "Bram (AI) is looking in the documentation.", "Bram (AI) takes over the call.", "Bram (AI) is on the telephone with you.",
  "Bram (AI) hangs up.", "The call is over. No request was left."]);
assert.equal(words(told(call, [])[3], true).text, "took over the call");
assert.equal(JSON.stringify(told(told(call, []), [])), JSON.stringify(told(call, [])), "said once or twice, it is the same");
assert.equal(told(call, [said(2, 15, "visitor")]).at(-1).why, undefined, "a request was left, then closed");
assert.equal(told([at(1, 5), { ...at(2, 6), action: "close" }], []).at(-1).why, undefined, "no call");
same([1, 2, 3, 5, 6, 7].map((n) => calling(call.slice(0, n))), [true, true, true, true, false, false]);
assert.ok(!calling([]) && !calling([at(1, 5)]));
same(story([said(1, 10, "visitor"), said(2, 15, "visitor"), said(3, 30, "agent")], [...call.slice(0, 6), at(8, 15), at(9, 20)]).map((p) => [p.key, p.steps?.map((s) => s.id) ?? null]),
  [["m1", null], ["s1", [1, 2, 3, 4, 5, 6]], ["m2", null], ["s2", [8, 9]], ["m3", null]]);

const road = [["lotte", "arrive", { by: "site" }], ["lotte", "collect"], ["lotte", "read"], ["lotte", "pass", { to: "bram", say: "For you" }], ["bram", "read"], ["bram", "ask", { what: "incidents" }], ["bram", "ask", { what: "relay" }],
  ["bram", "ask", { what: "relay" }], ["bram", "write"], ["bram", "pass", { to: "nora" }], ["nora", "check"], ["nora", "pass", { to: "owner" }], ["nora", "hold", { why: "unsure" }], ["nora", "close"]]
  .map(([agent, action, more], i) => ({ id: i + 1, at: 100 + i, agent, action, ...more }));
same(stops(road).map((s) => [s.who, s.steps.length]), [["door", 1], ["lotte", 3], ["bram", 4], ["nora", 2], ["owner", 2]]);
assert.equal(words(stops(road)[2].steps[1], true).text, "asked Merle (AI) for the outages and a repeater’s record");
assert.equal(road[5].what, "incidents", "the steps themselves are left as they came");

// the stream, cut anywhere
const stream = 'event: hello\ndata: {"after":0,"busy":[]}\n\n: ping\n\nevent: step\ndata: {"id":7,"say":"a: b"}\n\n';
let rest = "", got = [];
for (const c of stream) { const [found, left] = events(rest + c); rest = left; got.push(...found); }
same(got, [{ event: "hello", data: { after: 0, busy: [] } }, { event: "step", data: { id: 7, say: "a: b" } }]);

// only the addresses of the site become links
const home = ["https://bemeshlink.app"];
same(linked("See https://bemeshlink.app/statut. Or (https://bemeshlink.app/#radio)", home), ["See ", { href: "https://bemeshlink.app/statut" }, ". Or (", { href: "https://bemeshlink.app/#radio" }, ")"]);
for (const bad of ["https://bemeshlink.app.evil.test/a", "https://bemeshlink.app@evil.test/a", "javascript:alert(1)", "http://bemeshlink.app/a", "https://evil.test/?https://bemeshlink.app"])
  assert.ok(linked(`go ${bad} now`, home).every((part) => typeof part === "string"), bad);
assert.equal(linked("a <b>x</b> https://bemeshlink.app/a\"b", home).map((part) => part.href ?? part).join(""), "a <b>x</b> https://bemeshlink.app/a\"b", "nothing is lost");
same([0, 42, 100, 7200].map(took), ["1 s", "42 s", "2 min", "2 h"]);
