"""Render the orb's states to PNG files, one per state (T4.2).

The plan's acceptance for the orb ends with "screenshots per state attached to the milestone PR".
This is that, and it is also the only thing outside the tests that calls `orb.compose`, which keeps
the renderer reachable rather than an orphan module.

    uv run python scripts/orb_states.py                 # write screenshots/orb-<state>.png
    uv run python scripts/orb_states.py --outdir /tmp   # somewhere else

Each file is the real frame the window would show: same size, same border, same cue. Running this
after a change to `spec.py` or `render.py` is how a human checks the drawing without launching the
app.
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image

from dracula.dracula.orb import compose, spec

# A desktop-grey backdrop. The frame is genuinely transparent - a window with no backdrop cannot
# paint one - but a transparent PNG viewed in a browser shows as white, which makes the 1.5 px white
# border invisible and the screenshot useless as evidence. This flattens for the picture only.
BACKDROP = (32, 32, 36, 255)

# A still time for each state that shows the motion at a legible point rather than at zero.
_SAMPLE_T = {
    "idle": 1.0,
    "listening": 0.2,
    "thinking": 0.35,
    "acting": 0.3,
    "speaking": 0.5,
    "success": 0.35,
    "error": 0.04,
}
# A level for the two states that are driven by sound, so the rings are visible in the picture.
_SAMPLE_LEVEL = {"listening": 0.7, "speaking": 0.6}


def main() -> int:
    parser = argparse.ArgumentParser(description="Render one PNG per orb state.")
    parser.add_argument("--outdir", default="screenshots", help="where to write the images")
    parser.add_argument("--dpi", type=float, default=2.0,
                        help="scale factor; 2.0 gives a 112 px image a person can actually look at")
    args = parser.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    written = 0
    for state in spec.LOOKS:
        data = compose(
            state,
            _SAMPLE_T.get(state, 0.0),
            dpi=args.dpi,
            level=_SAMPLE_LEVEL.get(state, 0.0),
            step=(1, 3) if state == "acting" else None,
        )
        picture = Image.open(io.BytesIO(data)).convert("RGBA")
        flat = Image.new("RGBA", picture.size, BACKDROP)
        flat.alpha_composite(picture)
        path = outdir / f"orb-{state}.png"
        flat.save(path, format="PNG")
        print(f"{state:18} {path.stat().st_size:6d} bytes  {path}")
        written += 1

    print(f"\n{written} states rendered at {args.dpi}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
