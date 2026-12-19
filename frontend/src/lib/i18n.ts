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

const lookup = (key: string) => (Object.hasOwn(messages, key) ? messages[key] : key);

export function tr(source: string | TemplateStringsArray, ...values: unknown[]): string {
  if (typeof source === "string") return lookup(source);
  const key = source.map((part, i) => part + (i < values.length ? `{${i}}` : "")).join("");
  return lookup(key).replace(/\{(\d+)\}/g, (_, i) => String(values[Number(i)]));
}
