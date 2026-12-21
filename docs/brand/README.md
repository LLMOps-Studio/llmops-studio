# Evenbeam brand

This folder has the logo, the icon, the favicon and the colors of Evenbeam.

![Evenbeam brand preview](preview.png)

## Files

| File | Use |
|---|---|
| `evenbeam-logo-dark.svg` | Logo with the word mark. Use it on dark backgrounds. This is the primary logo. |
| `evenbeam-logo.svg` | Logo with the word mark. Use it on light backgrounds. |
| `evenbeam-icon-dark.svg` | Icon only, white body. Use it on dark backgrounds. |
| `evenbeam-icon.svg` | Icon only, ink body. Use it on light backgrounds. |
| `evenbeam-icon-{512,256,64}.png` | PNG icons, ink body. |
| `evenbeam-icon-dark-{512,256,64}.png` | PNG icons, white body. |
| `evenbeam-favicon.svg` | Favicon, 16 × 16. The body is white when the browser uses a dark color scheme. |
| `favicon.ico` | Favicon, 16, 32 and 48 pixels. |
| `social-preview.png` | GitHub social preview, 1280 × 640. |
| `tokens.json`, `tokens.css` | Colors as design tokens. |

The word mark uses Inter Medium. The letters are paths, so the font is not necessary.

## Colors

| Token | Value | Use |
|---|---|---|
| `--eb-white` | `#FFFFFF` | Logo body on dark backgrounds |
| `--eb-ink` | `#1E1B4B` | Logo body on light backgrounds, text |
| `--eb-amber` | `#F59E0B` | Beam, primary actions |
| `--eb-amber-light` | `#FCD34D` | Beam crossing, highlights |
| `--eb-bg-dark` | `#0B1220` | Page background of the dark theme |

## Use the logo in a README

This snippet shows the correct logo for the GitHub color scheme of the reader:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/evenbeam/evenbeam/main/docs/brand/evenbeam-logo-dark.svg">
  <img alt="Evenbeam" src="https://raw.githubusercontent.com/evenbeam/evenbeam/main/docs/brand/evenbeam-logo.svg" height="64">
</picture>
```

## Rules

- Do not change the colors of the logo.
- Do not stretch or turn the logo.
- Keep clear space around the logo. The clear space is at least the height of the beam.
