// The owner's Telegram in /admin, over an invented server: node support_telegram.mjs, run by tests/test_support_page.py: BrowserTests.
import assert from "node:assert/strict";
import { errors, origin, text, visitor } from "./browser.mjs";

const now = Date.now() / 1000, bot = { bot: "example_bot", linked: false, away: false, at: now - 12, error: null, code_until: null };
const states = { off: null, apart: bot, linked: { ...bot, linked: true }, away: { ...bot, linked: true, away: true }, key: { ...bot, error: "key" }, elsewhere: { ...bot, linked: true, error: "elsewhere" },
  network: { ...bot, linked: true, error: "network", at: now - 5400 } };
const server = (telegram) => fetch(origin + "/fake", { method: "POST", body: JSON.stringify({ telegram }) });
const ready = `!document.getElementById("support")?.hidden`, says = text("telegram-state"), focused = `document.activeElement.id`;
/** Nothing wider than the screen, nor smaller than the other buttons of /admin. */
const sound = (v) => v.run(`(() => { const least = innerWidth < 800 ? 38 : 22;
  return [...document.querySelectorAll("#telegram :is(a, button)")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height < least).map((e) => e.id + " " + e.getBoundingClientRect().height).concat(document.documentElement.scrollWidth > innerWidth ? "too wide" : []); })()`);
const seen = (id) => `document.getElementById("telegram-${id}").checkVisibility()`;

for (const [theme, size, name] of [["light", [1440, 900], ""], ["dark", [1440, 900], ""], ["light", [390, 844], "-phone"], ["dark", [390, 844], "-phone"]]) {
  const v = await visitor({ theme, size }), shot = (state) => v.shot(`admin-telegram-${state}-${theme}${name}`);
  for (const [state, telegram] of Object.entries(states)) {
    await server(telegram);
    await v.go("/admin#support", ready);
    assert.equal(await v.run(`document.getElementById("telegram").checkVisibility()`), Boolean(telegram), state);
    await shot(state);
    assert.deepEqual(await sound(v), [], state);
  }
  if ((theme === "dark") !== Boolean(name)) { await v.close(); continue; }
  // with the keyboard alone: the link, then the question before the account is forgotten
  await server(bot);
  await v.go("/admin#support", ready);
  await v.run(`document.getElementById("telegram-link").focus()`);
  await v.press("Enter", 13, "\r");
  await v.until(seen("open"));
  assert.equal(await v.run(focused), "telegram-open");
  assert.deepEqual(await v.run(`(({ tagName, href, target, rel }) => [tagName, href, target, rel])(document.getElementById("telegram-open"))`), ["A", "https://t.me/example_bot?start=" + "c".repeat(22), "_blank", "noopener"]);
  assert.match(await v.run(says), /encore 10 min/);
  await shot("link");
  assert.deepEqual(await sound(v), []);
  await server(states.linked);
  await v.until(`${says}.startsWith("Relié au bot @example_bot")`, "the page sees that the account is linked", 20);
  assert.equal(await v.run(focused), "telegram-unlink", "the focus stays in the block");
  await v.press("Enter", 13, "\r");
  assert.equal(await v.run(focused), "telegram-no", "the question starts on the answer that changes nothing");
  await shot("question");
  assert.deepEqual(await sound(v), []);
  await v.press("Enter", 13, "\r");
  assert.deepEqual([await v.run(focused), await v.run(seen("unlink"))], ["telegram-unlink", true]);
  await v.press("Enter", 13, "\r");
  await v.run(`document.getElementById("telegram-yes").focus()`);
  await v.press("Enter", 13, "\r");
  await v.until(seen("link"));
  assert.equal(await v.run(focused), "telegram-link");
  await v.close();
}
assert.deepEqual(errors, []);
process.exit(0);
