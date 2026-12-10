# Fonts

Self-hosted so the dashboard builds and renders offline, with no font service and no npm
dependency. Both are under the SIL Open Font License 1.1, which allows bundling them.

| File | Family | Source |
|---|---|---|
| `schibsted-grotesk-latin-wght.woff2` | Schibsted Grotesk (variable weight, Latin) | [Google Fonts](https://fonts.google.com/specimen/Schibsted+Grotesk), via `@fontsource-variable/schibsted-grotesk` 5.3.1 |
| `ibm-plex-mono-latin-400.woff2`, `-500.woff2` | IBM Plex Mono (Latin) | [Google Fonts](https://fonts.google.com/specimen/IBM+Plex+Mono), via `@fontsource/ibm-plex-mono` 5.3.2 |

Loaded with `next/font/local` in `src/app/layout.tsx`, which preloads them and sets the CSS variables the theme uses.

Licence texts: `OFL-schibsted-grotesk.txt`, `OFL-ibm-plex-mono.txt`.
