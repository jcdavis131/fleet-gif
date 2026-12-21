//! Renderer: fleet -> indexed-pixel canvas -> animated GIF.
//!
//! Human-first by default. Frame 0 is the whole story in plain
//! words: a big verdict (`1 NEEDS YOU` / `ALL CLEAR`), a color
//! legend carrying exact counts (`NEEDS YOU 1  FAILED 1  ...`), the
//! exception lanes named (`NEEDS YOU: publish  BLOCKED: fanout`),
//! then big cells that each show the lane name and its status word
//! (`NEEDS YOU` / `BLOCKED` / `WORKING` / `DONE` / `STALE` /
//! `FAILED`) — never a bare glyph or index number. Done lanes
//! collapse into one `N DONE` cell (names in its note) so finished
//! work never buries what still needs a human. Later frames only
//! pulse working lanes, so dirty-rectangle deltas stay tiny.
//! Status is word + shape + color, never color alone: needs-human =
//! double frame, blocked = pause bars + hatch, failed = X corners,
//! stale = dotted frame.
//!
//! The old cryptic micro rendering (glyph + index tiles, `!1 F1 B1`
//! header) is opt-in only: set `FLEET_GIF_MICRO=1` in the
//! environment, or call [`render_with_micro`] /
//! [`display_lanes_with_micro`] with `micro = true` (the seam a
//! future `--micro` CLI flag wires into; `RenderOpts` gains no field
//! so existing exhaustive constructions keep compiling).
//!
//! Scale contract: at most [`MAX_DISPLAY_LANES`] cells are drawn.
//! Larger fleets keep their most urgent lanes as individual cells and
//! fold the rest into per-status summary cells (`+N WORKING`, …),
//! with a footer stating the folded count. Header counts always
//! describe the whole fleet exactly, so folding loses per-lane
//! detail, never the triage answer — and the canvas stays bounded
//! at any fleet size.

use crate::font;
use crate::gif::frame::Rect;
use crate::gif::palette::*;
use crate::gif::{palette, try_encode_animation};
use crate::layout::{layout_for_mode_styled, Layout, Mode, MAX_CELLS};
use crate::model::{Fleet, Lane, Status, FUTURE_SKEW_SECS};
use crate::triage;

#[derive(Clone, Debug, Default)]
pub struct RenderOpts {
    /// Animation phase; 0 is the steady frame-0 story.
    pub frame: usize,
    /// Index into visible lanes to highlight (keyboard cursor).
    pub selected: Option<usize>,
    /// Show the expanded-detail footer for the selected lane.
    pub expanded: bool,
    /// Force a layout mode instead of the adaptive rule.
    pub forced_mode: Option<Mode>,
    /// Only exceptions + stale (rank <= 3).
    pub triage_only: bool,
    /// Lanes folded into summary cells (set by `render`; footer text).
    pub folded: usize,
}

/// Display cap: individual + summary cells drawn at once.
pub const MAX_DISPLAY_LANES: usize = MAX_CELLS;

/// Animation phase cap: `render_gif` never builds more canvases than
/// this, whatever frame count a caller asks for.
pub const MAX_FRAMES: usize = 60;

/// Environment opt-in for the cryptic micro rendering. Unset (the
/// default) is human-first; `1`/`true`/`yes`/`on` select micro.
pub const MICRO_ENV: &str = "FLEET_GIF_MICRO";

/// Parse a [`MICRO_ENV`] value. Anything unrecognised is human —
/// micro is never entered by accident.
pub fn micro_from_env_value(value: Option<&str>) -> bool {
    matches!(
        value.map(|v| v.trim().to_ascii_lowercase()).as_deref(),
        Some("1" | "true" | "yes" | "on")
    )
}

/// Whether the environment opts into micro rendering.
pub fn micro_requested() -> bool {
    micro_from_env_value(std::env::var(MICRO_ENV).ok().as_deref())
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Canvas {
    pub width: usize,
    pub height: usize,
    pub pixels: Vec<u8>,
}

/// Lanes in display order, optionally triage-filtered.
pub fn visible_lanes(fleet: &Fleet, now: i64, triage_only: bool) -> Vec<&Lane> {
    let sorted = triage::sorted_lanes(fleet, now);
    if triage_only {
        sorted
            .into_iter()
            .filter(|l| triage::rank(l, now) <= 3)
            .collect()
    } else {
        sorted
    }
}

/// Lanes actually drawn: urgency-ordered individuals plus summary
/// cells. In the human default, done lanes collapse into one
/// `N DONE` cell; past the display cap, overflow folds into
/// per-status summary cells in both dialects.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Display {
    pub lanes: Vec<Lane>,
    /// Real lanes represented only by overflow summary cells
    /// (0 at/under cap). Done-collapse is counted separately so
    /// overflow warnings never fire on a merely-finished fleet.
    pub folded: usize,
    /// Done lanes collapsed into the single `N DONE` cell
    /// (human default only; 0 in micro / triage-only views).
    pub done_collapsed: usize,
}

