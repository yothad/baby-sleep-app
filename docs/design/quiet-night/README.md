# "Quiet night": the reference screens

The design Yotam chose in the design session of 17 Dec 2026, for the redesign in
[PRD 0002](../../prd/0002-306-quiet-night-redesign.md) (#306). These files are the target the
slices are built and reviewed against.

- `screens/<Name>.png`: each screen at 390 px wide (a phone). Look at these first.
- `html/<Name>.html`: the same screen as plain HTML with inline styles: open it in a browser, or
  read it for the exact sizes, spacing and colours. It is a drawing, not app code: don't copy its
  markup into the app, and keep the app's own element ids (the tests use them).

All names, emails and numbers are the synthetic QA family ("Full Baby", `qa.parent1@example.com`).
No real family data.

## Colours (day)

| Role | Value | CSS variable today |
|---|---|---|
| Page background | `#0b0a0f` (while asleep: `#07060a`) | `--bg` |
| Raised surface (sheets, fields) | `#14131a` | `--surface` |
| Second raised surface (a sheet over the page, the chosen side of a switch); not in the drawings, added in #308 | `#1d1b25` | `--surface-2` |
| Text | `#e9e6ee` | `--text` |
| Secondary text | `#9d99a8` | `--muted` |
| Hairlines, empty bar track | `#26242e` | `--line` |
| Outline of a button drawn as an outline only (ghost buttons, chips, the week arrows, the language button); 3:1 or more on the page, a surface and a sheet; added in #324 (night mode: `#8e5a48`) | `#6c6978` | `--outline` |
| Action: the big button, selected chips, the active tab, the "Awake" label, **nap bars** | `#a999ee` (violet) | `--accent` |
| Text on a violet button | `#140d30` | `--on-accent` |
| **Night bars** in the log and charts; darker than the drawings' `#878491` so nights and naps differ in brightness too, 2.2:1 (#324) | `#6b6875` (grey) | `--chart-night` |
| **Nap bars** in the log and charts (the action violet) | `#a999ee` | `--chart-naps` |
| The "Asleep" label | `#bcb8c8` | new |
| Warnings and destructive actions ("access ended", Delete) | `#e58f7d` | `--danger` |

Night mode (PR #305) keeps its own red-and-amber values: `Night-Home`, `Night-Asleep`, `Night-Log`.

## Type

Light, large numbers: the state duration is 84 px, weight 300. Body text 15-16 px, secondary 13-14 px.
The drawings use the Rubik font; the app keeps the system font (no font download, works offline).

## Shapes

- The big button: 112 px tall, 28 px corners, full width. **Filled** violet = "Start sleep" (baby awake);
  **outlined** violet on black = "Wake up" (baby asleep).
- Other buttons and fields: 44-56 px tall (never under 44 px), 14-18 px corners, 1 px hairline border.
- Lists are rows divided by hairlines, not cards.
- Icons are thin line drawings (inline SVG, `currentColor`); no emoji.
- Bars: one row per sleep day on a 07:00-to-07:00 scale, 6-12 px tall.

## Screens

| File | Screen |
|---|---|
| `Home`, `Asleep`, `Woke`, `Empty`, `Offline`, `Hebrew` | Today: awake, asleep, just woke up, first day, offline, Hebrew |
| `Earlier`, `Add`, `Bulk` | Sheets: fell asleep earlier, add or edit a sleep, add several |
| `Log`, `Sleep`, `Notes` | Log with week bars, one sleep with comments, notes |
| `Trends`, `Weekly`, `Ask` | Trends, weekly summary, the sleep assistant |
| `Menu`, `Family`, `Invite`, `Account` | More, family, invite someone, account |
| `Consultant`, `AddFamily` | Consultant home, consultant adds a family |
| `SignIn`, `SignUp`, `Invited`, `AddBaby` | Start screens |
| `Night-Home`, `Night-Asleep`, `Night-Log` | Night mode |

Known gaps in the drawings: `Hebrew` shows the earlier Today layout (no Today / Yesterday bars);
`Family` and `Account` use Rubik. Where a drawing and the PRD disagree, the PRD wins.
