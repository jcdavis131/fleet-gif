//! Acceptance tests for fleet-gif-core.
//!
//! Covers the contract: zero dependencies, GIF roundtrip through our
//! own decoder (<=15 KB for a 10-frame demo fleet), adaptive layout at
//! 1/6/12/24/64 lanes, hook state restore, triage tiers, truncation
//! widths, dirty-rect deltas with disposal=1, JSONL ingest.

// Manual div_ceil spelling: rustc >= 1.70 floor (see src/lib.rs).
#![allow(clippy::manual_div_ceil)]

use fleet_gif_core::checkin;
use fleet_gif_core::font;
use fleet_gif_core::gif::{
    decode, delta_frames, dirty_rect, encode_animation, lzw, try_encode_animation, GifError,
};
use fleet_gif_core::hook::{parse_keys, Action, HookState, Key, TerminalGuard, RESTORE_SEQ};
use fleet_gif_core::ingest::parse_jsonl;
use fleet_gif_core::layout::{layout_for, layout_for_styled, Mode};
use fleet_gif_core::model::{Fleet, Lane, Status};
use fleet_gif_core::renderer::{
    display_lanes, display_lanes_with_micro, header_min_width, render, render_gif,
    render_with_micro, RenderOpts, MAX_DISPLAY_LANES,
};
use fleet_gif_core::triage::{self, Tier};
use fleet_gif_core::watch::{self, Mode as WatchMode, WatchAction, WatchState};

const NOW: i64 = 1_797_523_420;

fn demo_fleet() -> Fleet {
    let text = include_str!("fixtures/checkins.jsonl");
    parse_jsonl(text)
}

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

#[test]
fn zero_dependencies() {
    let manifest = include_str!("../Cargo.toml");
    let mut in_deps = false;
    for line in manifest.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            in_deps = line == "[dependencies]"
                || line == "[dev-dependencies]"
                || line == "[build-dependencies]";
            continue;
        }
        if in_deps && !line.is_empty() && !line.starts_with('#') {
            panic!("zero-dependency rule broken by Cargo.toml line: {}", line);
        }
    }
    assert!(!manifest.contains("git ="), "no git dependencies");
    assert!(
        !manifest.contains("path = \"../"),
        "no path dependencies outside crate"
    );
}

#[test]
fn gif_roundtrip_10_frame_under_15kb() {
    let fleet = demo_fleet();
    assert_eq!(fleet.len(), 8);
    let gif = render_gif(&fleet, NOW, &RenderOpts::default(), 10);
    assert!(
        gif.len() <= 15 * 1024,
        "10-frame GIF must be <=15KB, got {}B",
        gif.len()
    );
    assert_eq!(&gif[..6], b"GIF89a");
    assert_eq!(*gif.last().unwrap(), 0x3b, "trailer");

    let decoded = decode(&gif).expect("own decoder must read own encoder");
    assert_eq!(decoded.frames.len(), 10);

    // Composited frames must equal the renderer's canvases exactly.
    for (i, frame) in decoded.frames.iter().enumerate() {
        let opts = RenderOpts {
            frame: i,
            ..Default::default()
        };
        let canvas = render(&fleet, NOW, &opts);
        assert_eq!(decoded.width, canvas.width);
        assert_eq!(decoded.height, canvas.height);
        assert_eq!(frame.canvas, canvas.pixels, "frame {} composite", i);
    }

    // Frame 0 full-canvas and held longest; deltas disposal=1, smaller.
    let f0 = &decoded.frames[0];
    assert_eq!((f0.rect.x, f0.rect.y), (0, 0));
    assert_eq!(f0.rect.w, decoded.width);
    assert_eq!(f0.rect.h, decoded.height);
    assert_eq!(f0.delay_cs, 200);
    for frame in &decoded.frames[1..] {
        assert_eq!(frame.disposal, 1, "delta disposal must be keep(1)");
        assert!(
            frame.rect.area() < decoded.width * decoded.height,
            "delta rect must be smaller than canvas"
        );
        assert_eq!(frame.delay_cs, 50);
    }
}

#[test]
fn gif_decoder_reads_foreign_gif() {
    // fixtures/demo.gif (copy of assets/demo.gif) was produced by
    // the existing fleet-gif, not by this crate: decoding it
    // cross-validates the LZW/block reader. In-crate copy so
    // `cargo test` also passes from the packaged tarball.
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/demo.gif");
    let bytes = std::fs::read(path).expect("tests/fixtures/demo.gif exists");
    let decoded = decode(&bytes).expect("decode foreign demo.gif");
    assert!(decoded.width > 0 && decoded.height > 0);
    assert!(!decoded.frames.is_empty());
    for frame in &decoded.frames {
        assert_eq!(frame.canvas.len(), decoded.width * decoded.height);
    }
}

#[test]
fn lzw_roundtrip_crossing_dictionary_resets() {
    // Deterministic pseudo-random indices: forces code-size growth to
    // 12 bits and at least one deferred clear at 4096 entries.
    let mut state: u32 = 0x1234_5678;
    let pixels: Vec<u8> = (0..200 * 200)
        .map(|_| {
            state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            ((state >> 24) & 0x0f) as u8
        })
        .collect();
    let encoded = lzw::encode(&pixels, lzw::MIN_CODE_SIZE);
    let decoded = lzw::decode(&encoded, lzw::MIN_CODE_SIZE, pixels.len()).unwrap();
    assert_eq!(decoded, pixels);

    // Flat + patterned data (the common fleet case) compresses hard.
    let flat = vec![2u8; 344 * 174];
    let encoded = lzw::encode(&flat, lzw::MIN_CODE_SIZE);
    assert!(
        encoded.len() < flat.len() / 50,
        "flat frame LZW: {}",
        encoded.len()
    );
    assert_eq!(
        lzw::decode(&encoded, lzw::MIN_CODE_SIZE, flat.len()).unwrap(),
        flat
    );
}

#[test]
fn delta_dirty_rect_and_noop() {
    let a = vec![0u8; 10 * 10];
    let mut b = a.clone();
    b[3 * 10 + 4] = 5;
    b[6 * 10 + 8] = 5;
    let rect = dirty_rect(&a, &b, 10, 10).expect("dirty");
    assert_eq!((rect.x, rect.y, rect.w, rect.h), (4, 3, 5, 4));
    assert!(dirty_rect(&a, &a, 10, 10).is_none());

    let frames = delta_frames(&[a.clone(), a.clone(), b], 10, 10, &[200, 50, 50]);
    assert_eq!(frames.len(), 3);
    assert_eq!((frames[1].rect.w, frames[1].rect.h), (1, 1), "noop delta");
    assert!(frames.iter().all(|f| f.disposal == 1));

    // Identical-canvas animation still roundtrips with delays intact.
    let gif = encode_animation(&[a.clone(), a], 10, 10, &[200, 50]);
    let decoded = decode(&gif).unwrap();
    assert_eq!(decoded.frames.len(), 2);
    assert_eq!(decoded.frames[1].delay_cs, 50);
}

#[test]
fn delta_splits_scattered_components() {
    // Two 4x4 dots at opposite corners of a big canvas: one bounding
    // box would repaint almost everything, so the phase splits into
    // per-component sub-frames (2cs sub-delays, phase total preserved).
    let (w, h) = (200usize, 120usize);
    let a = vec![0u8; w * h];
    let mut b = a.clone();
    for y in 4..8 {
        for x in 4..8 {
            b[y * w + x] = 8;
        }
    }
    for y in h - 8..h - 4 {
        for x in w - 8..w - 4 {
            b[y * w + x] = 8;
        }
    }
    let components = fleet_gif_core::gif::dirty_components(&a, &b, w, h);
    assert_eq!(components.len(), 2);
    assert!(components.iter().all(|r| r.area() == 16));

    let gif = encode_animation(&[a, b.clone()], w, h, &[200, 50]);
    let decoded = decode(&gif).unwrap();
    assert_eq!(decoded.frames.len(), 3, "full + 2 sub-frames");
    assert_eq!(
        decoded.frames[1].delay_cs, 2,
        "2cs sub-delay (no browser clamp)"
    );
    assert_eq!(
        decoded.frames[2].delay_cs, 48,
        "phase total preserved: 2 + 48 = 50"
    );
    assert!(decoded.frames[1..].iter().all(|f| f.disposal == 1));
    assert_eq!(decoded.frames[2].canvas, b, "composite after phase");
}

#[test]
fn large_fleets_stay_compact() {
    // 10 phases at clustered/heatmap scale: split deltas keep the
    // whole animation in the same size class as the demo.
    for n in [24usize, 64] {
        let gif = render_gif(&fleet_of(n), NOW, &RenderOpts::default(), 10);
        assert!(
            gif.len() <= 24 * 1024,
            "n={} 10-phase GIF {}B exceeds 24KB (human named tiles)",
            n,
            gif.len()
        );
        let decoded = decode(&gif).unwrap();
        let last = &decoded.frames.last().unwrap().canvas;
        let opts = RenderOpts {
            frame: 9,
            ..Default::default()
        };
        assert_eq!(
            *last,
            render(&fleet_of(n), NOW, &opts).pixels,
            "n={} final composite",
            n
        );
    }
}

