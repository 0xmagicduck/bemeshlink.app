// What a contributor can do alone about their own measurements (privacy page, section Wardriving): get a
// copy, erase them, leave the ranking. The individual upload key is the proof; it is sent to the server
// that issued it and kept nowhere here.
import { useId, useState, type FormEvent } from "react";
import { compact } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { Section } from "@/design/ViewPage";
import { Button } from "@/design/ui/button";

class Refused extends Error {}

async function ask(url: URL, key: string, init: RequestInit = {}) {
  let res: Response;
  try {
    res = await fetch(url, { cache: "no-store", ...init, headers: { ...init.headers, "X-API-Key": key, Authorization: `Bearer ${key}` } });
  } catch {
    throw new Refused(tr("No connection. Check your network and try again."));
  }
  if (res.ok) return res.json();
  throw new Refused(res.status === 403 ? tr("This key is shared: it does not prove which measurements are yours. Write to the address on the privacy page.")
    : res.status === 401 ? tr("This key is not an individual upload key of this server.")
    : res.status === 409 ? tr("This nickname is already taken.")
    : res.status === 400 ? tr("Choose a nickname of 3 to 24 letters, digits, spaces, dots or dashes.")
    : tr("The server could not do it. Try again in a moment."));
}

const field = "h-11 w-full rounded border border-ink/80 bg-page px-3 text-sm";

export function Mine({ door }: { door: string }) {
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean }>({ text: "" });
  const keyId = useId(), nameId = useId();
  const mine = new URL("/api/v1/wardrive/mine", door), profile = new URL("/api/community/v1/wardrive/profile", door);

  const run = async (job: () => Promise<string>) => {
    setBusy(true);
    setSaid({ text: "" });
    try {
      setSaid({ text: await job() });
    } catch (error) {
      setSaid({ text: error instanceof Refused ? error.message : tr("The server could not do it. Try again in a moment."), bad: true });
    }
    setBusy(false);
  };
  const rank = (body: { withdraw: boolean; nickname?: string }) => ask(profile, key.trim(),
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  const download = () => run(async () => {
    const data = await ask(mine, key.trim());
    const href = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
    Object.assign(document.createElement("a"), { href, download: "bemeshlink-wardrive.json" }).click();
    setTimeout(() => URL.revokeObjectURL(href), 10000);
    return tr`${compact(data.data.length)} measurements in the file.`;
  });
  const erase = () => {
    if (!window.confirm(tr("Erase every measurement sent with this key, for good? Download a copy first if you want one."))) return;
    void run(async () => {
      const { erased } = await ask(mine, key.trim(), { method: "DELETE" });
      return tr`${compact(erased.samples)} measurements erased. The map forgets them within a day or two, once its model is trained again.`;
    });
  };
  const leave = () => run(async () => {
    await rank({ withdraw: true });
    return tr("You are no longer in the wardriving ranking. Your measurements still correct the map.");
  });
  const join = (ev: FormEvent) => {
    ev.preventDefault();
    void run(async () => {
      await rank({ withdraw: false, nickname: name.trim() });
      return tr`You appear in the wardriving ranking as ${name.trim()}.`;
    });
  };

  const off = busy || !key.trim();
  return (
    <Section title={tr("Your measurements")}>
      <p className="max-w-[70ch] text-sm">{tr("With an individual upload key, get a copy of what you sent, erase it, or leave the ranking. This page and the public MeshMapper key are shared by everyone and prove nothing: in that case, write to the address on the privacy page.")}</p>
      <div className="mt-3 grid max-w-[70ch] gap-3">
        <label htmlFor={keyId} className="grid gap-1 text-sm">{tr("Individual upload key")}
          <input id={keyId} type="password" autoComplete="off" spellCheck={false} value={key} onChange={(ev) => setKey(ev.target.value)} className={field} />
        </label>
        <div className="flex flex-wrap gap-2">
          <Button className="max-sm:h-11" disabled={off} onClick={download}>{tr("Download my measurements")}</Button>
          <Button className="max-sm:h-11" disabled={off} onClick={erase}>{tr("Erase my measurements")}</Button>
          <Button className="max-sm:h-11" disabled={off} onClick={leave}>{tr("Leave the ranking")}</Button>
        </div>
        <form onSubmit={join} className="flex flex-wrap items-end gap-2">
          <label htmlFor={nameId} className="grid min-w-0 flex-1 basis-48 gap-1 text-sm">{tr("Nickname in the ranking")}
            <input id={nameId} autoComplete="off" maxLength={24} value={name} onChange={(ev) => setName(ev.target.value)} className={field} />
          </label>
          <Button type="submit" size="touch" disabled={off || !name.trim()}>{tr("Appear under this name")}</Button>
        </form>
        <p role={said.bad ? "alert" : "status"} className="text-sm">{said.text}</p>
      </div>
    </Section>
  );
}
