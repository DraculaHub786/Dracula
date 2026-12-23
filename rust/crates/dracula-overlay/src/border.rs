//! Shooting-star border geometry & Z-order rules (port of `core/orb/border.py`).

use dracula_core::kernels::render_border_strip_bgra;

pub type Rect = (i32, i32, i32, i32); // left, top, right, bottom

pub const BORDER_BASE_PX: i32 = 24;
pub const BORDER_TURN_S: f32 = 3.0;
pub const BORDER_FPS: u32 = 60;
pub const BORDER_LINGER_S: f32 = 4.0;

pub const LAUNCH_BORDER_TOOLS: &[&str] = &[
    "apps_open",
    "browser_launch_profile",
    "web_open",
    "youtube_play_query",
    "terminal_run",
];

pub fn should_outline_tool(tool_name: &str) -> bool {
    LAUNCH_BORDER_TOOLS.contains(&tool_name)
        || matches!(tool_name, "window_focus" | "ui_click" | "ui_type")
        || tool_name.starts_with("browser_")
}

/// Top, bottom, left, right non-overlapping border strip rectangles.
pub fn strip_rects(rect: Rect, thickness: i32, inside: bool) -> [Rect; 4] {
    let (left, top, right, bottom) = rect;
    if inside {
        let max_w = ((right - left) / 2).max(1);
        let max_h = ((bottom - top) / 2).max(1);
        let t = thickness.max(1).min(max_w).min(max_h);
        [
            (left, top, right, top + t),
            (left, bottom - t, right, bottom),
            (left, top + t, left + t, bottom - t),
            (right - t, top + t, right, bottom - t),
        ]
    } else {
        let t = thickness.max(1);
        [
            (left - t, top - t, right + t, top),
            (left - t, bottom, right + t, bottom + t),
            (left - t, top, left, bottom),
            (right, top, right + t, bottom),
        ]
    }
}

/// Precomputed per-pixel shooting-star field for one border strip.
#[derive(Debug, Clone)]
pub struct StripField {
    pub rect: Rect,
    pub along: Vec<f32>,
    pub dist: Vec<f32>,
    pub noise: Vec<f32>,
    pub fade: Vec<f32>,
    pub perim: f32,
    pub thickness: f32,
}

impl StripField {
    pub fn width(&self) -> usize {
        (self.rect.2 - self.rect.0).max(0) as usize
    }

    pub fn height(&self) -> usize {
        (self.rect.3 - self.rect.1).max(0) as usize
    }

    pub fn render_bgra(&self, phase: f32) -> Option<Vec<u8>> {
        render_border_strip_bgra(
            &self.along,
            &self.dist,
            &self.noise,
            &self.fade,
            self.perim,
            self.thickness,
            phase,
        )
    }
}

pub fn build_strip_fields(rect: Rect, thickness: i32, inside: bool) -> [StripField; 4] {
    let t = thickness.max(1) as f32;
    let r = (t * 0.8).max(2.0);
    let offset = t * if inside { -0.3 } else { 0.3 };
    let (left, top, right, bottom) = (rect.0 as f32, rect.1 as f32, rect.2 as f32, rect.3 as f32);
    let (ol, ot, or, ob) = (left - offset, top - offset, right + offset, bottom + offset);
    let w = (or - ol - 2.0 * r).max(1.0);
    let h = (ob - ot - 2.0 * r).max(1.0);
    let arc = r * core::f32::consts::FRAC_PI_2;
    let perim = 2.0 * w + 2.0 * h + 4.0 * arc;

    let rects = strip_rects(rect, thickness, inside);
    rects.map(|strip| {
        let sw = (strip.2 - strip.0).max(1) as usize;
        let sh = (strip.3 - strip.1).max(1) as usize;
        let n = sw * sh;
        let mut along = Vec::with_capacity(n);
        let mut dist = Vec::with_capacity(n);
        let mut noise = Vec::with_capacity(n);
        let mut fade = Vec::with_capacity(n);
        for py in 0..sh {
            let y = strip.1 as f32 + py as f32 + 0.5;
            for px in 0..sw {
                let x = strip.0 as f32 + px as f32 + 0.5;
                let cx = x.clamp(ol + r, or - r);
                let cy = y.clamp(ot + r, ob - r);
                let dx = x - cx;
                let dy = y - cy;
                let (a, d) = if dx != 0.0 && dy != 0.0 {
                    let ang = dy.atan2(dx);
                    let (start, a0) = match (dx > 0.0, dy > 0.0) {
                        (true, false) => (w, -core::f32::consts::FRAC_PI_2),
                        (true, true) => (w + h + arc, 0.0),
                        (false, true) => (2.0 * w + h + 2.0 * arc, core::f32::consts::FRAC_PI_2),
                        (false, false) => (2.0 * w + 2.0 * h + 3.0 * arc, -core::f32::consts::PI),
                    };
                    (
                        start + r * (ang - a0).rem_euclid(core::f32::consts::TAU),
                        (dx.hypot(dy) - r).abs(),
                    )
                } else {
                    let g_top = (y - ot).abs();
                    let g_right = (x - or).abs();
                    let g_bottom = (y - ob).abs();
                    let g_left = (x - ol).abs();
                    let min_g = g_top.min(g_right).min(g_bottom).min(g_left);
                    let al = if min_g == g_top {
                        cx - ol - r
                    } else if min_g == g_right {
                        w + arc + (cy - ot - r)
                    } else if min_g == g_bottom {
                        w + h + 2.0 * arc + (or - r - cx)
                    } else {
                        2.0 * w + h + 3.0 * arc + (ob - r - cy)
                    };
                    (al, min_g)
                };
                let depth = if inside {
                    (x - left).min(right - x).min(y - top).min(bottom - y)
                } else {
                    let clx = x.clamp(left, right);
                    let cly = y.clamp(top, bottom);
                    (x - clx).hypot(y - cly)
                };
                let f = ((t - depth) / (0.45 * t)).clamp(0.0, 1.0);
                let seed = (((x - left) * 12.9898 + (y - top) * 78.233).sin() * 43758.5453)
                    .rem_euclid(1.0);
                along.push(a);
                dist.push(d);
                noise.push(seed);
                fade.push(f);
            }
        }
        StripField {
            rect: strip,
            along,
            dist,
            noise,
            fade,
            perim,
            thickness: t,
        }
    })
}

/// Z-order rule: border attaches behind the tracked target window (not globally topmost)
/// so switching to another window never leaves Dracula's border painted over unrelated apps.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BorderZOrder {
    /// Place immediately behind `hwnd_prev` (or `HWND_TOP` if target is already top of stack).
    InsertAfter { hwnd_insert_after: isize },
    /// Target is hidden/minimized/cloaked — hide all border strips.
    Hide,
}

pub fn border_zorder_for_target(target_visible: bool, hwnd_prev: Option<isize>) -> BorderZOrder {
    if !target_visible {
        return BorderZOrder::Hide;
    }
    match hwnd_prev {
        Some(prev) if prev != 0 => BorderZOrder::InsertAfter { hwnd_insert_after: prev },
        _ => BorderZOrder::InsertAfter { hwnd_insert_after: 0 }, // HWND_TOP
    }
}