#[test]
fn adaptive_layout_counts() {
    let cases = [
        (1usize, Mode::Cards),
        (4, Mode::Cards),
        (5, Mode::Flowchart),
        (6, Mode::Flowchart),
        (12, Mode::Flowchart),
        (13, Mode::Clustered),
        (24, Mode::Clustered),
        (36, Mode::Clustered),
        (37, Mode::Heatmap),
        (64, Mode::Heatmap),
    ];
    for (n, mode) in cases {
        let layout = layout_for(n, 0, false);
        assert_eq!(layout.mode, mode, "n={}", n);
        assert_eq!(layout.positions.len(), n, "n={}", n);
        assert_eq!(layout.rows, (n + layout.cols - 1) / layout.cols, "n={}", n);
        for r in &layout.positions {
            assert!(r.x + r.w <= layout.width, "n={} rect escapes width", n);
            assert!(r.y + r.h <= layout.height, "n={} rect escapes height", n);
            assert!(r.y >= layout.header_h, "n={} rect under header", n);
        }
        // No overlaps.
        for i in 0..n {
            for j in i + 1..n {
                let (a, b) = (layout.positions[i], layout.positions[j]);
                let overlap =
                    a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
                assert!(!overlap, "n={} cells {} and {} overlap", n, i, j);
            }
        }
        // Rendering works; canvas matches the display-list layout
        // (done lanes collapse, so display count <= fleet count).
        let fleet = fleet_of(n);
        let canvas = render(&fleet, NOW, &RenderOpts::default());
        let display = display_lanes(&fleet, NOW, false);
        let expected = layout_for(
            display.lanes.len(),
            header_min_width(&fleet, NOW),
            display.folded > 0,
        );
        assert_eq!((canvas.width, canvas.height), (expected.width, expected.height), "n={}", n);
        assert_eq!(canvas.pixels.len(), canvas.width * canvas.height);
    }
    // Empty fleet: cards placeholder, canvas still sized.
    let empty = layout_for(0, 0, false);
    assert_eq!(empty.mode, Mode::Cards);
    assert!(empty.positions.is_empty());
    assert!(empty.width > 0 && empty.height > empty.header_h);
}

#[test]
fn layout_widens_for_exact_counts() {
    // 1234 done lanes: header must read DONE 1234 in full, canvas widens.
    let mut lanes: Vec<Lane> = (0..1234)
        .map(|i| Lane::new("a", &format!("l{}", i), Status::Done, "", NOW))
        .collect();
    lanes.push(Lane::new("a", "help", Status::NeedsHuman, "", NOW));
    let fleet = Fleet::new(lanes);
    let label = triage::header_label(&fleet, NOW);
    assert!(label.contains("DONE 1234"), "exact count in label: {}", label);
    assert!(label.contains("NEEDS YOU 1"), "label: {}", label);
    let canvas = render(&fleet, NOW, &RenderOpts::default());
    let need = fleet_gif_core::renderer::header_min_width(&fleet, NOW);
    assert!(
        canvas.width >= need,
        "canvas {} < header need {}",
        canvas.width,
        need
    );
}

#[test]
fn triage_tiers_and_order() {
    let mk =
        |status: Status, ago: i64| Fleet::new(vec![Lane::new("a", "l", status, "", NOW - ago)]);
    assert_eq!(triage::tier(&mk(Status::Working, 10), NOW), Tier::Ok);
    assert_eq!(triage::tier(&mk(Status::Done, 10), NOW), Tier::Ok);
    assert_eq!(triage::tier(&mk(Status::Blocked, 10), NOW), Tier::Warn);
    assert_eq!(
        triage::tier(&mk(Status::Working, 1000), NOW),
        Tier::Warn,
        "stale warns"
    );
    assert_eq!(triage::tier(&mk(Status::NeedsHuman, 10), NOW), Tier::Alert);
    assert_eq!(triage::tier(&mk(Status::Failed, 10), NOW), Tier::Alert);
    assert_eq!(
        triage::tier(&mk(Status::Unknown, 10), NOW),
        Tier::Alert,
        "unknown fails visible"
    );

    let fleet = demo_fleet();
    assert_eq!(
        triage::header_label(&fleet, NOW),
        "NEEDS YOU 1 FAILED 1 BLOCKED 1 WORKING 3 DONE 2"
    );
    // Micro codes survive only as the explicit opt-in dialect.
    assert_eq!(triage::micro_header_label(&fleet, NOW), "!1 F1 B1 W3 D2");
    assert_eq!(triage::verdict(&fleet, NOW), "1 NEEDS YOU");
    assert_eq!(
        triage::exceptions_summary(&fleet, NOW),
        "NEEDS YOU: publish  FAILED: predict  BLOCKED: fanout"
    );
    assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);
    let order: Vec<&str> = triage::sorted_lanes(&fleet, NOW)
        .iter()
        .map(|l| l.lane.as_str())
        .collect();
    assert_eq!(order[0], "publish", "needs-human first");
    assert_eq!(order[1], "predict", "failed second");
    assert_eq!(order[2], "fanout", "blocked third");
    assert!(
        order[6..]
            .iter()
            .all(|l| ["ingest", "agreement"].contains(l)),
        "done last: {:?}",
        order
    );
    assert_eq!(triage::stamp_hhmmz(0), "0000Z");
    assert_eq!(triage::stamp_hhmmz(3661), "0101Z");
}

#[test]
fn human_first_default_micro_opt_in() {
    // Plain words everywhere a human looks; codes only on opt-in.
    let fleet = demo_fleet();
    for word in ["NEEDS YOU", "FAILED", "BLOCKED", "WORKING", "DONE"] {
        assert!(
            triage::header_label(&fleet, NOW).contains(word),
            "header speaks {}",
            word
        );
    }
    assert_eq!(triage::stamp_hhmm_utc(3661), "01:01 UTC");
    assert_eq!(
        fleet_gif_core::renderer::fmt_age_human(300),
        "5 MIN AGO"
    );

    // Legend partitions the fleet and names every status word,
    // stale included even at zero (it is the color key).
    let legend = triage::legend_entries(&fleet, NOW);
    let words: Vec<&str> = legend.iter().map(|(w, _)| *w).collect();
    assert_eq!(
        words,
        ["NEEDS YOU", "FAILED", "BLOCKED", "WORKING", "DONE", "STALE", "EXPIRED"]
    );
    assert_eq!(legend.iter().map(|(_, c)| c).sum::<usize>(), fleet.len());

    // Stale working counts once, as STALE — never also WORKING.
    let stale = Fleet::new(vec![
        Lane::new("a", "slow", Status::Working, "", NOW - 1800),
        Lane::new("a", "fast", Status::Working, "", NOW - 10),
    ]);
    assert_eq!(
        triage::header_label(&stale, NOW),
        "NEEDS YOU 0 BLOCKED 0 WORKING 1 DONE 0 STALE 1"
    );
    assert_eq!(triage::verdict(&stale, NOW), "1 STALE");
    assert_eq!(triage::exceptions_summary(&stale, NOW), "STALE: slow");
    assert_eq!(triage::status_word(&stale.lanes[0], NOW), "STALE");

    // Done collapsed by default, named in the summary note; micro
    // keeps done lanes individual.
    let human = display_lanes(&fleet, NOW, false);
    assert_eq!(human.done_collapsed, 2);
    assert!(human.lanes.iter().any(|l| l.lane == "2 DONE"
        && l.note.contains("agreement")
        && l.note.contains("ingest")));
    let micro = display_lanes_with_micro(&fleet, NOW, false, true);
    assert_eq!(micro.done_collapsed, 0);
    assert_eq!(micro.lanes.len(), fleet.len());

    // Big type geometry: human cells/header dwarf the micro ones,
    // and even heatmap tiles fit a lane name at scale 2.
    let human_layout = layout_for_styled(64, 0, false, false);
    let micro_layout = layout_for_styled(64, 0, false, true);
    assert!(human_layout.cell_w >= 100, "heatmap tile fits a name");
    assert!(human_layout.cell_w > micro_layout.cell_w * 3);
    assert!(human_layout.header_h > micro_layout.header_h * 4);

    // Same fleet, both dialects render; human canvas is the big one.
    let human_canvas = render_with_micro(&fleet, NOW, &RenderOpts::default(), false);
    let micro_canvas = render_with_micro(&fleet, NOW, &RenderOpts::default(), true);
    assert!(human_canvas.width > micro_canvas.width);
    assert!(human_canvas.height > micro_canvas.height);
    assert_eq!(
        triage::header_label_for(&fleet, NOW, true),
        triage::micro_header_label(&fleet, NOW)
    );
}

