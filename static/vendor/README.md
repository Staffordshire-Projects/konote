# Vendored front-end libraries

These files are served by KoNote itself instead of a public CDN, so a
compromised CDN cannot inject code into pages that show client data. The
Content Security Policy only allows scripts from KoNote's own origin.

| File | Package | Source |
| --- | --- | --- |
| `htmx-2.0.4.min.js` | htmx.org 2.0.4 | npm `htmx.org@2.0.4` `dist/htmx.min.js` |
| `chart-4.4.7.umd.min.js` | chart.js 4.4.7 | npm `chart.js@4.4.7` `dist/chart.umd.js` (source map comment removed) |
| `pico-2.1.1.min.css` | @picocss/pico 2.1.1 | npm `@picocss/pico@2.1.1` `css/pico.min.css` |

To upgrade, download the new version from npm, check its release notes,
replace the file (keep the version in the name) and update the templates.
