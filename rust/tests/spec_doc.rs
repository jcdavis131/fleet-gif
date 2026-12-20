//! Doc spec (GIF89a + JSONL) steals: palette, transparent delta,
//! aliases, tailer, synthetic. Existing strict parser/decoder remain.
use fleet_gif_core::gif::palette::Palette;
use fleet_gif_core::gif::{decode, try_encode_animation, try_encode_animation_palette};
use fleet_gif_core::ingest::*;
use fleet_gif_core::model::Status;

#[test]
fn palette_sizes_nearest_and_typo_fix() {
    for (n, power) in [(3, 4), (16, 4), (17, 5), (32, 5), (33, 6), (64, 6)] {
        let p = Palette::from_colors(vec![[9, 9, 9]; n], 0).unwrap();
        assert_eq!(p.size_power, power);
        assert_eq!(p.colors.len(), 1usize << power);
        assert_eq!(p.min_code_size(), power);
        assert_eq!(p.gct_size_field(), power - 1);
        assert_eq!(p.global_color_table_bytes().len(), p.colors.len() * 3);
    }
    assert!(Palette::from_colors(vec![[0, 0, 0]; 65], 0).is_err());
    assert!(Palette::from_colors(vec![], 0).is_err());
    assert!(Palette::from_colors(vec![[0, 0, 0]; 4], 16).is_err());
    let dark = Palette::default_dark_32();
    assert_eq!(dark.colors[25], [218, 54, 44]); // doc typo [1da,54,44]
    assert_eq!(dark.nearest_index([218, 54, 44]), 25);
    assert_eq!(dark.nearest_index([63, 185, 80]), 6);
    assert_ne!(dark.nearest_index([0, 0, 0]), 0); // never transparent
}

#[test]
fn palette_animation_roundtrips_32_and_64() {
    for pal in [
        Palette::default_dark_32(),
        Palette::from_colors((0..64).map(|i| [i as u8, 0, 0]).collect(), 0).unwrap(),
    ] {
        let max = pal.colors.len() as u8 - 1;
        let a = vec![1u8; 64];
        let mut b = a.clone();
        b[10] = max;
        b[11] = max;
        let gif =
            try_encode_animation_palette(&[a.clone(), b.clone()], 8, 8, &[50, 50], &pal).unwrap();
        assert_eq!(&gif[0..6], b"GIF89a");
        assert!(gif.windows(11).any(|w| w == b"NETSCAPE2.0"));
        assert_eq!(*gif.last().unwrap(), 0x3b);
        let dec = decode(&gif).unwrap();
        assert_eq!(dec.frames.len(), 2);
        assert_eq!(dec.frames[1].canvas, b);
        assert!(try_encode_animation_palette(&[vec![200u8; 64]], 8, 8, &[50], &pal).is_err());
    }
}

#[test]
fn transparent_dirty_rect_roundtrips_and_shrinks() {
    // Sparse change inside a big rect: unchanged pixels transparent.
    let a = vec![0u8; 100 * 100];
    let mut b = a.clone();
    for i in 0..100 {
        b[i * 100 + i] = 2;
    }
    let gif = try_encode_animation(&[a, b.clone()], 100, 100, &[50, 50]).unwrap();
    let dec = decode(&gif).unwrap();
    assert_eq!(dec.frames.last().unwrap().canvas, b);
    assert!(gif.len() < 2000, "transparent delta too big: {}", gif.len());
}

#[test]
fn lzw_stack_hash_large_roundtrip() {
    // >4096 dictionary entries forces clear-code reset.
    let mut rng = Xorshift64::new(7);
    let px: Vec<u8> = (0..60_000).map(|_| (rng.next_u64() % 16) as u8).collect();
    let gif = try_encode_animation(std::slice::from_ref(&px), 300, 200, &[50]).unwrap();
    assert_eq!(decode(&gif).unwrap().frames[0].canvas, px);
}

#[test]
fn doc_schema_aliases() {
    let rec = parse_line(
        r#"{"agent_id":"scout-01","role":"scout","status":"running","task":"Scan \"submodules\"\nroot","progress":45,"updated_at":1717000000}"#, 0).unwrap();
    assert_eq!(rec.agent, "scout-01");
    assert_eq!(rec.lane, "scout");
    assert_eq!(rec.status, Status::Working);
    assert!(rec.note.contains("45%"));
    // Ambiguous dual spelling / out-of-range progress: malformed.
    assert!(parse_line(
        r#"{"agent":"a","agent_id":"b","lane":"l","status":"done","ts":5}"#,
        0
    )
    .is_none());
    assert!(parse_line(
        r#"{"agent_id":"a","status":"running","progress":101,"updated_at":5}"#,
        0
    )
    .is_none());
    assert!(parse_line(r#"{"agent_id":" ","status":"running","updated_at":5}"#, 0).is_none());
    for (s, want) in [
        ("waiting", Status::Blocked),
        ("idle", Status::Blocked),
        ("stale", Status::Blocked),
        ("done", Status::Done),
    ] {
        let line = format!(r#"{{"agent_id":"a","status":"{s}","updated_at":5}}"#);
        assert_eq!(parse_line(&line, 0).unwrap().status, want);
    }
}

#[test]
fn tailer_partial_write_and_rotation() {
    use std::io::Write;
    let path = std::env::temp_dir().join(format!("fleet-tailer-{}.jsonl", std::process::id()));
    let _ = std::fs::remove_file(&path);
    {
        let mut f = std::fs::File::create(&path).unwrap();
        writeln!(f, r#"{{"agent_id":"a1","status":"idle","updated_at":100}}"#).unwrap();
        write!(f, r#"{{"agent_id":"a2","status":"#).unwrap();
    }
    let mut tailer = JsonlTailer::new(path.clone());
    let first = tailer.poll_new_records().unwrap();
    assert_eq!(first.lanes.len(), 1);
    assert_eq!(first.lanes[0].agent, "a1");
    {
        let mut f = std::fs::OpenOptions::new()
            .append(true)
            .open(&path)
            .unwrap();
        writeln!(f, r#""done","updated_at":101}}"#).unwrap();
        writeln!(f, "not json").unwrap();
    }
    let second = tailer.poll_new_records().unwrap();
    assert_eq!(second.lanes.len(), 1);
    assert_eq!(second.lanes[0].status, Status::Done);
    assert_eq!(second.errors, 1);
    // Rotation/truncate: shorter file resets.
    std::fs::write(
        &path,
        "{\"agent_id\":\"a3\",\"status\":\"done\",\"updated_at\":102}\n",
    )
    .unwrap();
    let third = tailer.poll_new_records().unwrap();
    assert_eq!(third.lanes.len(), 1);
    assert_eq!(third.lanes[0].agent, "a3");
    let _ = std::fs::remove_file(path);
}

#[test]
fn synthetic_and_staleness() {
    let text = generate_synthetic_fleet_jsonl(20, 10_000);
    let fleet = parse_jsonl(&text);
    assert_eq!(fleet.ingest_errors, 0);
    assert_eq!(fleet.lanes.len(), 20);
    // Deterministic.
    assert_eq!(text, generate_synthetic_fleet_jsonl(20, 10_000));
    assert_eq!(DEFAULT_STALENESS_SECS, 900);
    let _ = apply_staleness(&fleet, 10_000);
}
