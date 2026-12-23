import { setLanguage, tr, locale } from "./i18n";

afterEach(() => setLanguage("en", {}));

test("a plain key returns its translation, or itself when untranslated", () => {
  setLanguage("fr", { Overview: "Vue d'ensemble" });
  expect(tr("Overview")).toBe("Vue d'ensemble");
  expect(tr("Nowhere")).toBe("Nowhere");
});

test("a template key joins its literal parts with numbered slots", () => {
  setLanguage("fr", { "{0} repeaters in {1}": "{0} répéteurs à {1}" });
  expect(tr`${3} repeaters in ${"Liège"}`).toBe("3 répéteurs à Liège");
});

test("an untranslated template interpolates in English", () => {
  setLanguage("fr", {});
  expect(tr`${3} repeaters`).toBe("3 repeaters");
});

test("no French line starts with a colon or a question mark", () => {
  setLanguage("fr", { "Is it «up»?": "Est-il « actif » : {0} ?" });
  expect(tr("Is it «up»?")).toBe("Est-il «\u00a0actif\u00a0»\u00a0: {0}\u00a0?");
});

test("the locale follows the page language", () => {
  setLanguage("fr", {});
  expect(locale()).toBe("fr-BE");
  setLanguage("nl", {});
  expect(locale()).toBe("nl-BE");
  setLanguage("en", {});
  expect(locale()).toBe("en-GB");
});