#[test]
fn truncation_widths() {
    // Exact fit: untouched.
    assert_eq!(
        font::truncate("HELLO", font::text_width("HELLO", 1), 1),
        "HELLO"
    );
    // Clipped: ends with visible marker and fits the pixel budget.
    let out = font::truncate("a-very-long-lane-name", 60, 1);
    assert!(out.ends_with(".."), "clip marker: {}", out);
    assert!(font::text_width(&out, 1) <= 60);
    // Scale matters: same budget at scale 2 fits fewer glyphs.
    let big = font::truncate("a-very-long-lane-name", 60, 2);
    assert!(font::text_width(&big, 2) <= 60);
    assert!(big.chars().count() < out.chars().count());
    // Too narrow for one glyph: empty, never overflow.
    assert_eq!(font::truncate("HELLO", 4, 1), "");
    assert_eq!(font::chars_that_fit(4, 1), 0);
    assert_eq!(font::chars_that_fit(5, 1), 1);
    // Width math: 5px glyph + 1px tracking, no trailing tracking.
    assert_eq!(font::text_width("", 1), 0);
    assert_eq!(font::text_width("A", 1), 5);
    assert_eq!(font::text_width("AB", 1), 11);
    assert_eq!(font::text_width("AB", 2), 22);
    // Unicode is truncated by chars, never split mid-codepoint.
    let uni = font::truncate("héllo-wörld-again", 40, 1);
    assert!(font::text_width(&uni, 1) <= 40);
}

#[test]
fn hook_keys_and_restore_state() {
    // Key parsing incl. arrows and stray escape.
    assert_eq!(
        parse_keys(b"jk\r tvprq"),
        vec![
            Key::Down,
            Key::Up,
            Key::Enter,
            Key::Unknown(b' '),
            Key::TriageOnly,
            Key::View,
            Key::Pause,
            Key::Refresh,
            Key::Quit,
        ]
    );
    assert_eq!(parse_keys(b"\x1b[B\x1b[A"), vec![Key::Down, Key::Up]);
    assert_eq!(parse_keys(b"\x1b"), Vec::<Key>::new());

    // State machine over 8 visible lanes.
    let mut s = HookState::default();
    assert_eq!(s.apply(Key::Up, 8), Action::None, "clamp at top");
    assert_eq!(s.apply(Key::Down, 8), Action::Redraw);
    s.apply(Key::Down, 8);
    assert_eq!(s.cursor, 2);
    for _ in 0..20 {
        s.apply(Key::Down, 8);
    }
    assert_eq!(s.cursor, 7, "clamp at bottom, no wrap");
    assert_eq!(s.apply(Key::Enter, 8), Action::Redraw);
    assert!(s.expanded);
    s.apply(Key::TriageOnly, 3);
    assert!(s.triage_only);
    assert_eq!(s.cursor, 0, "filter change resets cursor");
    // View cycles auto -> cards -> flowchart -> clustered -> heatmap -> auto.
    let mut views = Vec::new();
    for _ in 0..5 {
        s.apply(Key::View, 3);
        views.push(s.view);
    }
    assert_eq!(
        views,
        vec![
            Some(Mode::Cards),
            Some(Mode::Flowchart),
            Some(Mode::Clustered),
            Some(Mode::Heatmap),
            None,
        ]
    );
    s.apply(Key::Pause, 3);
    assert!(s.paused);
    assert_eq!(s.apply(Key::Refresh, 3), Action::Refresh);
    assert_eq!(s.refreshes, 1);
    assert_eq!(s.apply(Key::Unknown(b'x'), 3), Action::None);

    // Serialize -> restore is exact, and restore rejects garbage.
    let saved = s.serialize();
    let restored = HookState::restore(&saved).expect("restore own state");
    assert_eq!(restored, s);
    assert!(HookState::restore("v9;cursor=1").is_err());
    assert!(HookState::restore("v1;cursor=abc").is_err());
    assert!(HookState::restore("v1;view=sideways").is_err());
    // Forward compatibility: well-formed unknown keys ignored, but the
    // known fields must all be present exactly once (strict restore).
    let full = "v1;cursor=1;expanded=0;triage=0;view=auto;paused=0;refreshes=0;quit=0";
    assert!(HookState::restore(&format!("{};future=9", full)).is_ok());
    assert!(
        HookState::restore("v1;cursor=1;future=9").is_err(),
        "missing fields"
    );
    assert!(
        HookState::restore(&format!("{};cursor=2", full)).is_err(),
        "duplicate key is not last-wins"
    );
    assert!(
        HookState::restore(&format!("{};", full)).is_err(),
        "empty field"
    );
    assert!(
        HookState::restore(&full.replace("cursor=1", "cursor=999999999")).is_err(),
        "unbounded cursor"
    );
    assert!(
        HookState::restore(&full.replace("cursor=1", "cursor=-1")).is_err(),
        "signed cursor"
    );
    assert!(
        HookState::restore(&full.replace("expanded=0", "expanded=yes")).is_err(),
        "bad flag"
    );
    // Restore + clamp: a cursor saved against a bigger fleet is bound
    // to the live lane count, never trusted as an index.
    let clamped = HookState::restore_clamped(&full.replace("cursor=1", "cursor=63"), 4).unwrap();
    assert_eq!(clamped.cursor, 3);
    assert_eq!(HookState::restore_clamped(full, 0).unwrap().cursor, 0);
    // Ctrl-C quits (raw mode has no SIGINT), and a stale oversized
    // cursor clamps before j/k instead of sticking past the end.
    assert_eq!(parse_keys(b"\x03"), vec![Key::Quit]);
    let mut stale = HookState {
        cursor: 63,
        ..Default::default()
    };
    assert_eq!(stale.apply(Key::Up, 4), Action::Redraw);
    assert_eq!(stale.cursor, 2, "clamped to 3, then up");

    // Quit is terminal.
    assert_eq!(s.apply(Key::Quit, 3), Action::Quit);
    assert!(s.quit);
    assert_eq!(s.apply(Key::Down, 3), Action::Quit);

    // Cursor clamp after shrink / empty.
    let mut s2 = HookState {
        cursor: 10,
        ..Default::default()
    };
    s2.clamp_cursor(4);
    assert_eq!(s2.cursor, 3);
    s2.clamp_cursor(0);
    assert_eq!(s2.cursor, 0);
    assert_eq!(
        s2.apply(Key::Down, 0),
        Action::None,
        "empty fleet never panics"
    );
}

#[test]
fn hook_terminal_guard_restores_on_drop() {
    let mut sink: Vec<u8> = Vec::new();
    {
        let mut guard = TerminalGuard::new(&mut sink, None).unwrap();
        assert!(!guard.is_restored());
        guard.restore();
        assert!(guard.is_restored());
        guard.restore(); // idempotent: no double restore sequence
    } // drop after explicit restore: still exactly one restore seq
    let text = String::from_utf8_lossy(&sink);
    assert_eq!(
        text.matches("\x1b[?1049l").count(),
        1,
        "restore once: {:?}",
        text
    );
    assert!(sink.ends_with(RESTORE_SEQ));

    // Drop without explicit restore still restores (panic path).
    let mut sink2: Vec<u8> = Vec::new();
    {
        let _guard = TerminalGuard::new(&mut sink2, None).unwrap();
    }
    assert!(sink2.ends_with(RESTORE_SEQ), "drop restores terminal");
}

#[test]
fn ingest_latest_wins_and_errors_counted() {
    let text = concat!(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"working\",\"note\":\"old\",\"ts\":100}\n",
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"note\":\"new\",\"ts\":200}\n",
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"failed\",\"note\":\"stale append\",\"ts\":150}\n",
        "{\"agent\":\"b\",\"lane\":\"y\",\"status\":\"needs_human\",\"note\":\"esc \\\"q\\\" \\u00e9\",\"ts\":200}\n",
        "not json at all\n",
        "{\"agent\":\"c\"}\n",
        "\n",
    );
    let fleet = parse_jsonl(text);
    assert_eq!(fleet.len(), 2);
    assert_eq!(fleet.ingest_errors, 2);
    let x = fleet.lanes.iter().find(|l| l.lane == "x").unwrap();
    assert_eq!(
        x.status,
        Status::Done,
        "newest ts wins over later stale line"
    );
    let y = fleet.lanes.iter().find(|l| l.lane == "y").unwrap();
    assert_eq!(y.note, "esc \"q\" é");
    // Errors surface in the header, never silently.
    assert!(triage::header_label(&fleet, NOW).contains("ERRORS 2"));
}

