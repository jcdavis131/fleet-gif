//! Adaptive layout by fleet size.
//!
//! | lanes   | mode       | shape                                             |
//! |---------|------------|---------------------------------------------------|
//! | 1–4     | Cards      | big cards: glyph, lane, agent, note, age          |
//! | 5–12    | Flowchart  | stage-like cells with connector arrows            |
//! | 13–36   | Clustered  | compact cells, urgency bands read as clusters     |
//! | 37+     | Heatmap    | dense glyph tiles, pattern over detail            |
//!
//! Geometry widens to `min_width` (header label + stamp) rather than
//! truncating exact counts. Cell positions are row-major in triage
//! order; every position lies inside the canvas and none overlap.
//!
//! Canvas size is bounded by construction: at most [`MAX_CELLS`]
//! cells are ever laid out (the renderer folds overflow lanes into
//! summary cells before layout, so no lane is silently dropped), and
//! `min_width` is clamped to [`MAX_WIDTH`]. Width/height therefore
//! stay far below the GIF u16 dimension limit at any fleet size —
//! scale can never panic or allocate an unbounded canvas.

use crate::gif::frame::Rect;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Cards,
    Flowchart,
    Clustered,
    Heatmap,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Cards => "cards",
            Mode::Flowchart => "flowchart",
            Mode::Clustered => "clustered",
            Mode::Heatmap => "heatmap",
        }
    }

    /// The adaptive rule. 0 lanes renders as one Cards placeholder.
    pub fn for_count(n: usize) -> Mode {
        match n {
            0..=4 => Mode::Cards,
            5..=12 => Mode::Flowchart,
            13..=36 => Mode::Clustered,
            _ => Mode::Heatmap,
        }
    }

    /// Cycle order for the keyboard hook's `v` (view) key.
    pub fn next(self) -> Mode {
        match self {
            Mode::Cards => Mode::Flowchart,
            Mode::Flowchart => Mode::Clustered,
            Mode::Clustered => Mode::Heatmap,
            Mode::Heatmap => Mode::Cards,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Layout {
    pub mode: Mode,
    pub cols: usize,
    pub rows: usize,
    pub cell_w: usize,
    pub cell_h: usize,
    pub gap: usize,
    pub header_h: usize,
    /// Footer strip height (expanded detail); 0 when collapsed.
    pub footer_h: usize,
    pub width: usize,
    pub height: usize,
    /// One rect per displayed lane, row-major. Empty when n == 0, but the
    /// canvas is still sized for one placeholder cell.
    pub positions: Vec<Rect>,
}

pub const HEADER_H: usize = 16;
pub const FOOTER_H: usize = 18;
/// Hard display cap: cells laid out at once. Fleets larger than this
/// fold into summary cells in the renderer (header counts stay exact).
pub const MAX_CELLS: usize = 64;
/// Hard canvas width cap, whatever `min_width` a caller asks for.
pub const MAX_WIDTH: usize = 4096;

fn geometry(mode: Mode, n: usize) -> (usize, usize, usize) {
    // (cols, cell_w, cell_h); gap chosen by caller per mode.
    match mode {
        Mode::Cards => (n.clamp(1, 2), 150, 52),
        Mode::Flowchart => (3, 104, 42),
        Mode::Clustered => (6, 66, 34),
        Mode::Heatmap => (12, 30, 24),
    }
}

fn gap_for(mode: Mode) -> usize {
    match mode {
        // Flowchart needs room for connector arrows between cells.
        Mode::Flowchart => 8,
        Mode::Cards => 4,
        Mode::Clustered => 3,
        Mode::Heatmap => 2,
    }
}

/// Layout for `n` lanes in `mode`, widened to at least `min_width`
/// pixels (exact header counts are never clipped). `footer` reserves
/// the expanded-detail strip.
pub fn layout_for_mode(n: usize, mode: Mode, min_width: usize, footer: bool) -> Layout {
    // Bounded canvas: never lay out more than MAX_CELLS cells, never
    // widen past MAX_WIDTH. The renderer folds before this point, so
    // clamping here is a backstop, not a silent lane drop.
    let n = n.min(MAX_CELLS);
    let min_width = min_width.min(MAX_WIDTH);
    let (cols, mut cell_w, cell_h) = geometry(mode, n);
    let gap = gap_for(mode);
    let rows = if n == 0 { 1 } else { (n + cols - 1) / cols };
    let width_for = |cw: usize| cols * cw + (cols + 1) * gap;
    if width_for(cell_w) < min_width {
        // Widen cells, keep the mode's column count.
        cell_w = (min_width.saturating_sub((cols + 1) * gap) + cols - 1) / cols;
    }
    if width_for(cell_w) > MAX_WIDTH {
        // Rounding up must not breach the hard width cap.
        cell_w = MAX_WIDTH.saturating_sub((cols + 1) * gap) / cols;
    }
    let width = width_for(cell_w);
    let footer_h = if footer { FOOTER_H } else { 0 };
    let height = HEADER_H + rows * cell_h + (rows + 1) * gap + footer_h;
    let positions = (0..n)
        .map(|i| {
            let (col, row) = (i % cols, i / cols);
            Rect {
                x: gap + col * (cell_w + gap),
                y: HEADER_H + gap + row * (cell_h + gap),
                w: cell_w,
                h: cell_h,
            }
        })
        .collect();
    Layout {
        mode,
        cols,
        rows,
        cell_w,
        cell_h,
        gap,
        header_h: HEADER_H,
        footer_h,
        width,
        height,
        positions,
    }
}

/// Adaptive layout: mode chosen by lane count.
pub fn layout_for(n: usize, min_width: usize, footer: bool) -> Layout {
    layout_for_mode(n, Mode::for_count(n), min_width, footer)
}
