//! Native CPU kernels for Dracula (`border.py`, `layered.py`, `vad.py`).
//! Compiled as a zero-dependency C-ABI `cdylib` so Python callers work with zero copy
//! overhead and fall back cleanly when unbuilt.

use core::f32::consts::PI;

#[inline(always)]
fn clamp_u8_f32(v: f32) -> u8 {
    if v <= 0.0 {
        0
    } else if v >= 255.0 {
        255
    } else {
        v as u8
    }
}

/// Render one shooting-star border strip directly into premultiplied BGRA bytes.
///
/// # Safety
/// `along`, `dist`, `noise`, and `fade` must be readable for `len` floats, and `out_bgra`
/// must be writable for `len * 4` bytes.
#[no_mangle]
pub unsafe extern "C" fn dracula_render_border_strip_bgra(
    along: *const f32,
    dist: *const f32,
    noise: *const f32,
    fade: *const f32,
    len: usize,
    perim: f32,
    thickness: f32,
    phase: f32,
    out_bgra: *mut u8,
) -> i32 {
    if along.is_null()
        || dist.is_null()
        || noise.is_null()
        || fade.is_null()
        || out_bgra.is_null()
        || len == 0
        || perim <= 0.0
        || thickness <= 0.0
    {
        return -1;
    }

    let along_s = core::slice::from_raw_parts(along, len);
    let dist_s = core::slice::from_raw_parts(dist, len);
    let noise_s = core::slice::from_raw_parts(noise, len);
    let fade_s = core::slice::from_raw_parts(fade, len);
    let out_s = core::slice::from_raw_parts_mut(out_bgra, len * 4);

    let p_wrap = phase.rem_euclid(1.0);
    let head = p_wrap * perim;
    let tail = 0.42_f32 * perim;
    let two_t = 2.0_f32 * thickness;

    let dark_r = 138.0_f32;
    let dark_g = 3.0_f32;
    let dark_b = 3.0_f32;
    let bright_r = 255.0_f32;
    let bright_g = 26.0_f32;
    let bright_b = 26.0_f32;
    let hot_r = 255.0_f32;
    let hot_g = 214.0_f32;
    let hot_b = 196.0_f32;

    let inv_flare = -1.0_f32 / (2.0_f32 * (0.3_f32 * thickness) * (0.3_f32 * thickness));
    let inv_pin = -1.0_f32 / (2.0_f32 * (0.13_f32 * thickness) * (0.13_f32 * thickness));
    let inv_spark_d = 1.0_f32 / (0.45_f32 * thickness);

    for i in 0..len {
        let d = dist_s[i];
        let f = fade_s[i];
        let a_val = along_s[i];
        let behind = (head - a_val).rem_euclid(perim);
        let ahead = perim - behind;

        let dr = d / 1.4_f32;
        let rail = 0.2_f32 * (-(dr * dr)).exp() * f;
        let base = i * 4;

        if behind >= tail && ahead >= two_t {
            out_s[base] = 0;
            out_s[base + 1] = 0;
            out_s[base + 2] = (dark_r * rail) as u8;
            out_s[base + 3] = (255.0_f32 * rail) as u8;
            continue;
        }

        let age = (1.0_f32 - behind / tail).clamp(0.0, 1.0);
        let body = if behind < tail { age.powf(2.2) } else { 0.0 };
        let age2 = age * age;
        let age3 = age2 * age;
        let s_core = 0.7_f32 + 2.6_f32 * age3;
        let dc = d / s_core;
        let core = body * (-(dc * dc)).exp();

        let s_halo = 1.0_f32 + 0.42_f32 * thickness * age2;
        let dh = d / s_halo;
        let halo = 0.62_f32 * body * (-(dh * dh)).exp();

        let gap = behind.min(ahead * 2.4_f32);
        let r2 = gap * gap + d * d;
        let flare = (r2 * inv_flare).exp();
        let pin = (r2 * inv_pin).exp();

        let ns = noise_s[i];
        let spark = if behind < tail && ns > 0.975_f32 {
            let s = (2.0_f32 * PI * (phase * 29.0_f32 + ns * 37.0_f32)).sin().max(0.0);
            let s2 = s * s;
            let ds = d * inv_spark_d;
            (s2 * s2) * age3 * (-(ds * ds)).exp()
        } else {
            0.0
        };

        let alpha = (1.0_f32 - (1.0_f32 - core) * (1.0_f32 - halo) * (1.0_f32 - 0.9_f32 * flare) * (1.0_f32 - spark) * (1.0_f32 - rail)) * f;
        let heat = (core + flare + spark).clamp(0.0, 1.0);
        let age6 = age3 * age3;
        let white = (pin + 0.35_f32 * core * age6).clamp(0.0, 1.0);

        let mut r = dark_r + (bright_r - dark_r) * heat;
        let mut g = dark_g + (bright_g - dark_g) * heat;
        let mut b = dark_b + (bright_b - dark_b) * heat;
        r += (hot_r - r) * white;
        g += (hot_g - g) * white;
        b += (hot_b - b) * white;

        out_s[base] = clamp_u8_f32(b * alpha + 0.5_f32);
        out_s[base + 1] = clamp_u8_f32(g * alpha + 0.5_f32);
        out_s[base + 2] = clamp_u8_f32(r * alpha + 0.5_f32);
        out_s[base + 3] = clamp_u8_f32((alpha * 255.0_f32).ceil());
    }
    0
}

