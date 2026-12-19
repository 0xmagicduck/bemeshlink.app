// The chirp mark (a LoRa symbol: a rising diagonal that wraps at the top of the band) and the frame
// under the name, a real LoRa frame: preamble, sync, then the bytes of the name. The one decoration.
export function ChirpMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
      <rect width="64" height="64" rx="14" fill="#000" />
      <clipPath id="chirp-clip"><rect x="13" y="13" width="38" height="38" /></clipPath>
      <path clipPath="url(#chirp-clip)" d="M7 42 39 10M29 58 61 26" fill="none" stroke="#fdda24" strokeWidth="8" />
    </svg>
  );
}

export function ChirpFrame({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 200 16" preserveAspectRatio="none" aria-hidden="true">
      <path fill="none" stroke="currentColor" strokeWidth="1.4" vectorEffect="non-scaling-stroke"
        d="M0 16L10 0M10 16L20 0M20 16L30 0M30 16L40 0M40 16L50 0M50 16L60 0M60 16L70 0M70 16L80 0M80 0L90 16M90 0L100 16M100 11.88L107.42 0M107.42 16L110 11.88M110 9.69L116.05 0M116.05 16L120 9.69M120 11.19L126.99 0M126.99 16L130 11.19M130 9.69L136.05 0M136.05 16L140 9.69M140 8.81L145.51 0M145.51 16L150 8.81M150 9.50L155.94 0M155.94 16L160 9.50M160 11.25L167.03 0M167.03 16L170 11.25M170 9.44L175.90 0M175.90 16L180 9.44M180 9.12L185.70 0M185.70 16L190 9.12M190 9.31L195.82 0M195.82 16L200 9.31" />
    </svg>
  );
}
