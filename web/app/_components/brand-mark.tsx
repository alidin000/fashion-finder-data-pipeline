// The Fashion Finder mark: a swing tag, the price tag on a garment, with a punched hole and the
// FF monogram. Drawn on a 32-unit grid. app/icon.svg draws the same shapes; keep the two in step.

// The tag with its hole: the circle is a second subpath, cut out by the even-odd rule.
const TAG = "M10 1.5H22L29.5 9V27.5A3 3 0 0 1 26.5 30.5H5.5A3 3 0 0 1 2.5 27.5V9ZM16 4.75A2.25 2.25 0 1 0 16 9.25A2.25 2.25 0 1 0 16 4.75Z";
const LEFT_F = "M7 12H15V15H10V18H14V21H10V27H7Z";
const RIGHT_F = "M17 12H25V15H20V18H24V21H20V27H17Z";

// Hex copies of the --ink, --on-ink and --coral tokens, for images rendered outside the stylesheet.
export const BRAND_HEX = { ink: "#152840", paper: "#f8f6f1", white: "#ffffff", coral: "#ef765f", coralDeep: "#a85343", muted: "#586776" } as const;

// Decorative: the brand name always sits beside it as text.
export function BrandMark({ size = 40, className }: { size?: number; className?: string }) {
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <path d={TAG} fill="var(--ink)" fillRule="evenodd" />
      <path d={LEFT_F} fill="var(--on-ink)" />
      <path d={RIGHT_F} fill="var(--coral)" />
    </svg>
  );
}

// The same mark as an SVG data URI with fixed colours, for next/og images.
export function brandMarkDataUri() {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path d="${TAG}" fill="${BRAND_HEX.ink}" fill-rule="evenodd"/><path d="${LEFT_F}" fill="${BRAND_HEX.white}"/><path d="${RIGHT_F}" fill="${BRAND_HEX.coral}"/></svg>`;
  return `data:image/svg+xml;base64,${Buffer.from(svg).toString("base64")}`;
}
