import { ImageResponse } from "next/og";
import { BRAND_HEX, brandMarkDataUri } from "./_components/brand-mark";

// The swing-tag mark as the PNG that iOS home screens need. Rendered at build time. iOS rounds the
// corners itself and shows transparency as black, so the tag sits on the page's paper colour.
export const size = { width: 180, height: 180 };
export const contentType = "image/png";

export default function AppleIcon() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center", background: BRAND_HEX.paper }}>
        <img src={brandMarkDataUri()} width={136} height={136} alt="" />
      </div>
    ),
    size,
  );
}
