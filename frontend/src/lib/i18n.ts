// Translation as the old dashboard did it: the key is the English text, a template's key joins its
// literal parts with {0}, {1}… (tests/test_i18n.py extracts the same keys from the sources).
export type Lang = "fr" | "nl" | "en";

let lang: Lang = "en";
let messages: Record<string, string> = {};

export function setLanguage(next: Lang, table: Record<string, string>) {
  lang = next;
  messages = table;
}

export const language = () => lang;
export const locale = () => ({ fr: "fr-BE", nl: "nl-BE" } as Record<string, string>)[lang] || "en-GB";

const lookup = (key: string) => {
  const text = Object.hasOwn(messages, key) ? messages[key] : key;
  return lang === "fr" ? text.replace(/ (?=[:;?!»])|(?<=«) /g, "\u00a0") : text;      // no line starts with a colon
};

export function tr(source: string | TemplateStringsArray, ...values: unknown[]): string {
  if (typeof source === "string") return lookup(source);
  const key = source.map((part, i) => part + (i < values.length ? `{${i}}` : "")).join("");
  return lookup(key).replace(/\{(\d+)\}/g, (_, i) => String(values[Number(i)]));
}

/** A text the server wrote in each language (title, title_fr, title_nl…), in the page's; English when it lacks. */
export const local = (o: object, key: string) => {
  const texts = o as Record<string, unknown>;
  return String(texts[`${key}_${lang}`] || texts[key] || "");
};