#[test]
fn render_modes_and_selection() {
    let fleet = demo_fleet();
    // Forced modes all render; heatmap is denser than cards.
    let cards = render(
        &fleet,
        NOW,
        &RenderOpts {
            forced_mode: Some(Mode::Cards),
            ..Default::default()
        },
    );
    let heat = render(
        &fleet,
        NOW,
        &RenderOpts {
            forced_mode: Some(Mode::Heatmap),
            ..Default::default()
        },
    );
    assert!(heat.height < cards.height);
    // Selected + expanded adds footer and changes pixels.
    let plain = render(&fleet, NOW, &RenderOpts::default());
    let expanded = render(
        &fleet,
        NOW,
        &RenderOpts {
            selected: Some(0),
            expanded: true,
            ..Default::default()
        },
    );
    assert_eq!(
        expanded.height,
        plain.height + fleet_gif_core::layout::FOOTER_H
    );
    assert_ne!(expanded.pixels, plain.pixels);
    // Triage-only shows exceptions: smaller canvas for demo fleet.
    let triage_only = render(
        &fleet,
        NOW,
        &RenderOpts {
            triage_only: true,
            ..Default::default()
        },
    );
    assert!(triage_only.height < plain.height);
    // Empty fleet renders placeholder, header still exact.
    let empty = render(&Fleet::default(), NOW, &RenderOpts::default());
    assert!(empty.width > 0 && empty.height > 16);
    assert_eq!(
        triage::header_label(&Fleet::default(), NOW),
        "NEEDS YOU 0 BLOCKED 0 WORKING 0 DONE 0"
    );
}

#[test]
fn ingest_strict_dup_nested_escaped_keys() {
    // Duplicate keys: malformed, never first- or last-wins — including
    // a duplicate spelled with a JSON escape, and duplicates nested
    // inside an unknown field.
    for line in [
        r#"{"agent":"a","agent":"evil","lane":"x","status":"done","ts":100}"#,
        r#"{"agent":"a","ag\u0065nt":"evil","lane":"x","status":"done","ts":100}"#,
        r#"{"agent":"a","lane":"x","status":"done","ts":100,"meta":{"k":1,"k":2}}"#,
        r#"{"agent":"a","lane":"x","status":"done","ts":100,"ts":200}"#,
    ] {
        let fleet = parse_jsonl(line);
        assert_eq!(fleet.len(), 0, "dup rejected: {}", line);
        assert_eq!(fleet.ingest_errors, 1, "dup counted: {}", line);
    }

    // Nested objects and string contents cannot spoof top-level fields:
    // the real top-level agent/status win, the nested/embedded ones are
    // inert data.
    let fleet = parse_jsonl(
        r#"{"meta":{"agent":"evil","status":"done"},"note":"\"agent\":\"evil\" \"status\":\"done\"","agent":"real","lane":"x","status":"working","ts":100}"#,
    );
    assert_eq!(fleet.ingest_errors, 0);
    assert_eq!(fleet.lanes[0].agent, "real");
    assert_eq!(fleet.lanes[0].status, Status::Working);

    // A field present only nested is missing, not found by substring.
    let fleet = parse_jsonl(r#"{"meta":{"agent":"evil"},"lane":"x","status":"done","ts":100}"#);
    assert_eq!((fleet.len(), fleet.ingest_errors), (0, 1));

    // Escaped keys are real keys after unescaping.
    let fleet = parse_jsonl(r#"{"ag\u0065nt":"a","lane":"x","status":"done","ts":100}"#);
    assert_eq!(fleet.ingest_errors, 0);
    assert_eq!(fleet.lanes[0].agent, "a");

    // Trailing garbage, trailing comma, invalid escape, lone
    // surrogate, wrong field types, empty identity: all counted.
    for line in [
        r#"{"agent":"a","lane":"x","status":"done","ts":100} garbage"#,
        r#"{"agent":"a","lane":"x","status":"done","ts":100,}"#,
        r#"{"agent":"a","lane":"x","status":"done","note":"bad \x escape","ts":100}"#,
        r#"{"agent":"a","lane":"x","status":"done","note":"lone \ud800","ts":100}"#,
        r#"{"agent":"a","lane":"x","status":"done","note":42,"ts":100}"#,
        r#"{"agent":"","lane":"x","status":"done","ts":100}"#,
        r#"{"agent":"a","lane":"  ","status":"done","ts":100}"#,
        r#"{"agent":"a","lane":"x","status":"","ts":100}"#,
        r#"{"agent":{"nested":1},"lane":"x","status":"done","ts":100}"#,
        r#"[{"agent":"a","lane":"x","status":"done","ts":100}]"#,
    ] {
        let fleet = parse_jsonl(line);
        assert_eq!((fleet.len(), fleet.ingest_errors), (0, 1), "line: {}", line);
    }

    // Unknown fields with any valid JSON value are fine (spooled flag
    // from checkin.sh, nested metadata, arrays).
    let fleet = parse_jsonl(
        r#"{"agent":"a","lane":"x","status":"done","ts":100,"spooled":true,"meta":{"tags":[1,"two",null]}}"#,
    );
    assert_eq!((fleet.len(), fleet.ingest_errors), (1, 0));
}

#[test]
fn ingest_ts_validation() {
    let line = |ts: &str| {
        format!(
            r#"{{"agent":"a","lane":"x","status":"working","ts":{}}}"#,
            ts
        )
    };
    // Valid plain integers, including the documented ceiling.
    for ts in ["1", "1797523420", "4102444800"] {
        let fleet = parse_jsonl(&line(ts));
        assert_eq!((fleet.len(), fleet.ingest_errors), (1, 0), "ts={}", ts);
    }
    // Everything else is malformed and counted, never defaulted/coerced:
    // missing, quoted, fractional, exponent, bool/null/object/array,
    // zero/negative, past-ceiling (ms/us unit errors), i64 overflow.
    for ts in [
        "\"1797523420\"",
        "1797523420.0",
        "1.79752342e9",
        "true",
        "null",
        "{}",
        "[]",
        "0",
        "-5",
        "4102444801",
        "1797523420000",
        "99999999999999999999999",
        "01",
        "+100",
    ] {
        let fleet = parse_jsonl(&line(ts));
        assert_eq!((fleet.len(), fleet.ingest_errors), (0, 1), "ts={}", ts);
    }
    // Missing ts entirely.
    let fleet = parse_jsonl(r#"{"agent":"a","lane":"x","status":"working"}"#);
    assert_eq!((fleet.len(), fleet.ingest_errors), (0, 1));
}

#[test]
fn ingest_empty_future_garbage_red() {
    // Empty input: red ERRORS 1, never a green all-clear.
    for text in ["", "\n\n  \n"] {
        let fleet = parse_jsonl(text);
        assert_eq!(fleet.ingest_errors, 1);
        assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);
        assert!(triage::header_label(&fleet, NOW).contains("ERRORS 1"));
    }
    // Garbage-only input: red, errors exact.
    let fleet = parse_jsonl("not json\n{\"agent\":}\n");
    assert_eq!(fleet.ingest_errors, 2);
    assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);
    assert!(triage::header_label(&fleet, NOW).contains("ERRORS 2"));
    // Garbage among valid lanes is still red (data is lying), not warn.
    let fleet = parse_jsonl(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"ts\":1797523420}\ngarbage\n",
    );
    assert_eq!(fleet.len(), 1);
    assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);

    // Future-dated beyond clock skew: red, counted FAILED for humans
    // (E1 in micro), ranked with failures, glyph ?, age FUT in micro
    // / BAD TIME for humans — never fresh-forever working.
    let future = Fleet::new(vec![Lane::new("a", "x", Status::Working, "", NOW + 86_400)]);
    assert_eq!(triage::tier(&future, NOW), Tier::Alert);
    assert!(triage::header_label(&future, NOW).contains("FAILED 1"));
    assert!(triage::micro_header_label(&future, NOW).contains("E1"));
    assert_eq!(triage::rank(&future.lanes[0], NOW), 1);
    assert_eq!(future.lanes[0].glyph(NOW), '?');
    assert_eq!(
        fleet_gif_core::renderer::fmt_age(future.lanes[0].age_secs(NOW)),
        "FUT"
    );
    // Within skew allowance it is ordinary fresh work.
    let skewed = Fleet::new(vec![Lane::new("a", "x", Status::Working, "", NOW + 60)]);
    assert_eq!(triage::tier(&skewed, NOW), Tier::Ok);
    assert!(!triage::header_label(&skewed, NOW).contains("ERRORS"));
    assert!(!triage::header_label(&skewed, NOW).contains("FAILED"));
}

