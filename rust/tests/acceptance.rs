//! Acceptance tests for fleet-gif-core.
//!
//! Covers the contract: zero dependencies, GIF roundtrip through our
//! own decoder (<=15 KB for a 10-frame demo fleet), adaptive layout at
//! 1/6/12/24/64 lanes, hook state restore, triage tiers, truncation
//! widths, dirty-rect deltas with disposal=1, JSONL ingest.

// Manual div_ceil spelling: rustc >= 1.70 floor (see src/lib.rs).
#![allow(clippy::manual_div_ceil)]

use fleet_gif_core::font;
use fleet_gif_core::gif::{
    decode, delta_frames, dirty_rect, encode_animation, lzw, try_encode_animation, GifError,
};
use fleet_gif_core::hook::{parse_keys, Action, HookState, Key, TerminalGuard, RESTORE_SEQ};
use fleet_gif_core::ingest::parse_jsonl;
use fleet_gif_core::layout::{layout_for, Mode};
use fleet_gif_core::model::{Fleet, Lane, Status};
use fleet_gif_core::renderer::{display_lanes, render, render_gif, RenderOpts, MAX_DISPLAY_LANES};
use fleet_gif_core::triage::{self, Tier};

const NOW: i64 = 1_797_523_420;

fn demo_fleet() -> Fleet {
    let text = include_str!("../../examples/checkins.jsonl");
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
    // assets/demo.gif was produced by the existing fleet-gif, not by
    // this crate: decoding it cross-validates the LZW/block reader.
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../assets/demo.gif");
    let bytes = std::fs::read(path).expect("assets/demo.gif exists");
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
            gif.len() <= 20 * 1024,
            "n={} 10-phase GIF {}B exceeds 20KB",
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
        // Rendering at this size works and matches layout dims.
        let canvas = render(&fleet_of(n), NOW, &RenderOpts::default());
        assert!(canvas.width >= layout.width);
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
    // 1234 done lanes: header must read D1234 in full, canvas widens.
    let mut lanes: Vec<Lane> = (0..1234)
        .map(|i| Lane::new("a", &format!("l{}", i), Status::Done, "", NOW))
        .collect();
    lanes.push(Lane::new("a", "help", Status::NeedsHuman, "", NOW));
    let fleet = Fleet::new(lanes);
    let label = triage::header_label(&fleet, NOW);
    assert!(label.contains("D1234"), "exact count in label: {}", label);
    assert!(label.contains("!1"), "label: {}", label);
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
    assert_eq!(triage::header_label(&fleet, NOW), "!1 F1 B1 W3 D2");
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
    assert!(triage::header_label(&fleet, NOW).contains("E2"));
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
    assert_eq!(triage::header_label(&Fleet::default(), NOW), "!0 B0 W0 D0");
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
    // Empty input: red E1, never a green all-clear.
    for text in ["", "\n\n  \n"] {
        let fleet = parse_jsonl(text);
        assert_eq!(fleet.ingest_errors, 1);
        assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);
        assert!(triage::header_label(&fleet, NOW).contains("E1"));
    }
    // Garbage-only input: red, errors exact.
    let fleet = parse_jsonl("not json\n{\"agent\":}\n");
    assert_eq!(fleet.ingest_errors, 2);
    assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);
    assert!(triage::header_label(&fleet, NOW).contains("E2"));
    // Garbage among valid lanes is still red (data is lying), not warn.
    let fleet = parse_jsonl(
        "{\"agent\":\"a\",\"lane\":\"x\",\"status\":\"done\",\"ts\":1797523420}\ngarbage\n",
    );
    assert_eq!(fleet.len(), 1);
    assert_eq!(triage::tier(&fleet, NOW), Tier::Alert);

    // Future-dated beyond clock skew: red, counted in En, ranked with
    // failures, glyph ?, age FUT — never fresh-forever working.
    let future = Fleet::new(vec![Lane::new("a", "x", Status::Working, "", NOW + 86_400)]);
    assert_eq!(triage::tier(&future, NOW), Tier::Alert);
    assert!(triage::header_label(&future, NOW).contains("E1"));
    assert_eq!(triage::rank(&future.lanes[0], NOW), 1);
    assert_eq!(future.lanes[0].glyph(NOW), '?');
    assert_eq!(
        fleet_gif_core::renderer::fmt_age(future.lanes[0].age_secs(NOW)),
        "FUT"
    );
    // Within skew allowance it is ordinary fresh work.
    let skewed = Fleet::new(vec![Lane::new("a", "x", Status::Working, "", NOW + 60)]);
    assert_eq!(triage::tier(&skewed, NOW), Tier::Ok);
    assert!(!triage::header_label(&skewed, NOW).contains('E'));
}

#[test]
fn scale_fold_over_64_bounded_canvas() {
    // At the cap: no folding. One past it: summaries appear, display
    // stays at the cap, folded count is exact.
    let at_cap = display_lanes(&fleet_of(64), NOW, false);
    assert_eq!((at_cap.lanes.len(), at_cap.folded), (64, 0));
    let over = display_lanes(&fleet_of(65), NOW, false);
    assert_eq!(over.lanes.len(), MAX_DISPLAY_LANES);
    assert!(over.folded >= 1);
    assert_eq!(
        over.lanes.len() - over.lanes.iter().filter(|l| l.agent == "folded").count() + over.folded,
        65,
        "individuals + folded = fleet"
    );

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
        assert_eq!(labelled, display.folded, "n={} folded label sum", n);
        // Header counts still describe the whole fleet exactly.
        let label = triage::header_label(&fleet, NOW);
        let counted: usize = label
            .split(' ')
            .map(|p| p[1..].parse::<usize>().unwrap_or(0))
            .sum();
        assert!(counted >= n, "n={} header {} counts fleet", n, label);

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
