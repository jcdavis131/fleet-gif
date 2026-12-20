//! 5x5 bitmap font + pixel-width measurement and truncation.
//!
//! Truncation contract: text that does not fit is cut to whole glyphs and
//! terminated with `..` when there is room for the marker, so a clipped
//! label never looks complete. Exact counts are the exception — callers
//! widen geometry for counts instead of truncating them (see
//! [`crate::layout`] `min_width` and [`crate::triage::header_label`]).

/// Glyph cell width in pixels at scale 1 (5 px glyph + 1 px tracking).
pub const ADVANCE: usize = 6;
pub const GLYPH_W: usize = 5;
pub const GLYPH_H: usize = 5;

/// 5 rows of 5 bits; bit 4 is the leftmost pixel. Lowercase renders as
/// uppercase (the fleet vocabulary is short labels, not prose).
pub fn glyph(c: char) -> [u8; 5] {
    match c.to_ascii_uppercase() {
        'A' => [0b01110, 0b10001, 0b11111, 0b10001, 0b10001],
        'B' => [0b11110, 0b10001, 0b11110, 0b10001, 0b11110],
        'C' => [0b01110, 0b10001, 0b10000, 0b10001, 0b01110],
        'D' => [0b11110, 0b10001, 0b10001, 0b10001, 0b11110],
        'E' => [0b11111, 0b10000, 0b11110, 0b10000, 0b11111],
        'F' => [0b11111, 0b10000, 0b11110, 0b10000, 0b10000],
        'G' => [0b01110, 0b10001, 0b10111, 0b10001, 0b01111],
        'H' => [0b10001, 0b10001, 0b11111, 0b10001, 0b10001],
        'I' => [0b01110, 0b00100, 0b00100, 0b00100, 0b01110],
        'J' => [0b00111, 0b00010, 0b00010, 0b10010, 0b01100],
        'K' => [0b10001, 0b10010, 0b11100, 0b10010, 0b10001],
        'L' => [0b10000, 0b10000, 0b10000, 0b10000, 0b11111],
        'M' => [0b10001, 0b11011, 0b10101, 0b10001, 0b10001],
        'N' => [0b10001, 0b11001, 0b10101, 0b10011, 0b10001],
        'O' => [0b01110, 0b10001, 0b10001, 0b10001, 0b01110],
        'P' => [0b11110, 0b10001, 0b11110, 0b10000, 0b10000],
        'Q' => [0b01110, 0b10001, 0b10101, 0b10010, 0b01101],
        'R' => [0b11110, 0b10001, 0b11110, 0b10010, 0b10001],
        'S' => [0b01111, 0b10000, 0b01110, 0b00001, 0b11110],
        'T' => [0b11111, 0b00100, 0b00100, 0b00100, 0b00100],
        'U' => [0b10001, 0b10001, 0b10001, 0b10001, 0b01110],
        'V' => [0b10001, 0b10001, 0b10001, 0b01010, 0b00100],
        'W' => [0b10001, 0b10001, 0b10101, 0b10101, 0b01010],
        'X' => [0b10001, 0b01010, 0b00100, 0b01010, 0b10001],
        'Y' => [0b10001, 0b01010, 0b00100, 0b00100, 0b00100],
        'Z' => [0b11111, 0b00010, 0b00100, 0b01000, 0b11111],
        '0' => [0b01110, 0b10001, 0b10011, 0b10101, 0b01110],
        '1' => [0b00100, 0b01100, 0b00100, 0b00100, 0b01110],
        '2' => [0b01110, 0b10001, 0b00010, 0b00100, 0b11111],
        '3' => [0b11110, 0b00001, 0b01110, 0b00001, 0b11110],
        '4' => [0b00010, 0b00110, 0b01010, 0b11111, 0b00010],
        '5' => [0b11111, 0b10000, 0b11110, 0b00001, 0b11110],
        '6' => [0b01110, 0b10000, 0b11110, 0b10001, 0b01110],
        '7' => [0b11111, 0b00001, 0b00010, 0b00100, 0b00100],
        '8' => [0b01110, 0b10001, 0b01110, 0b10001, 0b01110],
        '9' => [0b01110, 0b10001, 0b01111, 0b00001, 0b01110],
        '!' => [0b00100, 0b00100, 0b00100, 0b00000, 0b00100],
        '?' => [0b01110, 0b10001, 0b00010, 0b00100, 0b00100],
        '.' => [0, 0, 0, 0, 0b00100],
        ',' => [0, 0, 0, 0b00100, 0b01000],
        ':' => [0, 0b00100, 0, 0b00100, 0],
        ';' => [0, 0b00100, 0, 0b00100, 0b01000],
        '/' => [0b00001, 0b00010, 0b00100, 0b01000, 0b10000],
        '\\' => [0b10000, 0b01000, 0b00100, 0b00010, 0b00001],
        '-' => [0, 0, 0b01110, 0, 0],
        '_' => [0, 0, 0, 0, 0b11111],
        '+' => [0, 0b00100, 0b01110, 0b00100, 0],
        '=' => [0, 0b01110, 0, 0b01110, 0],
        '%' => [0b11001, 0b11010, 0b00100, 0b01011, 0b10011],
        '(' => [0b00010, 0b00100, 0b00100, 0b00100, 0b00010],
        ')' => [0b01000, 0b00100, 0b00100, 0b00100, 0b01000],
        '[' => [0b01110, 0b01000, 0b01000, 0b01000, 0b01110],
        ']' => [0b01110, 0b00010, 0b00010, 0b00010, 0b01110],
        '#' => [0b01010, 0b11111, 0b01010, 0b11111, 0b01010],
        '*' => [0b00100, 0b10101, 0b01110, 0b10101, 0b00100],
        '>' => [0b01000, 0b00100, 0b00010, 0b00100, 0b01000],
        '<' => [0b00010, 0b00100, 0b01000, 0b00100, 0b00010],
        '\'' => [0b00100, 0b00100, 0b01000, 0, 0],
        '"' => [0b01010, 0b01010, 0, 0, 0],
        '|' => [0b00100, 0b00100, 0b00100, 0b00100, 0b00100],
        '@' => [0b01110, 0b10001, 0b10111, 0b10000, 0b01110],
        _ => [0; 5], // space and anything unmapped
    }
}