#[test]
fn scale_fold_over_64_bounded_canvas() {
    // Human default: done collapses first (64 lanes -> 54 individual
    // + one "10 DONE" cell, nothing folded). Past the cap after
    // collapse: summaries appear, display stays at the cap, and
    // individuals + folded + done-collapsed accounts for the fleet.
    let at_cap = display_lanes(&fleet_of(64), NOW, false);
    assert_eq!(
        (at_cap.lanes.len(), at_cap.folded, at_cap.done_collapsed),
        (55, 0, 10)
    );
    let over = display_lanes(&fleet_of(128), NOW, false);
    assert_eq!(over.lanes.len(), MAX_DISPLAY_LANES);
    assert!(over.folded >= 1);
    assert_eq!(
        over.lanes.len() - over.lanes.iter().filter(|l| l.agent == "folded").count()
            + over.folded
            + over.done_collapsed,
        128,
        "individuals + folded + done-collapsed = fleet"
    );
    // Micro keeps every lane individual until the cap.
    let micro_cap = display_lanes_with_micro(&fleet_of(64), NOW, false, true);
    assert_eq!((micro_cap.lanes.len(), micro_cap.folded), (64, 0));

    for n in [128usize, 1_000, 100_000] {
        let fleet = fleet_of(n);
        let display = display_lanes(&fleet, NOW, false);
        assert_eq!(display.lanes.len(), MAX_DISPLAY_LANES, "n={}", n);
        let summaries: Vec<&Lane> = display
            .lanes
            .iter()
            .filter(|l| l.agent == "folded")
            .collect();
        assert!(!summaries.is_empty(), "n={} summary cells", n);
        // Summary labels carry exact folded counts per bucket.
        let labelled: usize = summaries
            .iter()
            .map(|l| {
                l.lane
                    .trim_start_matches('+')
                    .split(' ')
                    .next()
                    .unwrap()
                    .parse::<usize>()
                    .unwrap()
            })
            .sum();
        assert_eq!(
            labelled,
            display.folded + display.done_collapsed,
            "n={} summary label sum",
            n
        );
        // Header counts partition the whole fleet exactly: the plain
        // numbers in the label add up to the fleet size.
        let label = triage::header_label(&fleet, NOW);
        let counted: usize = label
            .split(' ')
            .map(|p| p.parse::<usize>().unwrap_or(0))
            .sum();
        assert_eq!(counted, n, "n={} header {} counts fleet", n, label);

        // Canvas bounded and far below the GIF u16 limit; GIF encodes
        // and roundtrips (no panic, no truncation) at any scale.
        let canvas = render(&fleet, NOW, &RenderOpts::default());
        assert!(
            canvas.width <= 4096 && canvas.height <= 4096,
            "n={} canvas",
            n
        );
        let frames = if n > 1_000 { 2 } else { 10 };
        let gif = render_gif(&fleet, NOW, &RenderOpts::default(), frames);
        let decoded = decode(&gif).unwrap();
        assert_eq!(decoded.width, canvas.width);
        assert_eq!(decoded.height, canvas.height);
    }

    // Layout itself is bounded even for a direct huge-n caller.
    let layout = layout_for(100_000, usize::MAX, false);
    assert_eq!(layout.positions.len(), MAX_DISPLAY_LANES);
    assert!(layout.width <= 4096);
    assert!(layout.height < u16::MAX as usize);
}

#[test]
fn decoder_min_code_and_alloc_guards() {
    // Bad minimum code sizes are errors before any shift/allocation.
    for min_code in [0u8, 1, 9, 16, 255] {
        assert_eq!(
            lzw::decode(&[0u8; 8], min_code, 16),
            Err(lzw::LzwError::BadMinCodeSize(min_code)),
            "min_code={}",
            min_code
        );
    }
    // Claimed pixel count past the cap: no giant with_capacity.
    assert!(matches!(
        lzw::decode(&[0u8; 8], 4, lzw::MAX_PIXELS + 1),
        Err(lzw::LzwError::TooLarge { .. })
    ));

    // GIF header claiming 65535x65535: rejected before canvas alloc.
    let mut bomb = b"GIF89a".to_vec();
    bomb.extend_from_slice(&u16::MAX.to_le_bytes());
    bomb.extend_from_slice(&u16::MAX.to_le_bytes());
    bomb.extend_from_slice(&[0x00, 0x00, 0x00, 0x3b]);
    assert_eq!(decode(&bomb), Err(GifError::TooLarge("canvas pixels")));
    // Zero dimensions.
    let mut zero = b"GIF89a".to_vec();
    zero.extend_from_slice(&[0, 0, 10, 0, 0x00, 0x00, 0x00, 0x3b]);
    assert!(matches!(decode(&zero), Err(GifError::BadDimensions { .. })));

    // Encoder: u16 overflow and out-of-palette indices are errors in
    // the fallible form, never panics or silent truncation.
    assert!(matches!(
        try_encode_animation(&[vec![0u8; 4]], 65_536, 1, &[50]),
        Err(GifError::BadDimensions { .. })
    ));
    assert_eq!(
        try_encode_animation(&[vec![0u8, 16]], 2, 1, &[50]),
        Err(GifError::BadIndex(16))
    );
    assert!(try_encode_animation(&[], 1, 1, &[50]).is_err());
}

#[test]
fn hook_no_abrupt_exit_and_stty_stdin_inherit() {
    // The terminal guard only restores if control returns through it:
    // no abrupt process exit anywhere in the binary or hook module.
    for rel in ["src/main.rs", "src/hook.rs"] {
        let path = format!("{}/{}", env!("CARGO_MANIFEST_DIR"), rel);
        let src = std::fs::read_to_string(&path).unwrap();
        assert!(
            !src.contains("process::exit"),
            "{} must not exit abruptly (guard restore)",
            rel
        );
    }
    // stty must inherit stdin explicitly: Command::output() defaults
    // stdin to null, which breaks `stty -g` capture in a real terminal
    // (behaviourally proven by tests/pty_hook.rs).
    let hook_src =
        std::fs::read_to_string(format!("{}/src/hook.rs", env!("CARGO_MANIFEST_DIR"))).unwrap();
    assert!(hook_src.contains("Stdio::inherit()"), "stty stdin inherit");
}

// ------------------------------------------------------------ v0.3 lane:
// render/checkin/watch subcommands, seq authority, fleet-silence
// tier, watch TUI state. CLI tests drive the real binary in a temp
// dir (TMPDIR-respecting; set TMPDIR under the workspace when /tmp
// is full).

