# Third-party notices

## Runtime

The shipped designer and demo have no third-party JavaScript runtime dependencies.

## Fonts

Inter and JetBrains Mono are redistributed under the SIL Open Font License, Version 1.1.

- Files: `demo/fonts/inter-latin-opsz-normal.woff2`, `demo/fonts/jetbrains-mono-latin-wght-normal.woff2`
- License text: `demo/fonts/LICENSE.txt`
- Upstream packages (build-time reference only): `@fontsource-variable/inter`, `@fontsource-variable/jetbrains-mono`

## Social marks

LinkedIn, X, GitHub, Facebook, Instagram, YouTube, TikTok, Threads, Bluesky, and Mastodon icons are rasterized from Simple Icons 13.21.0. The SVG paths are unmodified. Simple Icons is released under CC0 1.0.

- Source: https://github.com/simple-icons/simple-icons
- Untiled glyph sources: `scripts/social-glyphs/brand/*.png`
- Brand set used in signatures: `demo/assets/social/brand/*.png` (glyphs baked onto a white rounded tile via `scripts/raster-brand-tiles.py` for Outlook dark-mode contrast)
- Other variants: `demo/assets/social/mono/**/*.png`, `demo/assets/social/white/*.png`
- License: CC0 1.0 Universal

The marks remain trademarks of their owners. Simple Icons 13.21.0 is the last release in that series that still includes the LinkedIn mark.

The website globe icon is original to this repository.

## Build tools

These packages are development dependencies only. They are not bundled into the demo except as compiled output of this repository's own TypeScript.

| Package | License |
|---|---|
| typescript | Apache-2.0 |
| esbuild | MIT |
| playwright | Apache-2.0 |

## Sample photography

Demo headshots and banners are cropped from Pexels photographs. See [CREDITS.md](CREDITS.md) for photographers, source pages, and the Pexels License.

## Template logos

Fictional company marks in `demo/assets/logos/` are original SVGs created for this repository. Logoipsum was not bundled.

## Contact glyphs

Email, phone, mobile, and website icons in `demo/assets/contact/` are original to this repository.

## SignOps mark

`demo/assets/logo.svg` is the SignOps logo from the SignOps project.
