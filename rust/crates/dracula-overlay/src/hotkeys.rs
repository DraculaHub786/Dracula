//! Global hotkeys (`Ctrl+Alt+J` summon, `Ctrl+Alt+BackSpace` kill switch).
//!
//! Uses Win32 `RegisterHotKey` on a dedicated thread on Windows. Reports Wayland/headless
//! status honestly on Linux rather than pretending hotkeys are registered.

use std::sync::Arc;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HotkeyStatus {
    pub summon_registered: bool,
    pub kill_registered: bool,
    pub backend: &'static str,
    pub detail: String,
}

pub struct HotkeyHandle {
    pub status: HotkeyStatus,
    #[cfg(target_os = "windows")]
    thread_id: u32,
}

impl HotkeyHandle {
    pub fn stop(&self) {
        #[cfg(target_os = "windows")]
        unsafe {
            if self.thread_id != 0 {
                const WM_QUIT: u32 = 0x0012;
                let _ = win32::PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0);
            }
        }
    }
}

impl Drop for HotkeyHandle {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(target_os = "windows")]
mod win32 {
    #[repr(C)]
    #[derive(Default)]
    pub struct Point {
        pub x: i32,
        pub y: i32,
    }

    #[repr(C)]
    #[derive(Default)]
    pub struct Msg {
        pub hwnd: isize,
        pub message: u32,
        pub w_param: usize,
        pub l_param: isize,
        pub time: u32,
        pub pt: Point,
        pub l_private: u32,
    }

    #[link(name = "user32")]
    extern "system" {
        pub fn RegisterHotKey(hwnd: isize, id: i32, fs_modifiers: u32, vk: u32) -> i32;
        pub fn UnregisterHotKey(hwnd: isize, id: i32) -> i32;
        pub fn GetMessageW(lp_msg: *mut Msg, hwnd: isize, min: u32, max: u32) -> i32;
        pub fn PostThreadMessageW(id_thread: u32, msg: u32, w_param: usize, l_param: isize) -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn GetCurrentThreadId() -> u32;
    }
}

#[cfg(target_os = "windows")]
pub fn start(
    on_summon: Arc<dyn Fn() + Send + Sync + 'static>,
    on_kill: Arc<dyn Fn() + Send + Sync + 'static>,
) -> HotkeyHandle {
    const MOD_ALT: u32 = 0x0001;
    const MOD_CONTROL: u32 = 0x0002;
    const MOD_NOREPEAT: u32 = 0x4000;
    const WM_HOTKEY: u32 = 0x0312;
    const VK_J: u32 = 0x4A;
    const VK_BACK: u32 = 0x08;

    let (tx, rx) = std::sync::mpsc::channel::<(u32, bool, bool)>();
    std::thread::Builder::new()
        .name("dracula-hotkeys".into())
        .spawn(move || unsafe {
            let tid = win32::GetCurrentThreadId();
            let mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT;
            let summon_ok = win32::RegisterHotKey(0, 1, mods, VK_J) != 0;
            let kill_ok = win32::RegisterHotKey(0, 2, mods, VK_BACK) != 0;
            let _ = tx.send((tid, summon_ok, kill_ok));
            let mut msg = win32::Msg::default();
            while win32::GetMessageW(&mut msg, 0, 0, 0) > 0 {
                if msg.message == WM_HOTKEY {
                    match msg.w_param {
                        1 => on_summon(),
                        2 => on_kill(),
                        _ => {}
                    }
                }
            }
            if summon_ok {
                let _ = win32::UnregisterHotKey(0, 1);
            }
            if kill_ok {
                let _ = win32::UnregisterHotKey(0, 2);
            }
        })
        .expect("hotkey thread spawn failed");

    let (thread_id, summon_ok, kill_ok) = rx.recv().unwrap_or((0, false, false));
    HotkeyHandle {
        status: HotkeyStatus {
            summon_registered: summon_ok,
            kill_registered: kill_ok,
            backend: "win32",
            detail: format!("Ctrl+Alt+J={summon_ok}, Ctrl+Alt+BackSpace={kill_ok}"),
        },
        thread_id,
    }
}

#[cfg(not(target_os = "windows"))]
pub fn start(
    _on_summon: Arc<dyn Fn() + Send + Sync + 'static>,
    _on_kill: Arc<dyn Fn() + Send + Sync + 'static>,
) -> HotkeyHandle {
    let wayland = std::env::var("XDG_SESSION_TYPE")
        .map(|s| s.eq_ignore_ascii_case("wayland"))
        .unwrap_or(false);
    let (backend, detail) = if wayland {
        (
            "wayland-degraded",
            "Wayland does not allow global hotkeys; use CLI trigger.".to_string(),
        )
    } else {
        (
            "x11-pending",
            "X11 libX11 hotkey grabber scheduled for Linux desktop verification (H2).".to_string(),
        )
    };
    HotkeyHandle {
        status: HotkeyStatus {
            summon_registered: false,
            kill_registered: false,
            backend,
            detail,
        },
    }
}
