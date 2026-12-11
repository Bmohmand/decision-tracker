# Fonts

Self-hosted so the dashboard builds and renders offline, with no font service and no npm
dependency. Both are under the SIL Open Font License 1.1, which allows bundling them.

| File | Family | Source |
|---|---|---|
| `inter-latin-wght.woff2` | Inter (variable weight, Latin) | [rsms/inter](https://github.com/rsms/inter), via `@fontsource-variable/inter` 5.3.1 |
| `geist-mono-wght.woff2` | Geist Mono (variable weight) | [vercel/geist-font](https://github.com/vercel/geist-font), via the `geist` npm package 1.10.0 |

Loaded with `next/font/local` in `src/app/layout.tsx`, which preloads them and sets the CSS
variables the theme uses.

Licence texts: `OFL-Inter.txt`, `OFL-GeistMono.txt`.
