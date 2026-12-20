//! Renderer: fleet -> indexed-pixel canvas -> animated GIF.
//!
//! Frame 0 is the whole story (triage header + urgency-sorted cells,
//! steady). Later frames only pulse working lanes, so dirty-rectangle
//! deltas stay tiny.
//! Status is shape + glyph + color, never color alone: needs-human =
//! double frame + `!`, blocked = pause bars + hatch, failed = X
//! corners, stale = dotted frame + `S`.
//!
//! Scale contract: at most [`MAX_DISPLAY_LANES`] cells are drawn.
//! Larger fleets keep their most urgent lanes as individual cells and
//! fold the rest into per-status summary cells (`+N done`, …), with a
//! footer stating the folded count. Header counts always describe the
//! whole fleet exactly, so folding loses per-lane detail, never the
//! triage answer — and the canvas stays bounded at any fleet size.

use crate::font;
use crate::gif::frame::Rect;
use crate::gif::palette::*;
use crate::gif::{palette, try_encode_animation};
use crate::layout::{layout_for_mode, Layout, Mode, MAX_CELLS};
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

/// Lanes actually drawn: urgency-ordered individuals plus, past the
/// display cap, per-status summary cells folding the overflow.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Display {
    pub lanes: Vec<Lane>,
    /// Real lanes represented only by summary cells (0 at/under cap).
    pub folded: usize,
}

fn summary_bucket(lane: &Lane, now: i64) -> (u8, &'static str, Status) {
    if lane.is_future(now) {
        return (1, "failed", Status::Failed);
    }
    match lane.status {
        Status::NeedsHuman => (0, "needs human", Status::NeedsHuman),
        Status::Failed | Status::Unknown => (1, "failed", Status::Failed),
        Status::Blocked => (2, "blocked", Status::Blocked),
        Status::Working if lane.is_stale(now) => (3, "stale", Status::Working),
        Status::Working => (4, "working", Status::Working),
        Status::Done => (5, "done", Status::Done),
    }
}

