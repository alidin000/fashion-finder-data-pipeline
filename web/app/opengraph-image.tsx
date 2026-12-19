import { ImageResponse } from "next/og";
import { BRAND_HEX, brandMarkDataUri } from "./_components/brand-mark";

// Rendered once at build time. next/og draws text in its bundled Geist Regular, the site's body face:
// it takes only ttf, otf or woff files, and next/font serves the Fraunces headings as woff2.
export const alt = "Fashion Finder: Hungarian fashion, priced in forint. Three example price tags on a rail, the cheapest in coral.";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

// Hex copies of the --art-bg, --art-card, --art-label and --ink-soft tokens.
const ART = { bg: "#e8e9e0", card: "#fbf9f3", label: "#5c6b68", string: "#405163", edge: "#d3d6cb" };

// The hero's rail: Hungarian word, English gloss, example price. The cheapest hangs first, in coral.
const TAGS = [
  { word: "ing", gloss: "shirt", price: "6 990\u00a0Ft", drop: 40, tilt: -3 },
  { word: "farmer", gloss: "jeans", price: "10 990\u00a0Ft", drop: 84, tilt: 2 },
  { word: "kabát", gloss: "coat", price: "29 990\u00a0Ft", drop: 60, tilt: -1.5 },
];
const TAG_W = 128;
const TAG_H = 228;

// The swing-tag outline with its punched hole, the same cut corners as the hero tags.
function tagShape(fill: string) {
  const stroke = fill === BRAND_HEX.coral ? fill : ART.edge;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${TAG_W} ${TAG_H}"><path fill="${fill}" stroke="${stroke}" stroke-width="1.5" fill-rule="evenodd" d="M31 1H97L127 27V227H1V27ZM64 10A6 6 0 1 0 64 22A6 6 0 1 0 64 10Z"/></svg>`;
  return `data:image/svg+xml;base64,${Buffer.from(svg).toString("base64")}`;
}

export default function OpengraphImage() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "space-between", padding: "64px 72px", background: BRAND_HEX.paper, color: BRAND_HEX.ink }}>
        <div style={{ display: "flex", flexDirection: "column", justifyContent: "space-between", height: "100%", width: 600 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 20 }}>
            <img src={brandMarkDataUri()} width={76} height={76} alt="" />
            <div style={{ fontSize: 28, letterSpacing: 4 }}>FASHION FINDER</div>
          </div>
          <div style={{ display: "flex", flexDirection: "column" }}>
            <div style={{ fontSize: 84, lineHeight: 1.04, letterSpacing: -3 }}>Fashion, priced</div>
            <div style={{ fontSize: 84, lineHeight: 1.04, letterSpacing: -3, color: BRAND_HEX.coralDeep }}>in forint.</div>
            <div style={{ fontSize: 26, lineHeight: 1.35, color: BRAND_HEX.muted, marginTop: 32, maxWidth: 560 }}>Describe the piece and your budget, in English or Hungarian, then compare the offers.</div>
          </div>
        </div>
        <div style={{ position: "relative", display: "flex", width: 452, height: "100%", borderRadius: 28, background: ART.bg }}>
          <div style={{ position: "absolute", left: 36, right: 36, top: 48, height: 8, borderRadius: 8, background: ART.string }} />
          <div style={{ position: "absolute", left: 0, right: 0, top: 52, display: "flex", justifyContent: "center", gap: 14 }}>
            {TAGS.map((tag, index) => {
              const cheapest = index === 0;
              return (
                <div key={tag.word} style={{ position: "relative", display: "flex", width: TAG_W, height: TAG_H + tag.drop, transform: `rotate(${tag.tilt}deg)`, transformOrigin: "50% 0" }}>
                  <div style={{ position: "absolute", left: TAG_W / 2 - 1, top: 0, width: 2, height: tag.drop + 16, background: ART.string }} />
                  <img src={tagShape(cheapest ? BRAND_HEX.coral : ART.card)} width={TAG_W} height={TAG_H} alt="" style={{ position: "absolute", left: 0, top: tag.drop }} />
                  <div style={{ position: "absolute", left: 0, right: 0, top: tag.drop + 44, display: "flex", flexDirection: "column", padding: "0 12px" }}>
                    <div style={{ fontSize: 32, lineHeight: 1.1 }}>{tag.word}</div>
                    <div style={{ fontSize: 14, letterSpacing: 2, marginTop: 4, color: cheapest ? BRAND_HEX.ink : ART.label }}>{tag.gloss.toUpperCase()}</div>
                    <div style={{ fontSize: 21, marginTop: 92 }}>{tag.price}</div>
                  </div>
                </div>
              );
            })}
          </div>
          <div style={{ position: "absolute", left: 36, bottom: 32, fontSize: 16, letterSpacing: 2, color: ART.label }}>EXAMPLE · CHEAPEST FIRST</div>
        </div>
      </div>
    ),
    size,
  );
}
