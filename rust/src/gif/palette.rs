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
