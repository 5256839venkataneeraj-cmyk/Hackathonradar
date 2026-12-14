---
name: "Hackathon Radar Design System"
description: "Airy, green-and-white utility design system for Hackathon Radar, built for college students scanning hackathons and tech events."
---

## Overview

Hackathon Radar is a calm, transparent, read-only discovery tool for college students looking for hackathons and tech events they are actually eligible to join. The visual language is modern, clean, and airy—pairing crisp `#FFFFFF` canvas space with soft mint `#F0FDF4` surfaces, `#DCFCE7` hairline borders, deep forest `#14532D` headings, and `#15803D` primary actions. Red and amber are strictly reserved for warning, closed, or failed states so that eligibility and link verification read at a glance.

## Colors

The palette preserves the exact green-and-white surface hierarchy and introduces semantic warning and error roles strictly for status communication.

- **Background (`surface`):** `#FFFFFF` for the main page canvas and primary reading areas.
- **Mint Surface (`surface-mint`):** `#F0FDF4` for cards, search panels, and grouped status containers.
- **Border (`border-mint`):** `#DCFCE7` for subtle 1px card and input outlines.
- **Primary (`primary`):** `#15803D` with `#FFFFFF` (`on-primary`) text for primary buttons and active filter selections.
- **Heading (`heading`):** `#14532D` for section titles, event names, and high-contrast green labels.
- **Body Text (`on-surface`):** `#1F2937` for primary body copy and field values, paired with `#4B5563` (`on-surface-muted`) for field labels and metadata.
- **Light Accent (`accent`):** `#86EFAC` with `#14532D` (`on-accent`) text for active highlights, verified badges, and subtle progress indicators.
- **Warning & Error (`warning`, `error`):** Amber and red tones used exclusively for `Likely eligible`, `Unclear`, `Not eligible`, `Closed`, `Cancelled`, `Unverified`, and failed source states.

```yaml
colors:
  primary: "#15803D"
  on-primary: "#FFFFFF"
  primary-hover: "#166534"
  heading: "#14532D"
  accent: "#86EFAC"
  on-accent: "#14532D"
  surface: "#FFFFFF"
  on-surface: "#1F2937"
  on-surface-muted: "#4B5563"
  surface-mint: "#F0FDF4"
  on-surface-mint: "#14532D"
  surface-mint-deep: "#DCFCE7"
  border-mint: "#DCFCE7"
  border-strong: "#86EFAC"
  warning: "#904D00"
  on-warning: "#FFFFFF"
  warning-container: "#FFEDE3"
  on-warning-container: "#6E3900"
  error: "#BF0715"
  on-error: "#FFFFFF"
  error-container: "#FFEDEA"
  on-error-container: "#93000B"
```

## Typography

Headings use **Space Grotesk** for geometric clarity and technical precision; body copy, form controls, and dense event metadata use **Inter** for effortless legibility on desktop and mobile.

```yaml
typography:
  display-lg:
    fontFamily: "Space Grotesk"
    fontSize: 48px
    fontWeight: 700
    lineHeight: 56px
    letterSpacing: -0.5px
  display-lg-mobile:
    fontFamily: "Space Grotesk"
    fontSize: 32px
    fontWeight: 700
    lineHeight: 38px
    letterSpacing: -0.25px
  headline-lg:
    fontFamily: "Space Grotesk"
    fontSize: 32px
    fontWeight: 700
    lineHeight: 40px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Space Grotesk"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 32px
    letterSpacing: -0.2px
  headline-sm:
    fontFamily: "Space Grotesk"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: 0px
  title-md:
    fontFamily: "Space Grotesk"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: 0px
  body-lg:
    fontFamily: "Inter"
    fontSize: 18px
    fontWeight: 400
    lineHeight: 28px
    letterSpacing: 0px
  body-md:
    fontFamily: "Inter"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 24px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Inter"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  label-md:
    fontFamily: "Inter"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  label-sm:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0.2px
```

## Layout & Spacing

Desktop-first responsive layout anchored to a centered `1200px` max-width container (`page-margin: 24px` on mobile/tablet, `32px` on desktop). Sections stack vertically with generous breathing room (`section: 64px` on desktop) and use CSS Grid for the 2-column hero, multi-column search form, and responsive event card grid (1 column mobile, 2 columns tablet/desktop). All spacing follows a 4px/8px base step.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 64px
  page-margin: 24px
```

## Elevation & Depth

Surfaces rely on crisp `1px` `#DCFCE7` borders and tonal separation (`#FFFFFF` canvas vs. `#F0FDF4` mint containers) paired with soft, diffused ambient shadows (`0 4px 20px -2px rgba(20, 83, 45, 0.06)`) on cards and interactive panels. No heavy drop shadows or harsh dark outlines.

## Shapes

Rounded, approachable geometry across all containers: `16px` (`lg`) for cards and the 3D canvas placeholder, `12px` (`md`) for form panels and status rows, `8px` (`DEFAULT`) for inputs and buttons, and `9999px` (`full`) for interest chips and eligibility badges.

```yaml
rounded:
  sm: 4px
  DEFAULT: 8px
  md: 12px
  lg: 16px
  xl: 24px
  full: 9999px
```

## Motion & Micro-interaction

Interactions are crisp and immediate. Hover and focus transitions on buttons, chips, and cards settle in `150ms` using `ease-out`, animating only `transform`, `opacity`, and color properties.

```yaml
motion:
  state-change:
    duration: 150ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 240ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

- **Tone:** Direct, factual, and student-friendly. No marketing hype or filler.
- **Capitalisation:** Sentence case for headings, form labels, and buttons (except proper nouns like `Hackathon Radar`, `VIT`, `TinyFish`, `CSV`, `JSON`).
- **Missing Values & Placeholders:** Never invent sample event names, dates, prizes, statistics, or logos. Use explicit field labels as placeholders and `"Not stated"` for missing values.
- **Transparency:** Always surface eligibility reasoning, original wording quotes, link verification status, and failed source reasons plainly.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Chip** → `@components/chip.html` — `chip-action`, `chip-input`, `chip-with-icon`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
