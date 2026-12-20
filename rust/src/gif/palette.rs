//! Fixed 16-color palette (GIF global color table, 4-bit indices).
//!
//! A fixed palette is what makes delta frames and micro-appends possible:
//! every frame shares indices, so a dirty rectangle never needs a local
//! color table. Values steal the dark preset from `main.rs`/`theme.py`.

pub const BG: u8 = 0;
pub const INK: u8 = 1;
pub const WORKING: u8 = 2;
pub const DONE: u8 = 3;
pub const BLOCKED: u8 = 4;
pub const NEEDS_HUMAN: u8 = 5;
pub const FAILED: u8 = 6;
pub const STALLED: u8 = 7;
pub const PULSE: u8 = 8;
pub const MUTED: u8 = 9;
pub const BORDER: u8 = 10;
pub const ARROW: u8 = 11;
pub const HEADER_ALERT: u8 = 12;
pub const HEADER_WARN: u8 = 13;
pub const HEADER_OK: u8 = 14;
/// Selection cursor accent (keyboard hook).
pub const CURSOR: u8 = 15;

pub const PALETTE: [[u8; 3]; 16] = [
    [0x12, 0x14, 0x1a], // bg
    [0xf0, 0xf2, 0xf5], // ink
    [0x22, 0xa0, 0x46], // working
    [0x2d, 0x5f, 0xb4], // done
    [0xd7, 0x7d, 0x19], // blocked
    [0xd2, 0x23, 0x23], // needs_human
    [0xb9, 0x28, 0x8c], // failed
    [0xf0, 0xd2, 0x28], // stalled
    [0x78, 0xf0, 0x96], // pulse
    [0xa5, 0xac, 0xb9], // muted
    [0x28, 0x2c, 0x36], // border
    [0x78, 0x82, 0x8f], // arrow
    [0xd2, 0x23, 0x23], // header_alert
    [0xf0, 0xd2, 0x28], // header_warn
    [0x22, 0xa0, 0x46], // header_ok
    [0x56, 0xb4, 0xe9], // cursor
];

fn luminance(p: [u8; 3]) -> f64 {
    let f = |v: u8| {
        let v = v as f64 / 255.0;
        if v <= 0.03928 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    };
    0.2126 * f(p[0]) + 0.7152 * f(p[1]) + 0.0722 * f(p[2])
}

/// Text color on a fill: whichever of bg/ink contrasts more (never
/// white-on-yellow). Returns [`BG`] or [`INK`].
pub fn text_on(fill: u8) -> u8 {
    let l = luminance(PALETTE[fill as usize & 0x0f]);
    let ratio = |i: u8| {
        let x = luminance(PALETTE[i as usize]);
        (l.max(x) + 0.05) / (l.min(x) + 0.05)
    };
    if ratio(BG) >= ratio(INK) {
        BG
    } else {
        INK
    }
}

/// Generic bounded palette (doc spec steal): 16/32/64 entries,
/// power-of-two padded, nearest-colour matching. The fixed 16-colour
/// [`PALETTE`] remains the fleet default (delta/micro-append parity);
/// this serves embedders rendering arbitrary RGB into a GIF table.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Palette {
    pub colors: Vec<[u8; 3]>,
    pub transparent_index: u8,
    pub size_power: u8,
}

impl Palette {
    pub fn from_colors(mut colors: Vec<[u8; 3]>, transparent_index: u8) -> Result<Self, String> {
        if colors.is_empty() {
            return Err("palette must not be empty".into());
        }
        let target = match colors.len() {
            1..=16 => 16,
            17..=32 => 32,
            33..=64 => 64,
            n => return Err(format!("palette size {n} exceeds maximum 64")),
        };
        if transparent_index as usize >= target {
            return Err(format!(
                "transparent index {transparent_index} out of bounds for {target}"
            ));
        }
        colors.resize(target, [0, 0, 0]);
        let size_power = match target {
            16 => 4,
            32 => 5,
            _ => 6,
        };
        Ok(Self {
            colors,
            transparent_index,
            size_power,
        })
    }
    #[inline]
    pub fn min_code_size(&self) -> u8 {
        self.size_power
    }
    #[inline]
    pub fn gct_size_field(&self) -> u8 {
        (self.size_power - 1) & 0x07
    }
    pub fn global_color_table_bytes(&self) -> Vec<u8> {
        self.colors.iter().flat_map(|c| *c).collect()
    }
    /// Nearest index by squared Euclidean RGB distance, skipping the
    /// transparent slot (a real pixel must never quantise to invisible).
    pub fn nearest_index(&self, rgb: [u8; 3]) -> u8 {
        let mut best = if self.transparent_index == 0 { 1 } else { 0 };
        let mut min = u32::MAX;
        for (i, c) in self.colors.iter().enumerate() {
            if i as u8 == self.transparent_index {
                continue;
            }
            let d = |a: u8, b: u8| {
                let x = a as i32 - b as i32;
                (x * x) as u32
            };
            let dist = d(rgb[0], c[0]) + d(rgb[1], c[1]) + d(rgb[2], c[2]);
            if dist < min {
                min = dist;
                best = i as u8;
                if dist == 0 {
                    break;
                }
            }
        }
        best
    }
    /// Doc's 32-colour dark palette. Typo fixed: `[1da, 54, 44]` is not
    /// Rust; critical red is `[218, 54, 44]` (#da362c).
    pub fn default_dark_32() -> Self {
        let colors: Vec<[u8; 3]> = vec![
            [0, 0, 0],
            [13, 17, 23],
            [22, 27, 34],
            [48, 54, 61],
            [230, 237, 243],
            [139, 148, 158],
            [63, 185, 80],
            [25, 68, 37],
            [248, 81, 73],
            [219, 97, 162],
            [210, 153, 34],
            [110, 118, 129],
            [88, 166, 255],
            [18, 22, 29],
            [255, 211, 61],
            [88, 96, 105],
            [31, 111, 235],
            [56, 139, 253],
            [163, 113, 247],
            [187, 128, 255],
            [240, 136, 62],
            [46, 160, 67],
            [33, 38, 45],
            [110, 64, 201],
            [158, 106, 3],
            [218, 54, 44],
            [38, 44, 54],
            [126, 231, 135],
            [255, 166, 87],
            [201, 209, 217],
            [1, 4, 9],
            [255, 255, 255],
        ];
        Self {
            colors,
            transparent_index: 0,
            size_power: 5,
        }
    }
}
