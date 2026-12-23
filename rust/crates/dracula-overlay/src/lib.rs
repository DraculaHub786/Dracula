//! Native overlay primitives: shooting-star border geometry, Z-order policy, and global hotkeys.

pub mod border;
pub mod hotkeys;

use dracula_core::protocol::AgentState;
use serde::Serialize;

#[derive(Debug, Clone, Copy, Serialize)]
pub struct OrbPalette {
    pub state: AgentState,
    pub accent_hex: &'static str,
    pub animated: bool,
}

pub fn orb_palette(state: AgentState) -> OrbPalette {
    match state {
        AgentState::Idle => OrbPalette { state, accent_hex: "#D4142E", animated: true },
        AgentState::Listening => OrbPalette { state, accent_hex: "#FF1A1A", animated: true },
        AgentState::Thinking => OrbPalette { state, accent_hex: "#E83E52", animated: true },
        AgentState::Acting => OrbPalette { state, accent_hex: "#FF3B30", animated: true },
        AgentState::Speaking => OrbPalette { state, accent_hex: "#FF5A67", animated: true },
        AgentState::AwaitingApproval => OrbPalette { state, accent_hex: "#F59E0B", animated: true },
        AgentState::Handoff => OrbPalette { state, accent_hex: "#38BDF8", animated: true },
        AgentState::Error => OrbPalette { state, accent_hex: "#EF4444", animated: true },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn border_strips_render_non_empty_bgra_and_respect_zorder() {
        let fields = border::build_strip_fields((100, 100, 500, 400), 8, false);
        for f in &fields {
            let bytes = f.render_bgra(0.25).expect("rendered strip");
            assert_eq!(bytes.len(), f.width() * f.height() * 4);
        }
        assert_eq!(
            border::border_zorder_for_target(false, Some(42)),
            border::BorderZOrder::Hide
        );
        assert_eq!(
            border::border_zorder_for_target(true, Some(42)),
            border::BorderZOrder::InsertAfter { hwnd_insert_after: 42 }
        );
        assert!(border::should_outline_tool("apps_open"));
        assert!(border::should_outline_tool("browser_open"));
        assert!(!border::should_outline_tool("system_status"));
    }

    #[test]
    fn orb_palette_covers_all_agent_states() {
        for st in [
            AgentState::Idle,
            AgentState::Listening,
            AgentState::Thinking,
            AgentState::Acting,
            AgentState::Speaking,
            AgentState::AwaitingApproval,
            AgentState::Handoff,
            AgentState::Error,
        ] {
            assert!(orb_palette(st).accent_hex.starts_with('#'));
        }
    }
}
