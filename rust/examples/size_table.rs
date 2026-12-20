//! Reproducible size table for docs/RUST-CORE.md.
//!
//! Run: `cargo run --example size_table`
//!
//! Fleet mix is labelled and fixed: statuses cycle
//! [needs_human, failed, blocked, working, working, done], agents
//! `agent{i%5}`, lanes `lane{i}`, notes `synthetic note {i}`, all
//! stamped 60s before `now` — the same mix as tests/acceptance.rs
//! `fleet_of`. The demo row is tests/fixtures/checkins.jsonl verbatim (copy of examples/checkins.jsonl)
//! (NEEDS YOU 1 FAILED 1 BLOCKED 1 WORKING 3 DONE 2). Human-first
//! rendering throughout (done collapsed; `Folded` is overflow only).
//! 10 animation phases throughout. GIF bytes are
//! deterministic and profile-independent.

use fleet_gif_core::gif::decode;
use fleet_gif_core::ingest::parse_jsonl;
use fleet_gif_core::layout::Mode;
use fleet_gif_core::model::{Fleet, Lane, Status};
use fleet_gif_core::renderer::{display_lanes, render, render_gif, RenderOpts};

const NOW: i64 = 1_797_523_420;

fn fleet_of(n: usize) -> Fleet {
    let statuses = [
        Status::NeedsHuman,
        Status::Failed,
        Status::Blocked,
        Status::Working,
        Status::Working,
        Status::Done,
    ];
    Fleet::new(
        (0..n)
            .map(|i| {
                Lane::new(
                    &format!("agent{}", i % 5),
                    &format!("lane{}", i),
                    statuses[i % statuses.len()],
                    &format!("synthetic note {}", i),
                    NOW - 60,
                )
            })
            .collect(),
    )
}

fn row(label: &str, fleet: &Fleet) {
    let display = display_lanes(fleet, NOW, false);
    let canvas = render(fleet, NOW, &RenderOpts::default());
    let gif = render_gif(fleet, NOW, &RenderOpts::default(), 10);
    let frames = decode(&gif).expect("own gif decodes").frames.len();
    println!(
        "| {} | {} | {} | {}x{} | {} | {} | {} |",
        label,
        fleet.len(),
        Mode::for_count(display.lanes.len()).name(),
        canvas.width,
        canvas.height,
        display.folded,
        frames,
        gif.len(),
    );
}

fn main() {
    println!("mix: statuses cycle [needs_human, failed, blocked, working, working, done],");
    println!("agents agent{{i%5}}, lanes lane{{i}}, notes 'synthetic note {{i}}', ts = now-60, 10 phases");
    println!();
    println!("| Fleet | Lanes | Mode | Canvas | Folded | GIF frames | Bytes |");
    println!("|---|---|---|---|---|---|---|");
    for n in [1usize, 6, 12, 24, 64, 65, 128, 1000] {
        row(&format!("cycle mix n={}", n), &fleet_of(n));
    }
    let demo = parse_jsonl(include_str!("../tests/fixtures/checkins.jsonl"));
    row("fixtures/checkins.jsonl (demo fleet)", &demo);
}
