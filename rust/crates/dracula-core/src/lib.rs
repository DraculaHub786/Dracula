//! Core pure-Rust domain, safety, persistence, protocol, and DSP kernels for Dracula.
//!
//! Mirrors the verified Python core under `src/dracula/` (retained as legacy code per DEC-025)
//! so existing `data/dracula.db` databases, `ui/` React HUD clients, and `packs/*.yaml` remain
//! compatible across the migration.

pub mod audit;
pub mod contract;
pub mod effects;
pub mod gate;
pub mod kernels;
pub mod packs;
pub mod policy;
pub mod protocol;
pub mod store;
pub mod text;
