// Merle's face: the black tile of the Chirp logo, cut on its 45° diagonal. The bird is black on the brand's yellow, its
// eye ring and beak are yellow on black. One drawing, posed for five calm states; the words beside it always say the
// same (DESIGN.md, « Merle »).
export type Mood = "idle" | "thinking" | "answering" | "human" | "off";

const EYE = "26.5 31", POSE: Partial<Record<Mood, string>> = { thinking: `rotate(-24 ${EYE})`, human: "translate(-3 -5)", off: `rotate(42 ${EYE})` };

export function MerleMark({ mood = "idle", size = 32, className }: { mood?: Mood; size?: number; className?: string }) {
  const human = mood === "human", off = mood === "off", ink = off ? "#76818a" : "#fdda24";
  return (
    <svg data-mood={mood} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" className={`merle shrink-0 ${className || ""}`}>
      <rect width="64" height="64" rx="14" />
      <path fill={off ? "#3d464c" : ink} d={human ? "M50 4c.9 0 1.8.1 2.6.4L38.4 18.6C35.9 13.2 30.7 9.5 24 9.5 14.5 9.5 7.5 17.5 7.5 29c0 8.5-1.1 15.8-3.4 22.3L4 50V14C4 8.5 8.5 4 14 4Z"
        : "M50 4c.9 0 1.8.1 2.6.4L38.1 18.9C35.3 16.2 31.5 14.5 27 14.5 17.5 14.5 10.5 22.5 10.5 34c0 4.9-.4 9.5-1.1 13.6l-5 5C4.1 51.8 4 50.9 4 50V14C4 8.5 8.5 4 14 4Z"} />
      <g transform={POSE[mood]}>
        <g className="merle-head" fill={ink}>
          {human || off ? <path d="M20.5 29c2 4 9 4 11 0" fill="none" stroke={ink} strokeWidth="3.8" strokeLinecap="round" />
            : <circle cx="26.5" cy="29.5" r="6" fill="none" stroke={ink} strokeWidth="4" strokeDasharray={mood === "thinking" ? "28.3 9.4" : undefined} strokeDashoffset="-1.6" />}
          <path className="merle-upper" d="M40.5 25.5a.8.8 0 0 1 .9-.9c6.7.4 13 2.5 17.5 5.5.7.4.4 1.3-.4 1.3H41.6a.8.8 0 0 1-.8-.8Z" />
          <path className="merle-lower" d="M40.7 33.9a.8.8 0 0 1 .8-.7h12.7c.8 0 1.1 1 .4 1.4-3.8 1.8-8.3 2.9-13.6 3.2a.8.8 0 0 1-.8-1Z" />
        </g>
      </g>
      {human && <><circle cx="48" cy="48" r="16" /><circle cx="48" cy="48" r="13" fill={ink} /><circle cx="48" cy="43.5" r="4" /><path d="M40.5 55a7.5 6 0 0 1 15 0Z" /></>}
    </svg>
  );
}
