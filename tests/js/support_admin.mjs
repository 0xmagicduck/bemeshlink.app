// Runs the two scripts of /admin over a page of stand-in elements: node support_admin.mjs <web folder> < {"inbox": …, "threads": {id: …}, "clicks": [[id, answer], …]}
// Prints what the owner reads, first in the list then in each request; and of Telegram, before then after each of the clicks, whose answer is given.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const { inbox, threads, clicks = [] } = JSON.parse(readFileSync(0, "utf8")), web = process.argv[2];
let answer = null;

class Element {
  constructor(tag) { Object.assign(this, { tag, children: [], dataset: {}, attributes: {}, listeners: {}, inner: {}, options: [0], hidden: false, value: "" }); }
  get textContent() { return this.children.map((child) => child.textContent ?? String(child)).join(""); }
  set textContent(text) { this.children = [String(text)]; }
  get lastElementChild() { return this.children.at(-1); }
  append(...children) { this.children.push(...children); }
  prepend(...children) { this.children.unshift(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return this.attributes[name]; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  querySelector(selector) { return (this.inner[selector] ??= new Element(selector)); }
  querySelectorAll() { return []; }
  contains() { return false; }
  focus() {}
  remove() {}
}
const page = new Element("html"), get = (selector) => page.querySelector(selector);
const state = { now: inbox.now, flags: {}, counts: [], audit: [], workers: [], jobs: [] };
const document = { querySelector: get, querySelectorAll: () => [], createElement: (tag) => new Element(tag), body: new Element("body"), activeElement: null, addEventListener() {} };
const fetch = async (path, request) => {
  const name = path.replace("/admin/", ""), data = request.body ? answer : name === "support" ? inbox : name.startsWith("support/") ? threads[name.slice(8)] : name === "state" ? state : {};
  return { ok: name !== "site", status: 200, json: async () => data };
};
const context = vm.createContext({ document, fetch, Intl, console, URL, location: { hash: "" }, navigator: {}, setTimeout: () => 0, setInterval: () => 0, addEventListener() {} });
context.window = context;
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));
for (const file of ["compute-admin.js", "support-admin.js"]) vm.runInContext(readFileSync(`${web}/${file}`, "utf8"), context);
await settle();
vm.runInContext("render()", context);

const rows = get("#support-queue").children.map((item) => item.children[0]).filter((row) => row.attributes), text = (selector) => get(selector).textContent;
const said = { verdict: text("#verdict-detail"), counts: text("#support-counts"), team: !get("#team").hidden, state: text("#team-state"), on: get("#team-switch").attributes["aria-checked"],
  summary: text("#team-summary"), facts: get("#team-facts").children.map((item) => item.children.map((child) => child.textContent).join("|")),
  rows: rows.map((row) => [Number(row.attributes["data-thread"]), row.children.find((child) => child.className === "whose")?.textContent ?? null]),
  names: rows.map((row) => row.children.find((child) => child.tag === "b").textContent), threads: {} };
for (const row of rows) {
  row.listeners.click();
  await settle();
  said.threads[row.attributes["data-thread"]] = { title: text("#thread-title"), facts: get("#thread-facts").children.map((child) => child.textContent), steps: get("#thread-steps .log").children.slice(1).map((item) => item.children[1]?.textContent),
    from: get("#thread-messages").children.map((item) => item.children[0].textContent.replace(/, \d.*/, "")), give: !get("#thread-give").hidden, take: !get("#thread-take").hidden, theirs: !get("#thread-theirs").hidden };
}
const telegram = () => get("#telegram").hidden ? null : { level: get("#telegram").dataset.level, says: text("#telegram-state"), link: get("#telegram-open").hidden ? null : [text("#telegram-open"), get("#telegram-open").href],
  buttons: ["link", "unlink", "yes", "no"].filter((id) => !get("#telegram-" + id).hidden) };
said.telegram = [telegram()];
for (const [id, given] of clicks) {
  answer = given;
  get("#" + id).listeners.click({ currentTarget: get("#" + id) });
  await settle();
  said.telegram.push(telegram());
}
console.log(JSON.stringify(said).replaceAll("\u00a0", " "));