/// Fold `fleet` to at most [`MAX_DISPLAY_LANES`] display cells. The
/// most urgent lanes stay individual; overflow groups by status
/// bucket into summary cells. Cursor indices in the keyboard hook
/// address this display list, summaries included.
pub fn display_lanes(fleet: &Fleet, now: i64, triage_only: bool) -> Display {
    let visible = visible_lanes(fleet, now, triage_only);
    if visible.len() <= MAX_DISPLAY_LANES {
        return Display {
            lanes: visible.into_iter().cloned().collect(),
            folded: 0,
        };
    }
    // Reserve one cell per summary bucket present in the overflow.
    // Bucket count depends on where the cut falls, so iterate to a
    // fixed point (at most 6 buckets, converges in a few steps).
    let mut individual = MAX_DISPLAY_LANES - 6;
    loop {
        let mut buckets: Vec<u8> = visible[individual..]
            .iter()
            .map(|l| summary_bucket(l, now).0)
            .collect();
        buckets.sort_unstable();
        buckets.dedup();
        let want = MAX_DISPLAY_LANES - buckets.len();
        if want == individual {
            break;
        }
        individual = want;
    }
    let (head, overflow) = visible.split_at(individual);
    let mut lanes: Vec<Lane> = head.iter().map(|l| (*l).clone()).collect();
    // Group overflow by bucket, in urgency order.
    let mut groups: Vec<(u8, &'static str, Status, Vec<&Lane>)> = Vec::new();
    for lane in overflow {
        let (rank, label, status) = summary_bucket(lane, now);
        match groups.iter_mut().find(|g| g.0 == rank) {
            Some(g) => g.3.push(lane),
            None => groups.push((rank, label, status, vec![lane])),
        }
    }
    groups.sort_by_key(|g| g.0);
    for (rank, label, status, members) in groups {
        let count = members.len();
        lanes.push(Lane {
            agent: "folded".to_string(),
            lane: format!("+{} {}", count, label),
            status,
            note: format!("{} lanes folded; header counts exact", count),
            // Oldest member: age/staleness of the summary is honest.
            ts: members.iter().map(|l| l.ts).min().unwrap_or(now),
            seq: u64::MAX - rank as u64,
            ord: u64::MAX - rank as u64,
        });
    }
    Display {
        folded: overflow.len(),
        lanes,
    }
}

/// Minimum canvas width so the exact header label + stamp never clip.
pub fn header_min_width(fleet: &Fleet, now: i64) -> usize {
    let label = triage::header_label(fleet, now);
    let stamp = triage::stamp_hhmmz(now);
    4 + font::text_width(&label, 2) + 8 + font::text_width(&stamp, 1) + 4
}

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
) {
    let fill = fill_color(lane, now);
    let ink = palette::text_on(fill);
    p.fill_rect(r, fill);
    p.border(r, 0, BORDER);

    // Status shapes (shape + glyph, never color alone). A future-dated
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

    // Pulse dot for fresh working lanes on odd frames.
    if lane.status == Status::Working && !lane.is_stale(now) && frame % 2 == 1 {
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

    if selected {
        p.border(r, 0, CURSOR);
        p.border(r, 1, CURSOR);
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

/// Render one canvas. Layout mode is adaptive unless forced.
pub fn render(fleet: &Fleet, now: i64, opts: &RenderOpts) -> Canvas {
    let display = display_lanes(fleet, now, opts.triage_only);
    let lanes: Vec<&Lane> = display.lanes.iter().collect();
    let mode = opts
        .forced_mode
        .unwrap_or_else(|| Mode::for_count(lanes.len()));
    // Footer carries expanded detail, and always appears when lanes
    // are folded so the summary cells are explained on-canvas.
    let footer =
        display.folded > 0 || (opts.expanded && opts.selected.is_some() && !lanes.is_empty());
    let layout = layout_for_mode(lanes.len(), mode, header_min_width(fleet, now), footer);
    let mut opts = opts.clone();
    opts.folded = display.folded;
    render_with_layout(fleet, &lanes, &layout, now, &opts)
}

/// Render with a precomputed layout (must match `lanes.len()`).
pub fn render_with_layout(
    fleet: &Fleet,
    lanes: &[&Lane],
    layout: &Layout,
    now: i64,
    opts: &RenderOpts,
) -> Canvas {
    let mut p = Painter {
        w: layout.width,
        h: layout.height,
        px: vec![BG; layout.width * layout.height],
    };

    // Triage header: tier band, exact counts, freshness stamp.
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
    p.text(&triage::header_label(fleet, now), 4, 3, 2, hink);
    let stamp = triage::stamp_hhmmz(now);
    let sx = layout.width - 4 - font::text_width(&stamp, 1);
    p.text(&stamp, sx, 5, 1, hink);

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
        if selected.is_none() && opts.folded > 0 {
            let fy = layout.height - layout.footer_h;
            for x in 0..layout.width {
                p.set(x, fy, BORDER);
            }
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
        } else if let Some(lane) = selected {
            let fy = layout.height - layout.footer_h;
            for x in 0..layout.width {
                p.set(x, fy, BORDER);
            }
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
        }
    }

    Canvas {
        width: layout.width,
        height: layout.height,
        pixels: p.px,
    }
}

/// Render an animated GIF: frame 0 steady (held longest), then pulse
/// phases as dirty-rectangle deltas with disposal=1.
pub fn render_gif(fleet: &Fleet, now: i64, opts: &RenderOpts, frames: usize) -> Vec<u8> {
    let frames = frames.clamp(1, MAX_FRAMES);
    let mut canvases = Vec::with_capacity(frames);
    let mut delays = Vec::with_capacity(frames);
    for i in 0..frames {
        let mut o = opts.clone();
        o.frame = i;
        canvases.push(render(fleet, now, &o));
        delays.push(if i == 0 { 200 } else { 50 });
    }
    let (w, h) = (canvases[0].width, canvases[0].height);
    let pixels: Vec<Vec<u8>> = canvases.into_iter().map(|c| c.pixels).collect();
    // Bounded by construction (display cap + layout width cap), so
    // dimensions are far below the GIF u16 limit; try_ keeps even a
    // hypothetical invariant break from becoming a panic path here.
    try_encode_animation(&pixels, w, h, &delays).expect("bounded canvas encodes within GIF limits")
}
