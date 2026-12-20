//! fleet-gif-core: pure-Rust, zero-dependency core for fleet-gif.
//!
//! Modules:
//! - [`model`]    lanes, statuses, staleness
//! - [`ingest`]   append-only JSONL check-ins -> [`model::Fleet`]
//! - [`triage`]   urgency ranking, header counts, header tiers
//! - [`layout`]   adaptive geometry: cards / flowchart / clustered / heatmap
//! - [`font`]     5x5 bitmap glyphs + pixel-width truncation
//! - [`gif`]      GIF89a encoder/decoder (palette, LZW, delta frames)
//! - [`renderer`] fleet -> indexed-pixel canvas -> animated GIF bytes
//! - [`hook`]     opt-in terminal-stdin keyboard control (never a global hook)
//! - [`checkin`]  append one check-in row (validate, seq, spool, drain)
//! - [`watch`]    live terminal triage view state + frame rendering
//!
//! Design rules: human-first by default — plain words
//! (`NEEDS YOU` / `BLOCKED` / `WORKING` / `DONE` / `STALE`), lane
//! names at big type, a legend with exact counts, exceptions named,
//! done collapsed; the cryptic micro rendering is opt-in only
//! (`FLEET_GIF_MICRO=1`). Triage first (header answers who needs a
//! human), silence renders as a stall, exact counts are never
//! abbreviated or clipped, frame 0 is the whole story, and later
//! frames are dirty-rectangle deltas with disposal=1 (keep).

// div_ceil / is_multiple_of / checked_div spellings are newer than the
// rustc >= 1.70 floor the repo's install.sh enforces; keep the manual
// forms and silence those three lints crate-wide.
#![allow(clippy::manual_div_ceil)]
#![allow(clippy::manual_is_multiple_of)]
#![allow(clippy::manual_checked_ops)]

pub mod checkin;
pub mod font;
pub mod gif;
pub mod hook;
pub mod ingest;
pub mod layout;
pub mod model;
pub mod renderer;
pub mod triage;
pub mod watch;
