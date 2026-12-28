import type { Shell } from "@/lib/report";

export const SHELL: Shell = {
  lang: "en", brand: "BeMeshLink", region: "Belgium",
  links: [{ href: "/ideas", label: "Ideas and bugs" }, { href: "https://bbs.example.org/", label: "BBS" }],
  languages: [{ code: "fr", href: "index.html", label: "Français" }, { code: "nl", href: "index.nl.html", label: "Nederlands" }],
  apiPage: "api.en.html", networkLink: { href: "https://bemeshlink.app/", label: "Belgian networks" },
  generated: "2026-12-18 11:40 UTC", generatedIso: "2026-12-18T11:40:00Z", window: "24", sources: "mqtt", compute: "42",
};