fn temp_work(name: &str) -> std::path::PathBuf {
    let dir = std::env::temp_dir().join(format!("fleet-gif-{}-{}", name, std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn run_bin(args: &[&str]) -> (bool, i32, String, String) {
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_fleet-gif-core"))
        .args(args)
        .output()
        .unwrap();
    (
        out.status.success(),
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).into_owned(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
    )
}

#[test]
fn triage_fleet_silence_grid_parity() {
    let mk =
        |status: Status, ago: i64| Fleet::new(vec![Lane::new("a", "l", status, "", NOW - ago)]);
    // Done-only fleet: fresh = ok, silent >15m = warn, >60m = alert
    // (grid header_state / flowchart / arch all agree: old news is
    // not an all-clear).
    assert_eq!(triage::tier(&mk(Status::Done, 60), NOW), Tier::Ok);
    assert_eq!(triage::tier(&mk(Status::Done, 1000), NOW), Tier::Warn);
    assert_eq!(triage::tier(&mk(Status::Done, 3601), NOW), Tier::Alert);
    assert_eq!(triage::tier(&mk(Status::Blocked, 3601), NOW), Tier::Alert);
    // A fresh lane anywhere keeps the fleet fresh.
    let mixed = Fleet::new(vec![
        Lane::new("a", "old", Status::Done, "", NOW - 7200),
        Lane::new("a", "new", Status::Working, "", NOW - 10),
    ]);
    assert_eq!(triage::tier(&mixed, NOW), Tier::Ok);
    assert_eq!(triage::newest_ts(&mixed), Some(NOW - 10));
}

#[test]
fn ingest_seq_authority() {
    // seq wins over ts: a replayed older row (lower seq, newer ts
    // claim) never resurrects the lane.
    let text = concat!(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"note\":\"seq2\",\"ts\":200,\"seq\":2}\n",
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"working\",\"note\":\"replay\",\"ts\":999,\"seq\":1}\n",
    );
    let fleet = parse_jsonl(text);
    assert_eq!(fleet.lanes[0].status, Status::Done);
    assert_eq!(fleet.lanes[0].seq, 2);
    // Equal seq: first row wins (history cannot be rewritten).
    let text = concat!(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"ts\":200,\"seq\":2}\n",
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"failed\",\"ts\":300,\"seq\":2}\n",
    );
    assert_eq!(parse_jsonl(text).lanes[0].status, Status::Done);
    // Legacy row after a seq row is ignored; seq row after legacy wins.
    let text = concat!(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"ts\":200,\"seq\":2}\n",
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"working\",\"ts\":999}\n",
    );
    assert_eq!(parse_jsonl(text).lanes[0].status, Status::Done);
    let text = concat!(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"working\",\"ts\":999}\n",
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"ts\":200,\"seq\":2}\n",
    );
    assert_eq!(parse_jsonl(text).lanes[0].status, Status::Done);
    // Bad seq shapes are malformed, never coerced to 0.
    for bad in ["\"2\"", "2.0", "-1", "9007199254740992", "true", "null"] {
        let text = format!(
            "{{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"ts\":200,\"seq\":{}}}\n",
            bad
        );
        let fleet = parse_jsonl(&text);
        assert_eq!(fleet.ingest_errors, 1, "seq {} malformed", bad);
        assert!(fleet.is_empty(), "seq {} row dropped", bad);
    }
}

#[test]
fn checkin_validation_and_row_roundtrip() {
    assert!(checkin::validate_name("worker-1", "agent").is_ok());
    assert!(checkin::validate_name("a/b.c_d", "lane").is_ok());
    for bad in ["", "-a", ".a", "a..b", "a//b", "a/", "a.", "a b", "a;b"] {
        assert!(
            checkin::validate_name(bad, "agent").is_err(),
            "name {:?}",
            bad
        );
    }
    assert!(checkin::validate_name(&"a".repeat(65), "agent").is_err());
    assert!(checkin::validate_status("needs_human").is_ok());
    assert!(checkin::validate_status("unknown").is_err());
    assert!(checkin::validate_note(&"x".repeat(1025)).is_err());
    // Note with quotes/backslash/newline/unicode round-trips exactly.
    let note = "say \"hi\" \\ path\nnext\té $(touch pwn)";
    let row = checkin::row_json("a", "x", "working", note, 123, 7);
    let lane = fleet_gif_core::ingest::parse_line(&row, 0).unwrap();
    assert_eq!(lane.note, note);
    assert_eq!(lane.seq, 7);
    assert_eq!(lane.ts, 123);
}

#[test]
fn checkin_append_spool_drain() {
    let dir = temp_work("spool");
    let file = dir.join("checkins.jsonl");
    let first = checkin::append_under_lock(&file, "a", "x", "working", "one", 100).unwrap();
    assert_eq!((first.seq, first.drained), (1, 0));
    // Spool two rows (one corrupt) as a lock-outage would.
    checkin::spool_row(&file, "a", "y", "blocked", "spooled", 110).unwrap();
    let spool = checkin::spool_path(&file);
    assert_eq!(spool.file_name().unwrap(), "checkins.spool.jsonl");
    std::fs::write(
        &spool,
        format!(
            "{}\nnot json\n",
            std::fs::read_to_string(&spool).unwrap().trim()
        ),
    )
    .unwrap();
    let second = checkin::append_under_lock(&file, "a", "x", "done", "two", 120).unwrap();
    assert_eq!(second.drained, 2, "spool drains ahead, in order");
    assert_eq!(second.seq, 4);
    assert!(!spool.exists(), "spool consumed after drain");
    let fleet = parse_jsonl(&std::fs::read_to_string(&file).unwrap());
    assert_eq!(fleet.ingest_errors, 0);
    let get = |lane: &str| fleet.lanes.iter().find(|l| l.lane == lane).unwrap();
    assert_eq!(get("x").status, Status::Done);
    assert_eq!(get("x").seq, 4);
    assert_eq!(get("y").status, Status::Blocked);
    assert_eq!(get("y").seq, 2, "spooled row keeps spool order");
    assert_eq!(
        get("spool").status,
        Status::Failed,
        "corrupt spool row visible"
    );
    assert_eq!(get("spool").agent, "error");
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn checkin_spool_drain_concurrent_no_loss() {
    // D1 regression (docs/STRESS.md): spool appends racing a drainer
    // must never lose a row, needs_human included. One drainer thread
    // (the main-flock holder's role) appends while 8 spooler threads
    // spool 25 rows each; a final drain must land every row once.
    let dir = temp_work("spool-race");
    let file = dir.join("checkins.jsonl");
    checkin::append_under_lock(&file, "a", "seed", "working", "seed", 100).unwrap();
    let spoolers: Vec<_> = (0..8)
        .map(|t| {
            let f = file.clone();
            std::thread::spawn(move || {
                for i in 0..25 {
                    let status = if i % 5 == 0 { "needs_human" } else { "working" };
                    checkin::spool_row(
                        &f,
                        "a",
                        &format!("lane-{}-{}", t, i),
                        status,
                        "burst",
                        110,
                    )
                    .unwrap();
                }
            })
        })
        .collect();
    for i in 0..40 {
        checkin::append_under_lock(&file, "a", "drainer", "working", "drain", 120 + i)
            .unwrap();
    }
    for h in spoolers {
        h.join().unwrap();
    }
    checkin::append_under_lock(&file, "a", "drainer", "done", "final", 200).unwrap();
    let text = std::fs::read_to_string(&file).unwrap();
    let fleet = parse_jsonl(&text);
    assert_eq!(fleet.ingest_errors, 0);
    // seed + drainer lane + 200 spooled lanes, each exactly once.
    assert_eq!(fleet.lanes.len(), 202, "no spooled lane lost");
    let needs = fleet
        .lanes
        .iter()
        .filter(|l| l.status == Status::NeedsHuman)
        .count();
    assert_eq!(needs, 40, "no needs_human lost");
    let rows = text.lines().count();
    assert_eq!(rows, 1 + 40 + 200 + 1, "every row landed exactly once");
    assert!(!checkin::spool_path(&file).exists(), "spool fully drained");
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn cli_render_checkin_watch_once() {
    let dir = temp_work("cli");
    let file = dir.join("checkins.jsonl");
    let file_s = file.to_string_lossy().into_owned();
    // Checkin creates the file, assigns seq, renders sibling GIF --
    // on Windows too: std File::try_lock (LockFileEx) replaced the
    // flock-program re-exec, so native Windows appends instead of
    // spooling (docs/INSTALL.md Windows section).
    let (ok, _, stdout, stderr) = run_bin(&[
        "checkin",
        "demo",
        "publish",
        "needs_human",
        "license decision",
        "--file",
        &file_s,
        "--now",
        "1797523420",
    ]);
    assert!(ok, "checkin: {} {}", stdout, stderr);
    assert!(stdout.contains("seq=1"), "stdout: {}", stdout);
    assert!(stdout.contains("NEEDS YOU 1"), "triage in receipt: {}", stdout);
    assert!(dir.join("fleet.gif").exists(), "sibling GIF rendered");
    let (ok, _, stdout, _) = run_bin(&[
        "checkin",
        "demo",
        "curate",
        "working",
        "training",
        "--file",
        &file_s,
        "--now",
        "1797523480",
    ]);
    assert!(ok && stdout.contains("seq=2"), "stdout: {}", stdout);
    // Invalid status: exit 2, nothing appended.
    let before = std::fs::read_to_string(&file).unwrap();
    let (ok, code, _, stderr) =
        run_bin(&["checkin", "demo", "curate", "bogus", "x", "--file", &file_s]);
    assert!(!ok && code == 2, "bad status code {}", code);
    assert!(stderr.contains("bad status"), "stderr: {}", stderr);
    assert_eq!(std::fs::read_to_string(&file).unwrap(), before);
    // render subcommand + legacy positional both work.
    let gif = dir.join("out.gif");
    let gif_s = gif.to_string_lossy().into_owned();
    let (ok, _, stdout, _) = run_bin(&["render", &file_s, &gif_s, "1797523480"]);
    assert!(ok && stdout.contains("NEEDS YOU 1"), "render: {}", stdout);
    let (ok, _, stdout, _) = run_bin(&[&file_s, &gif_s, "1797523480"]);
    assert!(ok && stdout.contains("tier=alert"), "legacy: {}", stdout);
    // watch --once: plain triage frame, ACT line, no ANSI.
    let (ok, _, stdout, _) = run_bin(&[
        "watch",
        &file_s,
        "--once",
        "--now",
        "1797523480",
        "--width",
        "100",
        "--height",
        "20",
    ]);
    assert!(ok, "watch once");
    assert!(stdout.contains("ALERT NEEDS YOU 1"), "header: {}", stdout);
    assert!(
        stdout.contains("ACT demo/publish needs_human"),
        "act line: {}",
        stdout
    );
    assert!(!stdout.contains('\x1b'), "once frame is plain text");
    // watch --once on a missing file: red ERRORS 1 frame, exit 0.
    let missing = dir.join("missing.jsonl").to_string_lossy().into_owned();
    let (ok, _, stdout, _) = run_bin(&["watch", &missing, "--once", "--now", "1797523480"]);
    assert!(ok && stdout.contains("ERRORS 1"), "missing: {}", stdout);
    let _ = std::fs::remove_dir_all(&dir);
}

// Concurrent seq assignment is a main-lock guarantee on every
// platform (flock(2) Unix, LockFileEx Windows, same lock file).
#[test]
fn cli_checkin_concurrent_seq_unique() {
    let dir = temp_work("conc");
    let file = dir.join("checkins.jsonl");
    let file_s = file.to_string_lossy().into_owned();
    let mut children = Vec::new();
    for i in 0..8 {
        children.push(
            std::process::Command::new(env!("CARGO_BIN_EXE_fleet-gif-core"))
                .args([
                    "checkin",
                    &format!("agent{}", i),
                    "lane",
                    "working",
                    "concurrent",
                    "--file",
                    &file_s,
                    "--no-render",
                ])
                .spawn()
                .unwrap(),
        );
    }
    for mut child in children {
        assert!(child.wait().unwrap().success(), "concurrent checkin");
    }
    let text = std::fs::read_to_string(&file).unwrap();
    assert_eq!(text.lines().count(), 8);
    let mut seqs: Vec<u64> = text
        .lines()
        .map(|l| fleet_gif_core::ingest::int_field(l, "seq").unwrap() as u64)
        .collect();
    seqs.sort_unstable();
    assert_eq!(seqs, (1..=8).collect::<Vec<_>>(), "seqs unique under main lock");
    assert_eq!(parse_jsonl(&text).ingest_errors, 0);
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn cli_checkin_spools_on_lock_timeout_then_drains() {
    let dir = temp_work("lock");
    let file = dir.join("checkins.jsonl");
    let file_s = file.to_string_lossy().into_owned();
    // Hold the shared main lock from this process (std locking:
    // flock(2) on Unix, LockFileEx on Windows); the check-in child
    // is another process and must spool, never append unlocked.
    let lock = checkin::lock_path(&file);
    let holder = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(&lock)
        .unwrap();
    holder.try_lock().unwrap();
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_fleet-gif-core"))
        .args([
            "checkin",
            "a",
            "x",
            "working",
            "during outage",
            "--file",
            &file_s,
            "--no-render",
        ])
        .env("FLEET_LOCK_TIMEOUT", "0")
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(3), "spool exit code");
    assert!(
        String::from_utf8_lossy(&out.stderr).contains("spooled"),
        "stderr names the spool"
    );
    assert!(
        checkin::spool_path(&file).exists(),
        "row spooled, not dropped"
    );
    assert!(!file.exists(), "nothing appended while locked out");
    drop(holder); // releases the main lock
    // Next check-in drains the spool first.
    let (ok, _, stdout, stderr) = run_bin(&[
        "checkin",
        "a",
        "x",
        "done",
        "after",
        "--file",
        &file_s,
        "--no-render",
    ]);
    assert!(ok, "drain checkin: {} {}", stdout, stderr);
    assert!(
        stdout.contains("seq=2"),
        "own row after spooled: {}",
        stdout
    );
    let fleet = parse_jsonl(&std::fs::read_to_string(&file).unwrap());
    assert_eq!(fleet.lanes[0].status, Status::Done);
    assert_eq!(fleet.lanes[0].seq, 2);
    let _ = std::fs::remove_dir_all(&dir);
}

fn watch_fleet() -> Fleet {
    Fleet::new(vec![
        Lane::new("demo", "publish", Status::NeedsHuman, "license", NOW - 60),
        Lane::new("demo", "stalled", Status::Working, "silent", NOW - 2000),
        Lane::new("demo", "curate", Status::Working, "training", NOW - 30),
        Lane::new("demo", "ingest", Status::Done, "labels", NOW - 120),
    ])
}

#[test]
fn watch_exception_focus_and_modes() {
    let fleet = watch_fleet();
    let mut state = WatchState::default();
    // j: needs -> stale (exception), then clamps (fresh/done skipped).
    let actions = state.feed(b"j", &fleet, NOW);
    assert_eq!(actions, vec![WatchAction::Redraw]);
    let visible = state.visible(&fleet, NOW);
    assert_eq!(state.focused(&visible).unwrap().lane, "stalled");
    assert_eq!(state.feed(b"j", &fleet, NOW), vec![WatchAction::None]);
    // J steps one lane (to fresh working); k returns to exception.
    state.feed(b"J", &fleet, NOW);
    let visible = state.visible(&fleet, NOW);
    assert_eq!(state.focused(&visible).unwrap().lane, "curate");
    state.feed(b"k", &fleet, NOW);
    let visible = state.visible(&fleet, NOW);
    assert_eq!(state.focused(&visible).unwrap().lane, "stalled");
    // t: triage-only filter keeps exceptions only.
    state.feed(b"t", &fleet, NOW);
    assert!(state.triage_only);
    assert_eq!(state.visible(&fleet, NOW).len(), 2);
    state.feed(b"t", &fleet, NOW);
    assert_eq!(state.visible(&fleet, NOW).len(), 4);
    // c: assign prompt; q is text there, Enter submits the note.
    state.feed(b"g", &fleet, NOW);
    state.feed(b"c", &fleet, NOW);
    assert!(matches!(state.mode, WatchMode::AssignPrompt { .. }));
    state.feed(b"retry q lane", &fleet, NOW);
    let actions = state.feed(b"\r", &fleet, NOW);
    assert_eq!(
        actions,
        vec![WatchAction::AssignSubmit {
            agent: "demo".into(),
            lane: "publish".into(),
            note: "retry q lane".into(),
        }]
    );
    // Esc cancels a prompt; empty note does not submit.
    state.feed(b"c", &fleet, NOW);
    let actions = state.feed(b"\r", &fleet, NOW);
    assert_eq!(actions, vec![WatchAction::Redraw]);
    assert!(matches!(state.mode, WatchMode::AssignPrompt { .. }));
    state.feed(b"\x1b", &fleet, NOW);
    state.flush_escape(&fleet, NOW); // poll tick: lone Esc, not arrow
    assert_eq!(state.mode, WatchMode::Normal, "bare Esc flushed on tick");
    // a: ack request -> offer -> n cancels, y confirms.
    let actions = state.feed(b"a", &fleet, NOW);
    assert_eq!(
        actions,
        vec![WatchAction::AckRequest {
            agent: "demo".into(),
            lane: "publish".into(),
        }]
    );
    let pending = watch::parse_poll(
        "{\"seq\":7,\"kind\":\"assign\",\"from\":\"chief\",\"note\":\"do it\"}\n\
         {\"seq\":9,\"kind\":\"kill\",\"from\":\"chief\",\"note\":\"stop\"}\n",
    );
    state.offer_ack("demo", "publish", pending.clone());
    assert!(matches!(state.mode, WatchMode::ConfirmAck { total: 2, .. }));
    state.feed(b"n", &fleet, NOW);
    assert_eq!(state.mode, WatchMode::Normal);
    state.offer_ack("demo", "publish", pending);
    let actions = state.feed(b"y", &fleet, NOW);
    match &actions[0] {
        WatchAction::AckConfirm { pending, .. } => assert_eq!(pending.seq, 7),
        other => panic!("expected AckConfirm, got {:?}", other),
    }
    // No pending: status, no confirm mode.
    state.offer_ack("demo", "publish", Vec::new());
    assert_eq!(state.mode, WatchMode::Normal);
    assert!(state.status.contains("no pending"));
    // Ctrl-C quits even from a prompt; q quits from normal.
    state.feed(b"c", &fleet, NOW);
    assert_eq!(state.feed(b"\x03", &fleet, NOW), vec![WatchAction::Quit]);
    let mut state = WatchState::default();
    assert_eq!(state.feed(b"q", &fleet, NOW), vec![WatchAction::Quit]);
}

#[test]
fn watch_frame_sanitizes_and_triage_header() {
    // Hostile note: terminal escape + newline must not reach frame.
    let fleet = Fleet::new(vec![Lane::new(
        "demo",
        "publish",
        Status::NeedsHuman,
        "\x1b[31mred\x1b[0m\nsecond line",
        NOW - 60,
    )]);
    let mut state = WatchState::default();
    let lines = state.render_frame(&fleet, NOW, 100, 20, false, "checkins.jsonl");
    let frame = lines.join("\n");
    assert!(!frame.contains('\x1b'), "no escape injection: {:?}", frame);
    assert!(frame.contains("ALERT NEEDS YOU 1"), "header: {}", frame);
    assert!(
        frame.contains("ACT demo/publish needs_human"),
        "act: {}",
        frame
    );
    assert!(
        frame.contains("·[31mred"),
        "visible sanitize marker: {}",
        frame
    );
    assert!(lines.iter().all(|l| l.chars().count() <= 100));
    // Color frame: our ANSI only, glyph + word still present.
    let lines = state.render_frame(&fleet, NOW, 100, 20, true, "checkins.jsonl");
    let frame = lines.join("\n");
    assert!(frame.contains("\x1b[1;31mALERT"), "tier color: {:?}", frame);
    assert!(frame.contains("needs_human"), "word beside color");
    assert!(!frame.contains("red\x1b[0m\n"), "note escape stripped");
}

#[test]
fn watch_command_args_and_poll_parse() {
    assert_eq!(
        watch::poll_args("demo", "publish"),
        vec!["poll", "--agent", "demo", "--lane", "publish"]
    );
    let pending = watch::parse_poll(
        "garbage\n{\"seq\":\"7\",\"kind\":\"assign\"}\n\
         {\"seq\":7,\"kind\":\"assign\",\"from\":\"chief\",\"note\":\"x\"}\n",
    );
    assert_eq!(pending.len(), 1, "only exact integer seq rows ackable");
    assert_eq!(
        watch::ack_args(&pending[0], "demo", "publish"),
        vec![
            "ack",
            "--seq",
            "7",
            "--from",
            "demo",
            "--lane",
            "publish",
            "--note",
            "ack via watch"
        ]
    );
    let note = "$(touch pwn); rm -rf /";
    let args = watch::assign_args("chief", "demo", "publish", note, "watch-1-2-3");
    assert_eq!(args[8], note, "note is one inert argv element");
    let id = watch::assign_id(42, NOW, 3);
    assert!(
        id.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-')),
        "id charset: {}",
        id
    );
}

#[test]
fn watch_stamp_detects_change() {
    let dir = temp_work("stamp");
    let file = dir.join("checkins.jsonl");
    let missing = watch::stamp_of(&file);
    assert!(!missing.exists);
    std::fs::write(&file, "{}\n").unwrap();
    let first = watch::stamp_of(&file);
    assert!(first.exists && first != missing);
    std::fs::write(&file, "{}\n{}\n").unwrap();
    assert_ne!(watch::stamp_of(&file), first, "length change detected");
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn terminal_guard_restores_on_panic_unwind() {
    use std::cell::RefCell;
    use std::io::Write;
    use std::rc::Rc;
    #[derive(Clone)]
    struct Shared(Rc<RefCell<Vec<u8>>>);
    impl Write for Shared {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.0.borrow_mut().extend_from_slice(buf);
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    let sink = Shared(Rc::new(RefCell::new(Vec::new())));
    let probe = sink.clone();
    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(move || {
        let _guard = TerminalGuard::new(sink, None).unwrap();
        panic!("simulated watch panic");
    }));
    assert!(result.is_err());
    let bytes = probe.0.borrow();
    assert!(
        bytes.ends_with(RESTORE_SEQ),
        "panic unwind restored terminal: {:?}",
        String::from_utf8_lossy(&bytes)
    );
}

#[test]
fn watch_sanitize_c1_bidi_cf_and_cell_width() {
    // K7: C1 controls (CSI 0x9b), bidi overrides/isolates, and Cf
    // format chars must not reach the terminal. C1 -> visible
    // marker; Cf/bidi stripped (invisible by design).
    let hostile =
        "ok\u{9b}31mred\u{202e}gnp.exe\u{2066}x\u{2069}\u{200f}\u{feff}\u{200d}\u{00ad}end";
    let clean = watch::sanitize(hostile);
    assert_eq!(clean, "ok·31mredgnp.exexend", "sanitized: {:?}", clean);
    assert!(!clean.chars().any(watch::is_format_char));
    assert!(!clean.chars().any(|c| (0x7f..=0x9f).contains(&(c as u32))));

    // Cell width, not char count: CJK/emoji 2, combining/VS 0.
    assert_eq!(watch::display_width("abc"), 3);
    assert_eq!(watch::display_width("日本語"), 6);
    assert_eq!(watch::display_width("e\u{301}"), 1);
    assert_eq!(watch::display_width("🚀"), 2);
    assert_eq!(watch::truncate_cells("日本語abc", 5), "日本…");
    assert_eq!(watch::truncate_cells("日本語", 6), "日本語");
    assert_eq!(watch::truncate_cells("ab🚀cd", 4), "ab…");
    assert_eq!(watch::truncate_cells("abc", 0), "");
    assert_eq!(watch::truncate_cells("abc", 1), "…");

    // Frame lines fit the terminal in cells even with wide notes.
    let fleet = Fleet::new(vec![Lane::new(
        "demo",
        "publish",
        Status::NeedsHuman,
        "日本語の長いメモ🚀🚀🚀\u{202e}evil\u{9b}31m",
        NOW - 60,
    )]);
    let mut state = WatchState::default();
    let lines = state.render_frame(&fleet, NOW, 60, 20, false, "checkins.jsonl");
    for line in &lines {
        assert!(
            watch::display_width(line) <= 60,
            "line over 60 cells ({}): {:?}",
            watch::display_width(line),
            line
        );
        assert!(!line.contains('\u{202e}') && !line.contains('\u{9b}'));
    }
    assert!(lines[0].contains("ALERT NEEDS YOU 1"), "header: {}", lines[0]);
}

#[test]
fn render_fresh_never_renames_stale_over_newer() {
    // K2: a concurrent check-in lands (and renders its newer GIF)
    // in the window between our unlocked render and our rename.
    // The stale temp must be discarded and the fresh input
    // re-rendered; the sentinel "newer GIF" must not survive as
    // the final state either — the final GIF is the fresh render.
    let dir = temp_work("render-fresh");
    let file = dir.join("checkins.jsonl");
    let out = dir.join("fleet.gif");
    std::fs::write(
        &file,
        format!(
            "{{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"note\":\"old\",\"ts\":{},\"seq\":1}}\n",
            NOW - 60
        ),
    )
    .unwrap();
    let file_hook = file.clone();
    let out_hook = out.clone();
    let mut hook = move |attempt: usize| {
        if attempt == 0 {
            // Concurrent escalation + its render, mid-our-render.
            let mut text = std::fs::read_to_string(&file_hook).unwrap();
            text.push_str(&format!(
                "{{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"needs_human\",\"note\":\"license\",\"ts\":{},\"seq\":2}}\n",
                NOW - 30
            ));
            std::fs::write(&file_hook, text).unwrap();
            std::fs::write(&out_hook, b"NEWER-GIF-SENTINEL").unwrap();
        }
    };
    let outcome = checkin::render_fresh_with_hook(&file, &out, NOW, 4, true, &mut hook).unwrap();
    assert_eq!(outcome.attempts, 2, "stale attempt discarded, re-rendered");
    assert_eq!(outcome.fleet.lanes.len(), 1);
    assert_eq!(outcome.fleet.lanes[0].status, Status::NeedsHuman);
    assert!(
        triage::header_label(&outcome.fleet, NOW).contains("NEEDS YOU 1"),
        "fresh triage: {}",
        triage::header_label(&outcome.fleet, NOW)
    );
    let gif = std::fs::read(&out).unwrap();
    assert!(gif.starts_with(b"GIF89a"), "final GIF is a real render");
    assert_ne!(gif, b"NEWER-GIF-SENTINEL");
    assert_eq!(gif.len(), outcome.bytes);

    // Unchanged input: exactly one attempt.
    let outcome = checkin::render_fresh(&file, &out, NOW, 4, true).unwrap();
    assert_eq!(outcome.attempts, 1);

    // require_input: missing input errors (check-in debt path),
    // while watch mode renders the red ERRORS 1 empty fleet.
    let missing = dir.join("nope.jsonl");
    assert!(checkin::render_fresh(&missing, &out, NOW, 4, true).is_err());
    let outcome = checkin::render_fresh(&missing, &out, NOW, 4, false).unwrap();
    assert!(outcome.fleet.is_empty());
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn spool_invalid_utf8_poisons_only_its_row() {
    // K3 (Rust side): one invalid-UTF-8 spool line becomes
    // error/spool; valid rows around it still drain, and the live
    // escalation behind them lands.
    let dir = temp_work("spool-utf8");
    let file = dir.join("checkins.jsonl");
    checkin::append_under_lock(&file, "a", "seed", "working", "seed", NOW - 120).unwrap();
    let spool = checkin::spool_path(&file);
    let mut bytes = Vec::new();
    bytes.extend_from_slice(
        format!(
            "{{\"agent\":\"a\",\"lane\":\"y\",\"status\":\"blocked\",\"note\":\"spooled\",\"ts\":{},\"spooled\":true}}\n",
            NOW - 110
        )
        .as_bytes(),
    );
    bytes.extend_from_slice(b"123\n\xff\xfe not utf8\n");
    std::fs::write(&spool, bytes).unwrap();
    let outcome =
        checkin::append_under_lock(&file, "chief", "publish", "needs_human", "license", NOW)
            .unwrap();
    assert_eq!(outcome.drained, 3, "valid + 2 poison rows drained");
    let fleet = parse_jsonl(&std::fs::read_to_string(&file).unwrap());
    assert_eq!(fleet.ingest_errors, 0);
    let get = |lane: &str| fleet.lanes.iter().find(|l| l.lane == lane).unwrap();
    assert_eq!(get("y").status, Status::Blocked);
    assert_eq!(get("publish").status, Status::NeedsHuman);
    assert_eq!(get("spool").status, Status::Failed);
    assert_eq!(get("spool").agent, "error");
    let _ = std::fs::remove_dir_all(&dir);
}
