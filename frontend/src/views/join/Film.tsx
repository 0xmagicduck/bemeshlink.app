// "The journey of a message": a 12 s loop, muted until asked, over four written steps, on the black slab. The files
// are named by render.py (MAP_ASSETS); without them, as in a bare dev page, nothing is drawn.
import { Pause, Play, Volume2, VolumeX } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { cn } from "@/design/cn";
import { useCalm } from "@/design/motion";
import { Button } from "@/design/ui/button";
import { tr } from "@/lib/i18n";

/** When each step starts in the film, in seconds of its 12. */
export const CUES = [0, 2.75, 6, 9.35];

const PHONE = "(width < 40rem)";   // Tailwind's max-sm
const onPhone = (cb: () => void) => { const m = window.matchMedia?.(PHONE); m?.addEventListener("change", cb); return () => m?.removeEventListener("change", cb); };
const onWake = (cb: () => void) => { document.addEventListener("visibilitychange", cb); return () => document.removeEventListener("visibilitychange", cb); };
const assets = (): Record<string, string> => { try { return JSON.parse(document.documentElement.dataset.mapAssets || "{}"); } catch { return {}; } };

/** A reader who saves data chooses to load the film. */
const sparing = () => !!(navigator as { connection?: { saveData?: boolean } }).connection?.saveData;

const key = "focus-visible:-outline-offset-3 focus-visible:outline-on-slab";

export function Film() {
  const [files] = useState(assets), calm = useCalm(), tall = useSyncExternalStore(onPhone, () => !!window.matchMedia?.(PHONE).matches), awake = useSyncExternalStore(onWake, () => !document.hidden);
  const [near, setNear] = useState(false), [shown, setShown] = useState(false), [held, setHeld] = useState(sparing), [asked, setAsked] = useState(!held), [failed, setFailed] = useState(false), [sound, setSound] = useState(false), [step, setStep] = useState(-1);
  const box = useRef<HTMLDivElement>(null), video = useRef<HTMLVideoElement>(null), clock = useRef(0);
  const src = near && asked && !calm && !failed ? files[tall ? "filmTall" : "film"] : undefined, at = src ? step : -1, run = shown && awake && !held;

  useEffect(() => {
    const el = box.current;
    if (!el || calm) return;
    const watch = (margin: string, then: (seen: boolean) => void) => { const o = new IntersectionObserver((e) => then(e[e.length - 1].isIntersecting), { rootMargin: `${margin} 0px` }); o.observe(el); return o; };
    const eyes = [watch("50%", (seen) => seen && setNear(true)), watch("-15%", setShown)];
    return () => eyes.forEach((o) => o.disconnect());
  }, [calm]);

  useEffect(() => {
    if (!run) video.current?.pause();
    // refused (a phone saving its battery): the button then offers to play; a file that fails is onError's
    else video.current?.play().catch((e) => { if (e.name === "NotAllowedError") setHeld(true); });
  }, [src, run]);

  if (!files.film) return null;
  const Icon = held ? Play : Pause, Ear = sound ? Volume2 : VolumeX;
  return (
    // on a wide screen the picture and its steps fit the window together
    <figure aria-labelledby="film-title" className="@container mt-5 overflow-hidden bg-slab text-sm text-on-slab max-sm:-mx-4 sm:max-w-[clamp(40rem,(100svh-15rem)*1.78,80rem)] sm:rounded">
      <div ref={box} className={cn("relative", tall ? "aspect-[4/5]" : "aspect-video")}>
        <img src={files[tall ? "filmTallPoster" : "filmPoster"]} loading="lazy" decoding="async" className="size-full object-cover"
          alt={tr("A message leaves a small radio beside a phone, reaches a repeater on a roof, then another on a hill, and arrives on a second phone.")} />
        {src && <video ref={video} src={src} muted={!sound} loop playsInline preload="auto" aria-hidden className="absolute inset-0 size-full object-cover"
          onLoadedMetadata={(e) => { e.currentTarget.currentTime = clock.current; }}   // a turned phone takes the other cut where this one was
          onTimeUpdate={(e) => { const t = e.currentTarget.currentTime; if (t) clock.current = t; setStep(CUES.filter((c) => c <= t).length - 1); }}
          onPlay={() => setHeld(false)} onPause={(e) => { if (run && e.currentTarget.paused) setHeld(true); }}   // from a headset, the system, a call
          onError={() => setFailed(true)} />}
      </div>
      <div className="px-4 pt-2 pb-5 sm:px-5">
        <div className="flex min-h-11 items-center justify-between gap-3">
          <h3 id="film-title" className="type-title text-base">{tr("The journey of a message")}</h3>
          {!calm && !failed && <div className="-mr-3 flex shrink-0">
            <Button variant="slab" size="touch" className={key} aria-pressed={sound} onClick={() => { if (!sound) { setAsked(true); setHeld(false); } setSound(!sound); }}><Ear size={18} aria-hidden />{tr("Sound")}</Button>
            <Button variant="slab" size="touch" className={cn(key, "w-11 px-0")} aria-label={tr("Pause animation")} aria-pressed={held} onClick={() => { setAsked(true); setHeld(!held); }}><Icon size={18} aria-hidden /></Button>
          </div>}
        </div>
        <ol className="mt-2 grid gap-3 @3xl:grid-cols-4">
          {[tr("You write a message. The small radio beside your phone sends it."), tr("On a roof, a repeater hears it and passes it on."),
            tr("On a hill, another one carries it further."), tr("It arrives. No internet, no phone plan.")].map((text, i) => (
            <li key={i} aria-current={i === at ? "step" : undefined} className={cn("flex gap-3 transition-colors duration-200 @3xl:block", at >= 0 && i !== at && "text-on-slab/65")}>
              <span aria-hidden className="flex items-center gap-3 self-start @3xl:mb-2">
                <i className={cn("grid size-6 place-items-center rounded-full border text-xs font-bold not-italic", i === at ? "border-sun bg-sun text-on-sun" : "border-on-slab/50 forced-colors:text-[CanvasText]")}>{i + 1}</i>
                {i < 3 && <i className="hidden h-px flex-1 bg-on-slab/30 @3xl:block" />}
              </span>
              <span className="pt-0.5">{text}</span>
            </li>
          ))}
        </ol>
      </div>
    </figure>
  );
}
