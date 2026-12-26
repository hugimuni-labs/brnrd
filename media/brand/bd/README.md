# bd mark — final source

Arseni's settled mark (2026-12-17): the letters **b** and **d** overlapped and XOR-ed, with the blue, pink and amber chromatic split. One geometry in [`src/frontend/src/lib/bdMarkGeometry.ts`](../../../src/frontend/src/lib/bdMarkGeometry.ts); these SVGs are the source cuts, and every PNG below comes from the same bench code path.

## Final settings

`https://brnrd.dev/bd-bench?overlap=46&construction=sans&weight=45&xh=0.8&asc=0.44&bowl=0.62&corner=0.61&ca=1&cd=15.5&cang=117&cr=4a6cf0&cg=ed719e&cb=ffaa00&scan=0.08&blur=0.08&fg=f5f5f5&bg=fffdf5`

- Geometry: overlap 46, sans, weight 45, x-height 0.8, ascender 0.44, bowl 0.62, corner 0.61, XOR.
- Chromatic aberration: on, distance 15.5, angle 117°, channels `#4a6cf0` / `#ed719e` / `#ffaa00`, auto blend (multiply on the cream ground).
- Effects: scan 0.08, blur 0.08; ground `#fffdf5`; ink `#f5f5f5`.

## Files

- [`bd-mark.svg`](bd-mark.svg) — the final aberrated mark, 474×512 fit frame on the cream ground `#fffdf5` .
- [`bd-mark-dark.svg`](bd-mark-dark.svg) — the same mark on the dark ground `#0c0906`, where auto blend screens the channels.
- [`bd-mark-flat.svg`](bd-mark-flat.svg) — one-colour black flat mark on transparent, for masks, tinted icons and print. Not a favicon.
- [`bd-readme-icon.png`](bd-readme-icon.png) — 384×384, the app icon (`src/frontend/static/bd-app-icon-1024.png`) scaled down with rounded corners on transparent; the repository README's header, shown at 112 px in both colour schemes. The README does not use the SVGs: Safari on iPhone rasterises their blur filter at low resolution and the mark comes out smeared.
- [`bd-social-preview.png`](bd-social-preview.png) — 1280×640 GitHub social preview: mark, word `brnrd`, line "Local agents go brr. From anywhere." GitHub applies it by hand in Settings.

Site icons live where the site serves them, in [`src/frontend/static/`](../../../src/frontend/static/) and [`docs/public/`](../../../docs/public/):

| file | size | frame | blur rendered |
| --- | --- | --- | --- |
| `bd-app-icon-1024.png` | 1024×1024 | square | 2.87 px (`blur=0.08` at 1024) |
| `bd-favicon-32.png` | 32×32 | square | 0.20 px (`blur=0.08` floored at 0.2; raw 0.09) |
| `bd-favicon-16.png` | 16×16 | square | off |
| `bd-apple-touch-180.png` | 180×180 | square | 0.50 px |
| `bd-mark-header.png` | 59×64 | fit | 0.20 px |
| `bd-mark-header-dark.png` | 59×64 | fit | 0.20 px |

`bd-mark-header.png` is the light cut (cream ground `#fffdf5`); `bd-mark-header-dark.png` is the same bench render on the dark ground `#0c0906` with screen blending. The Landing nav on brnrd.dev uses the dark cut beside the `brnrd` wordmark, and the docs Starlight header uses the light cut in light mode and the dark cut in dark mode.

Rendered blur is `stdDeviation = max(0.2, blur × height × 0.035)` px. At `blur=0.08`: 32 and 64 px already sit on the 0.20 px floor; 0.08 crosses 1 px above 357 px height (1.43 px at 512, 2.87 px at 1024).

The iOS app icon is not wired here (#3211 is not merged); `src/frontend/static/bd-app-icon-1024.png` is the file ios-signing takes after this lands.
