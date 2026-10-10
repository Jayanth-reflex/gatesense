// Rasterize the source SVG to the PNG sizes the manifest references.
// Run once (npm run gen-icons); the PNGs are committed so the build needs no network.
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import sharp from "sharp";

const here = dirname(fileURLToPath(import.meta.url));
const iconsDir = join(here, "..", "public", "icons");
const svg = await readFile(join(iconsDir, "icon.svg"));

for (const size of [192, 512]) {
  const png = await sharp(svg).resize(size, size).png().toBuffer();
  await writeFile(join(iconsDir, `icon-${size}.png`), png);
  console.log(`wrote icon-${size}.png`);
}