fn summary_bucket(lane: &Lane, now: i64, micro: bool) -> (u8, &'static str, Status) {
    if lane.is_future(now) {
        return (1, if micro { "failed" } else { "FAILED" }, Status::Failed);
    }
    match lane.status {
        Status::NeedsHuman => (
            0,
            if micro { "needs human" } else { "NEEDS YOU" },
            Status::NeedsHuman,
        ),
        Status::Failed | Status::Unknown => {
            (1, if micro { "failed" } else { "FAILED" }, Status::Failed)
        }
        Status::Blocked => (
            2,
            if micro { "blocked" } else { "BLOCKED" },
            Status::Blocked,
        ),
        Status::Working if lane.is_stale(now) => {
            (3, if micro { "stale" } else { "STALE" }, Status::Working)
        }
        Status::Expired => (
            4,
            if micro { "expired" } else { "EXPIRED" },
            Status::Expired,
        ),
        Status::Working => (
            5,
            if micro { "working" } else { "WORKING" },
            Status::Working,
        ),
        Status::Done => (6, if micro { "done" } else { "DONE" }, Status::Done),
    }
}

fn summary_lane(label: String, status: Status, note: String, ts: i64, rank: u8) -> Lane {
    Lane {
        agent: "folded".to_string(),
        lane: label,
        status,
        note,
        ts,
        seq: u64::MAX - rank as u64,
        ord: u64::MAX - rank as u64,
    }
}

