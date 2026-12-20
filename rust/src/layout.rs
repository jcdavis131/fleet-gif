//! Adaptive layout by fleet size, human-first by default.
//!
//! | lanes   | mode       | shape                                             |
//! |---------|------------|---------------------------------------------------|
//! | 1–4     | Cards      | big cards: lane name, status word, note, age      |
//! | 5–12    | Flowchart  | stage-like cells with connector arrows            |
//! | 13–36   | Clustered  | roomy cells, lane name + status word on each      |
//! | 37+     | Heatmap    | named tiles — lane name, never a bare number      |
//!
//! Human geometry is deliberately big: every cell fits its lane
//! name and plain status word at readable type, the header band
//! holds a big verdict line, a two-row color legend with exact
//! counts, and a named-exceptions line. The old dense geometry
//! (glyph + index tiles, one-line cryptic header) survives only
//! behind the explicit micro opt-in
//! ([`layout_for_mode_styled`] with `micro = true`, driven by the
//! renderer's `FLEET_GIF_MICRO=1` env var).
//!
//! Geometry widens to `min_width` (exact counts) rather than
//! truncating them. Cell positions are row-major in triage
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

/// Human header band: big verdict line + two legend/count rows +
/// named-exceptions lines, with padding. See renderer header drawing
/// for the exact row offsets inside this band.
pub const HEADER_H: usize = 84;
/// Human footer strip: status line at big type + note line.
pub const FOOTER_H: usize = 30;
/// Micro header/footer: the old one-line cryptic band, opt-in only.
pub const MICRO_HEADER_H: usize = 16;
pub const MICRO_FOOTER_H: usize = 18;
/// Hard display cap: cells laid out at once. Fleets larger than this
/// fold into summary cells in the renderer (header counts stay exact).
pub const MAX_CELLS: usize = 64;
/// Hard canvas width cap, whatever `min_width` a caller asks for.
pub const MAX_WIDTH: usize = 4096;

fn geometry(mode: Mode, n: usize, micro: bool) -> (usize, usize, usize) {
    // (cols, cell_w, cell_h); gap chosen by caller per mode.
    if micro {
        // The pre-human dense geometry, byte-for-byte.
        return match mode {
            Mode::Cards => (n.clamp(1, 2), 150, 52),
            Mode::Flowchart => (3, 104, 42),
            Mode::Clustered => (6, 66, 34),
            Mode::Heatmap => (12, 30, 24),
        };
    }
    // Human geometry: every cell fits a lane name at scale-2 type
    // (7 chars even on heatmap tiles) plus its status word.
    // Widths land near 500px in every mode so the header legend
    // rows and cell grid read at one consistent scale.
    match mode {
        Mode::Cards => (n.clamp(1, 2), 240, 76),
        Mode::Flowchart => (3, 156, 62),
        Mode::Clustered => (3, 160, 54),
        Mode::Heatmap => (4, 118, 46),
    }
}

fn gap_for(mode: Mode, micro: bool) -> usize {
    if micro {
        return match mode {
            // Flowchart needs room for connector arrows between cells.
            Mode::Flowchart => 8,
            Mode::Cards => 4,
            Mode::Clustered => 3,
            Mode::Heatmap => 2,
        };
    }
    match mode {
        Mode::Flowchart => 8,
        Mode::Cards | Mode::Clustered => 6,
        Mode::Heatmap => 5,
    }
}

/// Human-first layout for `n` lanes in `mode`, widened to at least
/// `min_width` pixels (exact counts are never clipped). `footer`
/// reserves the expanded-detail strip.
pub fn layout_for_mode(n: usize, mode: Mode, min_width: usize, footer: bool) -> Layout {
    layout_for_mode_styled(n, mode, min_width, footer, false)
}

/// Layout in the requested dialect. `micro = true` is the explicit
/// opt-in dense geometry; the default (`false`) is human-first.
pub fn layout_for_mode_styled(
    n: usize,
    mode: Mode,
    min_width: usize,
    footer: bool,
    micro: bool,
) -> Layout {
    // Bounded canvas: never lay out more than MAX_CELLS cells, never
    // widen past MAX_WIDTH. The renderer folds before this point, so
    // clamping here is a backstop, not a silent lane drop.
    let n = n.min(MAX_CELLS);
    let min_width = min_width.min(MAX_WIDTH);
    let (cols, mut cell_w, cell_h) = geometry(mode, n, micro);
    let gap = gap_for(mode, micro);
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
    let header_h = if micro { MICRO_HEADER_H } else { HEADER_H };
    let footer_h = if footer {
        if micro {
            MICRO_FOOTER_H
        } else {
            FOOTER_H
        }
    } else {
        0
    };
    let height = header_h + rows * cell_h + (rows + 1) * gap + footer_h;
    let positions = (0..n)
        .map(|i| {
            let (col, row) = (i % cols, i / cols);
            Rect {
                x: gap + col * (cell_w + gap),
                y: header_h + gap + row * (cell_h + gap),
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
        header_h,
        footer_h,
        width,
        height,
        positions,
    }
}

/// Adaptive human-first layout: mode chosen by lane count.
pub fn layout_for(n: usize, min_width: usize, footer: bool) -> Layout {
    layout_for_mode(n, Mode::for_count(n), min_width, footer)
}

/// Adaptive layout in the requested dialect.
pub fn layout_for_styled(n: usize, min_width: usize, footer: bool, micro: bool) -> Layout {
    layout_for_mode_styled(n, Mode::for_count(n), min_width, footer, micro)
}
