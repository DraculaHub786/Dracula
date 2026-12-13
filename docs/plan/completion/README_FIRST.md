# Dracula completion pack

| File / folder | What it is |
|---|---|
| `01_AUDIT_REPORT.md` | Flaws, outdated methods, concrete bugs (all labelled VERIFIED / STATIC / LEDGER), and what remains |
| `02_IMPLEMENTATION_PLAN.md` | Phased, agent-executable plan to finish the project (no timeline) |
| `03_ORB_DESIGN_GUIDE.md` | Orb/brand design system and how to use the assets |
| `design/` | PNG assets (sprites, frames, cards, icons, tray, logos, review sheets) + generator scripts |
| `Dracula/` | Fresh clone of the repo at `15d84c8`, unmodified (includes `.git`) |

## Give this to your coding agent
> Work in `Dracula/`. First read `Dracula/AGENTS.md`, `01_AUDIT_REPORT.md`, then execute `02_IMPLEMENTATION_PLAN.md` phase by phase, starting at C0. Copy `design/` into `Dracula/assets/design/` when you reach phase C4. Obey the operating rules at the top of the plan; report each result as passed / failed / unavailable / blocked; do not advance past a gate until it passes.

## Start here visually
Open `design/sheets/01_orb_state_sheet.png`, then `02`, `04`, `05`.

## Honest limits
Audit was done on Linux without a display, microphone, or a real Windows machine. Anything about Windows rendering, live Chrome, real speech and installers is marked unverified and needs a human.