/// Fold `lanes` (urgency-ordered individuals) to at most `cap`
/// cells: the most urgent stay individual, overflow groups by
/// status bucket into summary cells. Returns (cells, folded count).
fn fold_overflow(mut lanes: Vec<Lane>, cap: usize, now: i64, micro: bool) -> (Vec<Lane>, usize) {
    if lanes.len() <= cap {
        return (lanes, 0);
    }
    // Reserve one cell per summary bucket present in the overflow.
    // Bucket count depends on where the cut falls, so iterate to a
    // fixed point (at most 6 buckets, converges in a few steps).
    let mut individual = cap.saturating_sub(6);
    loop {
        let mut buckets: Vec<u8> = lanes[individual..]
            .iter()
            .map(|l| summary_bucket(l, now, micro).0)
            .collect();
        buckets.sort_unstable();
        buckets.dedup();
        let want = cap - buckets.len();
        if want == individual {
            break;
        }
        individual = want;
    }
    let overflow = lanes.split_off(individual);
    let folded = overflow.len();
    let mut cells = lanes;
    // Group overflow by bucket, in urgency order.
    let mut groups: Vec<(u8, &'static str, Status, Vec<Lane>)> = Vec::new();
    for lane in overflow {
        let (rank, label, status) = summary_bucket(&lane, now, micro);
        match groups.iter_mut().find(|g| g.0 == rank) {
            Some(g) => g.3.push(lane),
            None => groups.push((rank, label, status, vec![lane])),
        }
    }
    groups.sort_by_key(|g| g.0);
    for (rank, label, status, members) in groups {
        let count = members.len();
        let note = if micro {
            format!("{} lanes folded; header counts exact", count)
        } else {
            format!("{} more lanes; counts above are exact", count)
        };
        cells.push(summary_lane(
            format!("+{} {}", count, label),
            status,
            note,
            // Oldest member: age/staleness of the summary is honest.
            members.iter().map(|l| l.ts).min().unwrap_or(now),
            rank,
        ));
    }
    (cells, folded)
}

/// Human-first display list: exceptions and working lanes by name,
/// done collapsed into one cell, overflow folded past the cap.
/// Cursor indices in the keyboard hook address this display list,
/// summaries included.
pub fn display_lanes(fleet: &Fleet, now: i64, triage_only: bool) -> Display {
    display_lanes_with_micro(fleet, now, triage_only, false)
}

/// Display list in the requested dialect. Micro keeps every lane
/// individual until the cap (the old behavior); human collapses
/// done first, then folds overflow into the remaining cells.
pub fn display_lanes_with_micro(
    fleet: &Fleet,
    now: i64,
    triage_only: bool,
    micro: bool,
) -> Display {
    let visible = visible_lanes(fleet, now, triage_only);
    if micro {
        let lanes: Vec<Lane> = visible.into_iter().cloned().collect();
        let (lanes, folded) = fold_overflow(lanes, MAX_DISPLAY_LANES, now, true);
        return Display {
            lanes,
            folded,
            done_collapsed: 0,
        };
    }
    // Done collapse: finished lanes become one `N DONE` cell whose
    // note names them. A future-dated "done" lane is an exception,
    // never collapsed away.
    let (mut rest, done): (Vec<Lane>, Vec<Lane>) = visible
        .into_iter()
        .cloned()
        .partition(|l| !(l.status == Status::Done && !l.is_future(now)));
    let done_collapsed = done.len();
    let done_cell = if done.is_empty() {
        None
    } else {
        let names: Vec<&str> = done.iter().map(|l| l.lane.as_str()).collect();
        Some(summary_lane(
            format!("{} DONE", done.len()),
            Status::Done,
            names.join(", "),
            // Newest done check-in: the collapse is as fresh as its
            // freshest member.
            done.iter().map(|l| l.ts).max().unwrap_or(now),
            5,
        ))
    };
    // The done cell always survives; overflow folding gets the rest
    // of the cap so a huge working fleet cannot fold it away.
    let cap = MAX_DISPLAY_LANES - usize::from(done_cell.is_some());
    let folded;
    (rest, folded) = fold_overflow(rest, cap, now, false);
    if let Some(cell) = done_cell {
        rest.push(cell);
    }
    Display {
        lanes: rest,
        folded,
        done_collapsed,
    }
}

/// Legend row widths (chip + gap + scale-2 word/count) for the two
/// fixed header rows: needs/failed/blocked, then the rest. Exact
/// counts widen the canvas; they never clip.
fn legend_row_widths(fleet: &Fleet, now: i64) -> (usize, usize) {
    let entries = triage::legend_entries(fleet, now);
    let entry_w =
        |word: &str, count: usize| 14 + font::text_width(&format!("{} {}", word, count), 2);
    let row = |slice: &[(&str, usize)]| {
        slice.iter().map(|(w, c)| entry_w(w, *c)).sum::<usize>()
            + slice.len().saturating_sub(1) * 16
    };
    (row(&entries[..3]), row(&entries[3..]))
}

/// Minimum canvas width so the header never clips its exact counts.
pub fn header_min_width(fleet: &Fleet, now: i64) -> usize {
    header_min_width_for(fleet, now, false)
}

/// Minimum canvas width in the requested dialect.
pub fn header_min_width_for(fleet: &Fleet, now: i64, micro: bool) -> usize {
    if micro {
        let label = triage::micro_header_label(fleet, now);
        let stamp = triage::stamp_hhmmz(now);
        return 4 + font::text_width(&label, 2) + 8 + font::text_width(&stamp, 1) + 4;
    }
    let verdict = triage::verdict(fleet, now);
    let stamp = format!("AS OF {}", triage::stamp_hhmm_utc(now));
    let verdict_row = 6 + font::text_width(&verdict, 3) + 12 + font::text_width(&stamp, 1) + 6;
    let (row1, row2) = legend_row_widths(fleet, now);
    // Named exceptions at scale 1 over two wrapped lines, capped:
    // a pathological lane name truncates visibly there (its cell
    // still names it big) instead of widening the canvas unbounded.
    let exceptions = 6 + (font::text_width(&exceptions_line(fleet, now), 1) + 1) / 2 + 6;
    verdict_row
        .max(row1 + 12)
        .max(row2 + 12)
        .max(exceptions.min(560))
}

/// The named-exceptions header line, or the stated clear case.
fn exceptions_line(fleet: &Fleet, now: i64) -> String {
    let summary = triage::exceptions_summary(fleet, now);
    if !summary.is_empty() {
        summary
    } else if fleet.is_empty() {
        "NO CHECK-INS YET".to_string()
    } else {
        "NO EXCEPTIONS - NOTHING NEEDS YOU".to_string()
    }
}

/// Micro age code (`5M`, `FUT`). Human rendering uses
/// [`fmt_age_human`]; this stays for the micro dialect.
pub fn fmt_age(age_secs: i64) -> String {
    if age_secs < -FUTURE_SKEW_SECS {
        // Future-dated beyond clock skew: say so, never "0S" fresh.
        return "FUT".to_string();
    }
    let a = age_secs.max(0);
    if a < 60 {
        format!("{}S", a)
    } else if a < 3600 {
        format!("{}M", a / 60)
    } else if a < 86_400 {
        format!("{}H", a / 3600)
    } else {
        format!("{}D", a / 86_400)
    }
}

/// Plain-word age: `JUST NOW`, `5 MIN AGO`, `2 HR AGO`, `3 DAYS AGO`.
/// A future stamp beyond clock skew reads `BAD TIME`, never fresh.
pub fn fmt_age_human(age_secs: i64) -> String {
    if age_secs < -FUTURE_SKEW_SECS {
        return "BAD TIME".to_string();
    }
    let a = age_secs.max(0);
    if a < 60 {
        "JUST NOW".to_string()
    } else if a < 3600 {
        format!("{} MIN AGO", a / 60)
    } else if a < 86_400 {
        format!("{} HR AGO", a / 3600)
    } else if a < 172_800 {
        "1 DAY AGO".to_string()
    } else {
        format!("{} DAYS AGO", a / 86_400)
    }
}

/// Short plain age for narrow tiles: `JUST NOW`, `5 MIN`, `2 HR`.
pub fn fmt_age_human_short(age_secs: i64) -> String {
    if age_secs < -FUTURE_SKEW_SECS {
        return "BAD TIME".to_string();
    }
    let a = age_secs.max(0);
    if a < 60 {
        "JUST NOW".to_string()
    } else if a < 3600 {
        format!("{} MIN", a / 60)
    } else if a < 86_400 {
        format!("{} HR", a / 3600)
    } else if a < 172_800 {
        "1 DAY".to_string()
    } else {
        format!("{} DAYS", a / 86_400)
    }
}

fn fill_color(lane: &Lane, now: i64) -> u8 {
    if lane.is_future(now) {
        return FAILED;
    }
    match lane.status {
        Status::Working if lane.is_hard_stale(now) => FAILED,
        Status::Working if lane.is_stale(now) => STALLED,
        Status::Working => WORKING,
        Status::Done => DONE,
        Status::Blocked => BLOCKED,
        Status::NeedsHuman => NEEDS_HUMAN,
        Status::Failed | Status::Unknown => FAILED,
        Status::Expired => STALLED,
    }
}

struct Painter {
    w: usize,
    h: usize,
    px: Vec<u8>,
}

impl Painter {
    fn set(&mut self, x: usize, y: usize, color: u8) {
        if x < self.w && y < self.h {
            self.px[y * self.w + x] = color;
        }
    }
    fn fill_rect(&mut self, r: Rect, color: u8) {
        for y in r.y..(r.y + r.h).min(self.h) {
            for x in r.x..(r.x + r.w).min(self.w) {
                self.px[y * self.w + x] = color;
            }
        }
    }
    fn border(&mut self, r: Rect, inset: usize, color: u8) {
        if r.w <= inset * 2 || r.h <= inset * 2 {
            return;
        }
        let (x0, y0) = (r.x + inset, r.y + inset);
        let (x1, y1) = (r.x + r.w - 1 - inset, r.y + r.h - 1 - inset);
        for x in x0..=x1 {
            self.set(x, y0, color);
            self.set(x, y1, color);
        }
        for y in y0..=y1 {
            self.set(x0, y, color);
            self.set(x1, y, color);
        }
    }
    fn dotted_border(&mut self, r: Rect, color: u8) {
        let (x1, y1) = (r.x + r.w - 1, r.y + r.h - 1);
        for x in r.x..=x1 {
            if (x - r.x) % 2 == 0 {
                self.set(x, r.y, color);
                self.set(x, y1, color);
            }
        }
        for y in r.y..=y1 {
            if (y - r.y) % 2 == 0 {
                self.set(r.x, y, color);
                self.set(x1, y, color);
            }
        }
    }
    fn text(&mut self, s: &str, x: usize, y: usize, scale: usize, color: u8) {
        font::draw_text(&mut self.px, self.w, s, x, y, scale, color);
    }
    fn text_fit(&mut self, s: &str, x: usize, y: usize, scale: usize, color: u8, max_px: usize) {
        let t = font::truncate(s, max_px, scale);
        self.text(&t, x, y, scale, color);
    }
    fn text_right(&mut self, s: &str, right: usize, y: usize, scale: usize, color: u8) {
        let x = right.saturating_sub(font::text_width(s, scale));
        self.text(s, x, y, scale, color);
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_cell(
    p: &mut Painter,
    lane: &Lane,
    index: usize,
    r: Rect,
    mode: Mode,
    now: i64,
    frame: usize,
    selected: bool,
    micro: bool,
) {
    let fill = fill_color(lane, now);
    let ink = palette::text_on(fill);
    p.fill_rect(r, fill);
    p.border(r, 0, BORDER);

    // Status shapes (shape + word, never color alone). A future-dated
    // lane gets the failed X corners whatever its claimed status is.
    if lane.is_future(now) {
        for i in 0..5 {
            p.set(r.x + 1 + i, r.y + 1 + i, ink);
            p.set(r.x + r.w - 2 - i, r.y + 1 + i, ink);
            p.set(r.x + 1 + i, r.y + r.h - 2 - i, ink);
            p.set(r.x + r.w - 2 - i, r.y + r.h - 2 - i, ink);
        }
    }
    match lane.status {
        Status::NeedsHuman => {
            // Steady double frame in every phase: the exception marker
            // never blinks away, and delta frames stay tiny.
            p.border(r, 0, ink);
            p.border(r, 2, ink);
        }
        Status::Blocked => {
            // Pause bars, top-right.
            for dx in [r.w.saturating_sub(9), r.w.saturating_sub(5)] {
                for y in r.y + 3..(r.y + 11).min(r.y + r.h - 2) {
                    p.set(r.x + dx, y, ink);
                    p.set(r.x + dx + 1, y, ink);
                }
            }
            // Hatch along the bottom edge (cards/flowchart only; on
            // dense tiles it collides with the index row).
            if matches!(mode, Mode::Cards | Mode::Flowchart) {
                for x in r.x + 2..r.x + r.w - 2 {
                    if (x - r.x) % 6 == 0 {
                        p.set(x, r.y + r.h - 3, ink);
                        p.set(x + 1, r.y + r.h - 4, ink);
                    }
                }
            }
        }
        Status::Failed | Status::Unknown => {
            // X corners.
            for i in 0..5 {
                p.set(r.x + 1 + i, r.y + 1 + i, ink);
                p.set(r.x + r.w - 2 - i, r.y + 1 + i, ink);
                p.set(r.x + 1 + i, r.y + r.h - 2 - i, ink);
                p.set(r.x + r.w - 2 - i, r.y + r.h - 2 - i, ink);
            }
        }
        Status::Working if lane.is_stale(now) => p.dotted_border(r, ink),
        _ => {}
    }

    // Pulse dot for fresh working lanes on odd frames (micro only:
    // human mode pulses one header dot instead, so delta frames
    // stay tiny instead of spanning every working cell).
    if micro && lane.status == Status::Working && !lane.is_stale(now) && frame % 2 == 1 {
        p.fill_rect(
            Rect {
                x: r.x + r.w - 7,
                y: r.y + 3,
                w: 4,
                h: 4,
            },
            PULSE,
        );
    }

    if micro {
        draw_cell_micro(p, lane, index, r, mode, now, ink);
    } else {
        draw_cell_human(p, lane, r, mode, now, ink);
    }

    if selected {
        p.border(r, 0, CURSOR);
        p.border(r, 1, CURSOR);
    }
}

/// Human cell: lane name big, status word big, plain age, note.
/// No glyph letters, no index numbers — a person reads the name
/// and the word, color/shape only reinforce them.
fn draw_cell_human(p: &mut Painter, lane: &Lane, r: Rect, mode: Mode, now: i64, ink: u8) {
    let word = triage::status_word(lane, now);
    let age = fmt_age_human_short(lane.age_secs(now));
    // Reserve the top-right corner for pause bars / pulse dot.
    p.text_fit(&lane.lane, r.x + 8, r.y + 6, 2, ink, r.w.saturating_sub(28));
    match mode {
        Mode::Cards => {
            p.text(word, r.x + 8, r.y + 26, 2, ink);
            p.text_right(&age, r.x + r.w - 8, r.y + 46, 1, ink);
            p.text_fit(
                &lane.note,
                r.x + 8,
                r.y + 46,
                1,
                ink,
                r.w - 22 - font::text_width(&age, 1),
            );
            // Summary cells have no agent to name; their note does.
            if lane.agent != "folded" {
                p.text_fit(&lane.agent, r.x + 8, r.y + 58, 1, ink, r.w - 16);
            }
        }
        Mode::Flowchart | Mode::Clustered => {
            p.text(word, r.x + 8, r.y + 25, 2, ink);
            p.text_right(&age, r.x + r.w - 8, r.y + 44, 1, ink);
            p.text_fit(
                &lane.note,
                r.x + 8,
                r.y + 44,
                1,
                ink,
                r.w - 22 - font::text_width(&age, 1),
            );
        }
        Mode::Heatmap => {
            // Tiles are narrower: word + short age at scale 1, name
            // stays big — the name is the point of the tile.
            p.text(word, r.x + 8, r.y + 27, 1, ink);
            p.text_right(&age, r.x + r.w - 8, r.y + 27, 1, ink);
        }
    }
}

/// Micro cell: the old glyph/index rendering, opt-in only.
fn draw_cell_micro(
    p: &mut Painter,
    lane: &Lane,
    index: usize,
    r: Rect,
    mode: Mode,
    now: i64,
    ink: u8,
) {
    let glyph = lane.glyph(now).to_string();
    let age = fmt_age(lane.age_secs(now));
    match mode {
        Mode::Cards => {
            p.text(&glyph, r.x + 7, r.y + 7, 3, ink);
            p.text_fit(&lane.lane, r.x + 30, r.y + 6, 2, ink, r.w - 36);
            p.text_fit(&lane.agent, r.x + 30, r.y + 20, 1, ink, r.w - 36);
            p.text_fit(
                &lane.note,
                r.x + 7,
                r.y + r.h - 14,
                1,
                ink,
                r.w - 14 - font::text_width(&age, 1) - 4,
            );
            let ax = r.x + r.w - 6 - font::text_width(&age, 1);
            p.text(&age, ax, r.y + r.h - 14, 1, ink);
        }
        Mode::Flowchart => {
            p.text(&glyph, r.x + 5, r.y + 5, 2, ink);
            p.text_fit(&lane.lane, r.x + 20, r.y + 5, 1, ink, r.w - 26);
            p.text_fit(&lane.note, r.x + 5, r.y + 19, 1, ink, r.w - 10);
            let who = format!("{} {}", lane.agent, age);
            p.text_fit(&who, r.x + 5, r.y + r.h - 10, 1, ink, r.w - 10);
        }
        Mode::Clustered => {
            p.text(&glyph, r.x + 4, r.y + 4, 2, ink);
            p.text_fit(&lane.lane, r.x + 18, r.y + 5, 1, ink, r.w - 22);
            p.text(&format!("{}", index), r.x + 4, r.y + r.h - 9, 1, ink);
            let ax = r.x + r.w - 4 - font::text_width(&age, 1);
            p.text(&age, ax, r.y + r.h - 9, 1, ink);
        }
        Mode::Heatmap => {
            let gx = r.x + (r.w - 10) / 2;
            p.text(&glyph, gx, r.y + 3, 2, ink);
            let idx = format!("{}", index);
            let ix = r.x + (r.w - font::text_width(&idx, 1)) / 2;
            p.text(&idx, ix, r.y + r.h - 8, 1, ink);
        }
    }
}

fn draw_connectors(p: &mut Painter, layout: &Layout) {
    // Flowchart arrows between consecutive cells in the same row.
    if layout.mode != Mode::Flowchart {
        return;
    }
    for pair in layout.positions.windows(2) {
        let (a, b) = (pair[0], pair[1]);
        if a.y != b.y {
            continue;
        }
        let y = a.y + a.h / 2;
        for x in a.x + a.w..b.x {
            p.set(x, y, ARROW);
        }
        // Arrow head.
        p.set(b.x - 2, y - 1, ARROW);
        p.set(b.x - 2, y + 1, ARROW);
        p.set(b.x - 3, y - 2, ARROW);
        p.set(b.x - 3, y + 2, ARROW);
    }
}

/// Render one canvas. Human-first unless `FLEET_GIF_MICRO=1`;
/// layout mode is adaptive unless forced.
pub fn render(fleet: &Fleet, now: i64, opts: &RenderOpts) -> Canvas {
    render_with_micro(fleet, now, opts, micro_requested())
}

/// Render one canvas in the requested dialect — the seam a future
/// `--micro` flag wires into.
pub fn render_with_micro(fleet: &Fleet, now: i64, opts: &RenderOpts, micro: bool) -> Canvas {
    let display = display_lanes_with_micro(fleet, now, opts.triage_only, micro);
    let lanes: Vec<&Lane> = display.lanes.iter().collect();
    let mode = opts
        .forced_mode
        .unwrap_or_else(|| Mode::for_count(lanes.len()));
    // Footer carries expanded detail, and always appears when lanes
    // are folded so the summary cells are explained on-canvas.
    let footer =
        display.folded > 0 || (opts.expanded && opts.selected.is_some() && !lanes.is_empty());
    let layout = layout_for_mode_styled(
        lanes.len(),
        mode,
        header_min_width_for(fleet, now, micro),
        footer,
        micro,
    );
    let mut opts = opts.clone();
    opts.folded = display.folded;
    render_impl(fleet, &lanes, &layout, now, &opts, micro)
}

/// Render with a precomputed layout (must match `lanes.len()`).
/// Human-first; pair with [`crate::layout::layout_for_mode`].
pub fn render_with_layout(
    fleet: &Fleet,
    lanes: &[&Lane],
    layout: &Layout,
    now: i64,
    opts: &RenderOpts,
) -> Canvas {
    render_impl(fleet, lanes, layout, now, opts, false)
}

fn legend_chip(word: &str) -> u8 {
    match word {
        "NEEDS YOU" => NEEDS_HUMAN,
        "BLOCKED" => BLOCKED,
        "WORKING" => WORKING,
        "DONE" => DONE,
        "STALE" => STALLED,
        // FAILED and ERRORS share the failed color.
        _ => FAILED,
    }
}

fn draw_header(
    p: &mut Painter,
    fleet: &Fleet,
    layout: &Layout,
    now: i64,
    frame: usize,
    micro: bool,
) {
    let tier_fill = match triage::tier(fleet, now) {
        triage::Tier::Alert => HEADER_ALERT,
        triage::Tier::Warn => HEADER_WARN,
        triage::Tier::Ok => HEADER_OK,
    };
    p.fill_rect(
        Rect {
            x: 0,
            y: 0,
            w: layout.width,
            h: layout.header_h,
        },
        tier_fill,
    );
    let hink = palette::text_on(tier_fill);
    if micro {
        p.text(&triage::micro_header_label(fleet, now), 4, 3, 2, hink);
        let stamp = triage::stamp_hhmmz(now);
        let sx = layout.width - 4 - font::text_width(&stamp, 1);
        p.text(&stamp, sx, 5, 1, hink);
        return;
    }
    // Big verdict + plain freshness stamp.
    let verdict = triage::verdict(fleet, now);
    p.text(&verdict, 6, 6, 3, hink);
    // One pulse dot beside the verdict on odd frames while fresh
    // work is moving: alive, but the delta rect stays dot-sized.
    let fresh_working = fleet
        .lanes
        .iter()
        .any(|l| l.status == Status::Working && !l.is_stale(now) && !l.is_future(now));
    if fresh_working && frame % 2 == 1 {
        p.fill_rect(
            Rect {
                x: 6 + font::text_width(&verdict, 3) + 8,
                y: 10,
                w: 7,
                h: 7,
            },
            PULSE,
        );
    }
    let stamp = format!("AS OF {}", triage::stamp_hhmm_utc(now));
    p.text_right(&stamp, layout.width - 6, 9, 1, hink);
    // Legend: color chip + plain word + exact count, two rows.
    // This is both the color key and the exact-count header.
    let entries = triage::legend_entries(fleet, now);
    for (row, slice) in [&entries[..3], &entries[3..]].into_iter().enumerate() {
        let y = 30 + row * 16;
        let mut x: usize = 6;
        for (word, count) in slice {
            // Dark backing so a chip matching the tier band (red
            // NEEDS YOU on a red header) still reads as a swatch.
            p.fill_rect(
                Rect {
                    x: x.saturating_sub(1),
                    y: y.saturating_sub(1),
                    w: 12,
                    h: 12,
                },
                BG,
            );
            let chip = Rect { x, y, w: 10, h: 10 };
            p.fill_rect(chip, legend_chip(word));
            p.border(chip, 0, hink);
            let label = format!("{} {}", word, count);
            p.text(&label, x + 14, y, 2, hink);
            x += 14 + font::text_width(&label, 2) + 16;
        }
    }
    // Exceptions named over two wrapped lines, or the clear case
    // stated. Word wrap keeps every group readable; only a truly
    // pathological name list truncates (visibly, with `..`).
    let line = exceptions_line(fleet, now);
    let max_chars = font::chars_that_fit(layout.width - 12, 1).max(1);
    let mut lines: Vec<String> = vec![String::new()];
    let mut dropped = false;
    for word in line.split(' ').filter(|w| !w.is_empty()) {
        let cur = lines.last_mut().unwrap();
        if !cur.is_empty() && cur.chars().count() + 1 + word.chars().count() > max_chars {
            if lines.len() == 2 {
                dropped = true;
                break;
            }
            lines.push(String::new());
        }
        let cur = lines.last_mut().unwrap();
        if !cur.is_empty() {
            cur.push(' ');
        }
        cur.push_str(word);
    }
    if dropped {
        lines.last_mut().unwrap().push_str(" ..");
    }
    for (i, text) in lines.iter().enumerate() {
        p.text_fit(text, 6, 64 + i * 9, 1, hink, layout.width - 12);
    }
}

fn render_impl(
    fleet: &Fleet,
    lanes: &[&Lane],
    layout: &Layout,
    now: i64,
    opts: &RenderOpts,
    micro: bool,
) -> Canvas {
    let mut p = Painter {
        w: layout.width,
        h: layout.height,
        px: vec![BG; layout.width * layout.height],
    };

    draw_header(&mut p, fleet, layout, now, opts.frame, micro);

    if lanes.is_empty() {
        // Placeholder cell: silence/emptiness is stated, not blank.
        let r = Rect {
            x: layout.gap,
            y: layout.header_h + layout.gap,
            w: layout.cell_w,
            h: layout.cell_h,
        };
        p.fill_rect(r, BG);
        p.border(r, 0, BORDER);
        let (msg, sub) = if fleet.is_empty() {
            ("NO LANES YET", "no check-ins yet - nothing to show")
        } else {
            ("ALL CLEAR", "no exceptions or stale lanes")
        };
        if micro {
            let msg = if fleet.is_empty() {
                "NO LANES"
            } else {
                "ALL CLEAR"
            };
            p.text(msg, r.x + 8, r.y + 8, 2, INK);
            p.text_fit(
                if fleet.is_empty() {
                    "no check-ins yet"
                } else {
                    "no exceptions or stale lanes"
                },
                r.x + 8,
                r.y + 24,
                1,
                MUTED,
                r.w - 16,
            );
        } else {
            p.text_fit(msg, r.x + 10, r.y + 10, 3, INK, r.w - 20);
            p.text_fit(sub, r.x + 10, r.y + 34, 1, MUTED, r.w - 20);
        }
    } else {
        // Zip with positions: a direct caller passing more lanes than
        // the bounded layout holds truncates drawing, never panics.
        for (i, (lane, pos)) in lanes.iter().zip(layout.positions.iter()).enumerate() {
            draw_cell(
                &mut p,
                lane,
                i,
                *pos,
                layout.mode,
                now,
                opts.frame,
                opts.selected == Some(i),
                micro,
            );
        }
        draw_connectors(&mut p, layout);
    }

    if layout.footer_h > 0 {
        let selected = if opts.expanded {
            opts.selected.and_then(|i| lanes.get(i))
        } else {
            None
        };
        let fy = layout.height - layout.footer_h;
        for x in 0..layout.width {
            p.set(x, fy, BORDER);
        }
        if selected.is_none() && opts.folded > 0 {
            if micro {
                let line = format!(
                    "+{} FOLDED INTO SUMMARY CELLS - HEADER COUNTS EXACT",
                    opts.folded
                );
                p.text_fit(&line, 4, fy + 3, 1, INK, layout.width - 8);
                p.text_fit(
                    "most urgent lanes shown individually",
                    4,
                    fy + 11,
                    1,
                    MUTED,
                    layout.width - 8,
                );
            } else {
                let line = format!("+{} MORE LANES FOLDED", opts.folded);
                p.text_fit(&line, 6, fy + 4, 2, INK, layout.width - 12);
                p.text_fit(
                    "counts above are exact - most urgent lanes shown by name",
                    6,
                    fy + 20,
                    1,
                    MUTED,
                    layout.width - 12,
                );
            }
        } else if let Some(lane) = selected {
            if micro {
                let line1 = format!(
                    "{}/{} {} {}",
                    lane.agent,
                    lane.lane,
                    lane.status.as_str(),
                    fmt_age(lane.age_secs(now))
                );
                p.text_fit(&line1, 4, fy + 3, 1, INK, layout.width - 8);
                let note = if opts.folded > 0 {
                    format!("{} (+{} folded)", lane.note, opts.folded)
                } else {
                    lane.note.clone()
                };
                p.text_fit(&note, 4, fy + 11, 1, MUTED, layout.width - 8);
            } else {
                let line1 = format!(
                    "{} - {} - {}",
                    lane.lane,
                    triage::status_word(lane, now),
                    fmt_age_human(lane.age_secs(now))
                );
                p.text_fit(&line1, 6, fy + 4, 2, INK, layout.width - 12);
                let mut note = if lane.agent == "folded" {
                    lane.note.clone()
                } else {
                    format!("{}: {}", lane.agent, lane.note)
                };
                if opts.folded > 0 {
                    note.push_str(&format!(" (+{} more folded)", opts.folded));
                }
                p.text_fit(&note, 6, fy + 20, 1, MUTED, layout.width - 12);
            }
        }
    }

    Canvas {
        width: layout.width,
        height: layout.height,
        pixels: p.px,
    }
}

/// Render an animated GIF: frame 0 steady (held longest), then pulse
/// phases as dirty-rectangle deltas with disposal=1. Human-first
/// unless `FLEET_GIF_MICRO=1`.
pub fn render_gif(fleet: &Fleet, now: i64, opts: &RenderOpts, frames: usize) -> Vec<u8> {
    render_gif_with_micro(fleet, now, opts, frames, micro_requested())
}

/// Render an animated GIF in the requested dialect.
pub fn render_gif_with_micro(
    fleet: &Fleet,
    now: i64,
    opts: &RenderOpts,
    frames: usize,
    micro: bool,
) -> Vec<u8> {
    let frames = frames.clamp(1, MAX_FRAMES);
    let mut canvases = Vec::with_capacity(frames);
    let mut delays = Vec::with_capacity(frames);
    for i in 0..frames {
        let mut o = opts.clone();
        o.frame = i;
        canvases.push(render_with_micro(fleet, now, &o, micro));
        delays.push(if i == 0 { 200 } else { 50 });
    }
    let (w, h) = (canvases[0].width, canvases[0].height);
    let pixels: Vec<Vec<u8>> = canvases.into_iter().map(|c| c.pixels).collect();
    // Bounded by construction (display cap + layout width cap), so
    // dimensions are far below the GIF u16 limit; try_ keeps even a
    // hypothetical invariant break from becoming a panic path here.
    try_encode_animation(&pixels, w, h, &delays).expect("bounded canvas encodes within GIF limits")
}

#[cfg(test)]
mod tests {
    use super::*;

    const NOW: i64 = 1_797_523_420;

    fn lane(name: &str, status: Status) -> Lane {
        Lane::new("demo", name, status, "note", NOW - 300)
    }

    #[test]
    fn micro_env_is_explicit_opt_in() {
        assert!(!micro_from_env_value(None));
        assert!(!micro_from_env_value(Some("")));
        assert!(!micro_from_env_value(Some("0")));
        assert!(!micro_from_env_value(Some("human")));
        assert!(micro_from_env_value(Some("1")));
        assert!(micro_from_env_value(Some(" true ")));
        assert!(micro_from_env_value(Some("YES")));
        assert!(micro_from_env_value(Some("on")));
    }

    #[test]
    fn human_age_words() {
        assert_eq!(fmt_age_human(10), "JUST NOW");
        assert_eq!(fmt_age_human(300), "5 MIN AGO");
        assert_eq!(fmt_age_human(7200), "2 HR AGO");
        assert_eq!(fmt_age_human(90_000), "1 DAY AGO");
        assert_eq!(fmt_age_human(259_200), "3 DAYS AGO");
        assert_eq!(fmt_age_human(-86_400), "BAD TIME");
    }

    #[test]
    fn done_collapses_by_default_not_in_micro() {
        let fleet = Fleet::new(vec![
            lane("publish", Status::NeedsHuman),
            lane("ingest", Status::Done),
            lane("agreement", Status::Done),
            lane("curate", Status::Working),
        ]);
        let human = display_lanes(&fleet, NOW, false);
        assert_eq!(human.done_collapsed, 2);
        assert_eq!(human.folded, 0);
        let names: Vec<&str> = human.lanes.iter().map(|l| l.lane.as_str()).collect();
        assert_eq!(names, ["publish", "curate", "2 DONE"]);
        assert_eq!(human.lanes[2].note, "agreement, ingest");

        let micro = display_lanes_with_micro(&fleet, NOW, false, true);
        assert_eq!(micro.done_collapsed, 0);
        assert_eq!(micro.lanes.len(), 4);
    }

    #[test]
    fn future_done_is_exception_not_collapsed() {
        let mut future = lane("skewed", Status::Done);
        future.ts = NOW + 86_400;
        let fleet = Fleet::new(vec![future, lane("ingest", Status::Done)]);
        let display = display_lanes(&fleet, NOW, false);
        let names: Vec<&str> = display.lanes.iter().map(|l| l.lane.as_str()).collect();
        assert_eq!(names, ["skewed", "1 DONE"]);
        assert_eq!(triage::status_word(&display.lanes[0], NOW), "FAILED");
    }
}