/// Convert packed RGBA bytes (`n_pixels * 4`) to premultiplied BGRA bytes (`n_pixels * 4`).
///
/// # Safety
/// `rgba` must be readable for `n_pixels * 4` bytes and `bgra_out` writable for `n_pixels * 4` bytes.
#[no_mangle]
pub unsafe extern "C" fn dracula_premultiply_rgba_to_bgra(
    rgba: *const u8,
    bgra_out: *mut u8,
    n_pixels: usize,
) -> i32 {
    if rgba.is_null() || bgra_out.is_null() {
        return -1;
    }
    let total = match n_pixels.checked_mul(4) {
        Some(v) => v,
        None => return -1,
    };
    let src = core::slice::from_raw_parts(rgba, total);
    let dst = core::slice::from_raw_parts_mut(bgra_out, total);
    for (s_px, d_px) in src.chunks_exact(4).zip(dst.chunks_exact_mut(4)) {
        let a = s_px[3] as u16;
        if a == 255 {
            d_px[0] = s_px[2];
            d_px[1] = s_px[1];
            d_px[2] = s_px[0];
            d_px[3] = 255;
        } else if a == 0 {
            d_px[0] = 0;
            d_px[1] = 0;
            d_px[2] = 0;
            d_px[3] = 0;
        } else {
            d_px[0] = ((s_px[2] as u16 * a + 127) / 255) as u8;
            d_px[1] = ((s_px[1] as u16 * a + 127) / 255) as u8;
            d_px[2] = ((s_px[0] as u16 * a + 127) / 255) as u8;
            d_px[3] = a as u8;
        }
    }
    0
}

#[inline(always)]
fn rms_zcr_i16_slice(samples: &[i16]) -> (f64, f64) {
    let n = samples.len();
    if n == 0 {
        return (0.0, 0.0);
    }
    let mut sq: f64 = 0.0;
    let mut crossings: usize = 0;
    let mut prev_pos = samples[0] >= 0;
    for &s in samples {
        let f = s as f64;
        sq += f * f;
        let cur_pos = s >= 0;
        if cur_pos != prev_pos {
            crossings += 1;
            prev_pos = cur_pos;
        }
    }
    let rms = (sq / n as f64).sqrt();
    let denom = if n > 1 { n - 1 } else { 1 };
    let zcr = crossings as f64 / denom as f64;
    (rms, zcr)
}

/// Compute RMS amplitude and ZCR over packed little-endian `int16` PCM samples.
///
/// # Safety
/// `pcm` must be readable for `n_samples` `i16` values; `out_rms` and `out_zcr` must be valid pointers.
#[no_mangle]
pub unsafe extern "C" fn dracula_vad_rms_zcr_i16(
    pcm: *const i16,
    n_samples: usize,
    out_rms: *mut f64,
    out_zcr: *mut f64,
) -> i32 {
    if out_rms.is_null() || out_zcr.is_null() {
        return -1;
    }
    if pcm.is_null() || n_samples == 0 {
        *out_rms = 0.0;
        *out_zcr = 0.0;
        return 0;
    }
    let slice = core::slice::from_raw_parts(pcm, n_samples);
    let (rms, zcr) = rms_zcr_i16_slice(slice);
    *out_rms = rms;
    *out_zcr = zcr;
    0
}

/// Count voiced 40 ms windows across an `int16` PCM buffer and return updated `noise_floor`.
///
/// # Safety
/// `pcm` must be readable for `n_samples` `i16` values; `io_noise_floor` and `out_total_windows`
/// must be valid pointers.
#[no_mangle]
pub unsafe extern "C" fn dracula_vad_count_speech_i16(
    pcm: *const i16,
    n_samples: usize,
    win: usize,
    energy_threshold: f64,
    io_noise_floor: *mut f64,
    out_total_windows: *mut usize,
) -> usize {
    if io_noise_floor.is_null() || out_total_windows.is_null() {
        return 0;
    }
    if pcm.is_null() || n_samples == 0 || win == 0 {
        *out_total_windows = 0;
        return 0;
    }
    let slice = core::slice::from_raw_parts(pcm, n_samples);
    let mut noise_floor = *io_noise_floor;
    let check_window = |w: &[i16], nf: &mut f64| -> bool {
        let (rms, zcr) = rms_zcr_i16_slice(w);
        let threshold = energy_threshold.max(*nf * 2.2_f64);
        let active = rms >= threshold && (0.002_f64..=0.68_f64).contains(&zcr);
        if !active && rms > 0.0 {
            *nf += (rms - *nf) * 0.05_f64;
        }
        active
    };

    if n_samples < win {
        *out_total_windows = 1;
        let hit = check_window(slice, &mut noise_floor);
        *io_noise_floor = noise_floor;
        return if hit { 1 } else { 0 };
    }

    let mut total: usize = 0;
    let mut voiced: usize = 0;
    let mut start: usize = 0;
    while start + win <= n_samples {
        total += 1;
        if check_window(&slice[start..start + win], &mut noise_floor) {
            voiced += 1;
        }
        start += win;
    }
    *io_noise_floor = noise_floor;
    *out_total_windows = total;
    voiced
}
