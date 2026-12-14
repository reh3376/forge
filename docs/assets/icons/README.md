# The Forge icon

The owner's icon for Forge, brought into the repository on 2026-12-13 (FB-507): an anvil with a
signal settling across it. The three SVG files are the owner's own, unchanged; they are one
drawing in three colourings.

| File | For |
|---|---|
| `appicon-forge-light.svg` | a light background: a slate outline and a bronze trace |
| `appicon-forge-dark.svg` | a dark background: a pale outline and a gold trace |
| `appicon-forge-dark-symbolic.svg` | a toolkit that recolours a one-colour icon: both strokes are black |
| `favicon.ico` | the browser-tab icon of the tutorial site: the owner's own renders of the light version at 16, 32 and 48 pixels, in one icon container |

Where they are used:

- the root `README.md`, which shows the light or the dark version by the reader's theme;
- the tutorial site, through `iconPath` in `tutorial.config.json`;
- forge-display's web client, when it is built: every user interface comes from forge-display
  (A-3), and it takes its icon from here.

The tutorial site's icon is one file and cannot follow the reader's theme (FB-508).
