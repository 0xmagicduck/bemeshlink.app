// Merle's face: the black tile of the Chirp logo is a blackbird's head, its eye ring and beak are flats of the
// brand's yellow. Five calm states; the words beside it always say the same (DESIGN.md, « Merle »).
export type Mood = "idle" | "thinking" | "answering" | "human" | "off";

export function MerleMark({ mood = "idle", size = 32, className }: { mood?: Mood; size?: number; className?: string }) {
  const shut = mood === "human" || mood === "off", ink = mood === "off" ? "#76818a" : "#fdda24";
  return (
    <svg data-mood={mood} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" className={`merle shrink-0 ${className || ""}`}>
      <rect width="64" height="64" rx="14" fill="#000" />
      <g transform={mood === "human" ? "translate(-9 -12)" : "translate(-13 -6) scale(1.18)"}>
      {shut ? <path d="M17 26h16" stroke={ink} strokeWidth="4" strokeLinecap="round" /> : (
        <>
          <circle className="merle-ring" cx="25" cy="25" r="7" fill="none" stroke={ink} strokeWidth="4" strokeDasharray={mood === "thinking" ? "33 11" : undefined} />
          <circle cx={mood === "thinking" ? 27 : 25} cy={mood === "thinking" ? 23 : 25} r="2.5" fill="#f3f5f5" />
        </>
      )}
      <path className="merle-upper" d="M33 37 43 27 60 37Z" fill={ink} />
      <path className="merle-lower" d="M33 41 55 41 40 47.5Z" fill={ink} />
      </g>
      {mood === "human" && (
        <g>
          <circle cx="48" cy="48" r="13" fill="#fdda24" />
          <circle cx="48" cy="43.5" r="4" /><path d="M40.5 55a7.5 6 0 0 1 15 0Z" />
        </g>
      )}
    </svg>
  );
}