/// Pixel width of `s` at `scale` (no trailing tracking pixel).
pub fn text_width(s: &str, scale: usize) -> usize {
    let n = s.chars().count();
    if n == 0 {
        0
    } else {
        n * ADVANCE * scale - scale
    }
}

/// How many whole glyphs fit in `max_px` at `scale`.
pub fn chars_that_fit(max_px: usize, scale: usize) -> usize {
    if scale == 0 || max_px < GLYPH_W * scale {
        0
    } else {
        (max_px + scale) / (ADVANCE * scale)
    }
}

/// Truncate `s` to fit `max_px` at `scale`. If anything was cut and at
/// least 3 glyph slots fit, the result ends with `..` so the clip is
/// visible. The returned string always fits: `text_width(out) <= max_px`
/// (or is empty when not even one glyph fits).
pub fn truncate(s: &str, max_px: usize, scale: usize) -> String {
    let fit = chars_that_fit(max_px, scale);
    if fit == 0 {
        return String::new();
    }
    let chars: Vec<char> = s.chars().collect();
    if chars.len() <= fit {
        return s.to_string();
    }
    if fit >= 3 {
        let mut out: String = chars[..fit - 2].iter().collect();
        out.push_str("..");
        out
    } else {
        chars[..fit].iter().collect()
    }
}

/// Draw `s` into an indexed pixel buffer of row width `w`, clipped to the
/// buffer. Returns the x just past the last glyph.
pub fn draw_text(
    px: &mut [u8],
    w: usize,
    s: &str,
    ox: usize,
    oy: usize,
    scale: usize,
    color: u8,
) -> usize {
    let h = if w == 0 { 0 } else { px.len() / w };
    let mut x = ox;
    for c in s.chars() {
        draw_glyph(px, w, h, c, x, oy, scale, color);
        x += ADVANCE * scale;
    }
    x
}

#[allow(clippy::too_many_arguments)]
pub fn draw_glyph(
    px: &mut [u8],
    w: usize,
    h: usize,
    c: char,
    ox: usize,
    oy: usize,
    scale: usize,
    color: u8,
) {
    let g = glyph(c);
    for (ry, row) in g.iter().enumerate() {
        for rx in 0..GLYPH_W {
            if row >> (4 - rx) & 1 == 1 {
                for dy in 0..scale {
                    for dx in 0..scale {
                        let (x, y) = (ox + rx * scale + dx, oy + ry * scale + dy);
                        if x < w && y < h {
                            px[y * w + x] = color;
                        }
                    }
                }
            }
        }
    }
}
