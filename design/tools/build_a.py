"""Part A: per-state sprites + animation frames -> ../orb/"""
import math, json
from pathlib import Path
from orb_core import *
OUT = Path(__file__).resolve().parent.parent / "orb"
REP = {"idle": {}, "listening": dict(level=.5, t=1.0), "thinking": dict(t=.9),
       "acting": dict(step=(2, 5), t=.3), "speaking": dict(level=.7, t=.7),
       "awaiting_approval": {}, "handoff": {}, "success": dict(p=.3), "error": {}, "hidden": {}}
for s in STATES:
    m = render(s, **REP[s]); m.save(OUT / "master" / f"{s}@1024.png") if (OUT/"master").mkdir(parents=True, exist_ok=True) is None else None
    export_sizes(m, s, [112, 168, 224, 448], OUT / "png")          # with glow (needs per-pixel alpha)
    f = render(s, with_glow=False, **REP[s])
    export_sizes(f, s, [112, 224], OUT / "flat")                    # no glow (colour-key / legacy path)
fr = OUT / "frames"; fr.mkdir(exist_ok=True)
def save(name, im): im.resize((256, 256), Image.LANCZOS).save(fr / f"{name}.png")
for i in range(8): save(f"idle_{i}", render("idle", t=i * .5))
lv = [0, .15, .3, .5, .7, .85, 1.0, .6]
for i in range(8): save(f"listening_{i}", render("listening", t=i * .25, level=lv[i]))
for i in range(8): save(f"thinking_{i}", render("thinking", t=i * .2))
for i in range(6): save(f"acting_{i}", render("acting", t=.2 + i * .1, step=(i, 5)))
sl = [.1, .5, .9, .6, .3, .8, 1.0, .4]
for i in range(8): save(f"speaking_{i}", render("speaking", t=i * .12, level=sl[i]))
for i in range(6): save(f"success_{i}", render("success", p=i / 5))
sh = [0, -16, 16, -12, 12, -6, 6, 0]
for i in range(8): save(f"error_{i}", render("error", shake=sh[i]))
# appear: scale 0.3 -> 1.06 -> 1.0, alpha 0 -> 1
sc = [.30, .55, .80, 1.0, 1.06, 1.04, 1.01, 1.0]
base = render("idle")
for i in range(8):
    k = sc[i]; n = max(2, int(F * k)); im = base.resize((n, n), Image.LANCZOS)
    cv = Image.new("RGBA", (F, F), (0, 0, 0, 0)); cv.alpha_composite(im, ((F - n) // 2, (F - n) // 2))
    a = cv.getchannel("A").point(lambda v, q=min(1, i / 3): int(v * q)); cv.putalpha(a); save(f"appear_{i}", cv)
render("idle", t=2.0).save(OUT / "master" / "hero_idle@1024.png")
print("A ok", len(list(fr.glob('*.png'))), "frames")
