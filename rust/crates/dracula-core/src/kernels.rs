//! Safe Rust wrappers over the shared zero-dependency DSP & pixel kernels in `native/dracula_accel`.

#[path = "../../../../native/dracula_accel/src/lib.rs"]
mod raw;

pub fn render_border_strip_bgra(
    along: &[f32],
    dist: &[f32],
    noise: &[f32],
    fade: &[f32],
    perim: f32,
    thickness: f32,
    phase: f32,
) -> Option<Vec<u8>> {
    let len = along.len();
    if len == 0 || dist.len() != len || noise.len() != len || fade.len() != len {
        return None;
    }
    let mut out = vec![0u8; len * 4];
    let rc = unsafe {
        raw::dracula_render_border_strip_bgra(
            along.as_ptr(),
            dist.as_ptr(),
            noise.as_ptr(),
            fade.as_ptr(),
            len,
            perim,
            thickness,
            phase,
            out.as_mut_ptr(),
        )
    };
    (rc == 0).then_some(out)
}

pub fn premultiply_rgba_to_bgra(rgba: &[u8]) -> Option<Vec<u8>> {
    if rgba.len() % 4 != 0 {
        return None;
    }
    let n_pixels = rgba.len() / 4;
    let mut out = vec![0u8; rgba.len()];
    let rc = unsafe { raw::dracula_premultiply_rgba_to_bgra(rgba.as_ptr(), out.as_mut_ptr(), n_pixels) };
    (rc == 0).then_some(out)
}

pub fn vad_rms_zcr_i16(pcm: &[i16]) -> (f64, f64) {
    let mut rms = 0.0_f64;
    let mut zcr = 0.0_f64;
    let _ = unsafe { raw::dracula_vad_rms_zcr_i16(pcm.as_ptr(), pcm.len(), &mut rms, &mut zcr) };
    (rms, zcr)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn kernels_premultiply_and_compute_vad() {
        let out = premultiply_rgba_to_bgra(&[255, 0, 128, 128]).expect("valid pixel");
        assert_eq!(out[3], 128);
        assert!(out[2] > 120 && out[2] < 135);
        assert_eq!(out[1], 0);
        let (rms, zcr) = vad_rms_zcr_i16(&[0, 1000, -1000, 1000, -1000]);
        assert!(rms > 800.0 && zcr > 0.5);
    }
}
