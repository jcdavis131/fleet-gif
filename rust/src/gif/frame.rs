//! Frames, dirty-rectangle deltas, and GIF block serialization.
//!
//! Delta rule: frame 0 is the full canvas; every later frame is the
//! smallest rectangle covering pixels that changed vs. the previous
//! composited canvas, written with disposal=1 (keep / do-not-dispose),
//! so playback accumulates exactly the canvases the renderer produced.

use super::lzw::{encode, MIN_CODE_SIZE};

/// Disposal method 1: keep the frame, next frame draws over it.
pub const DISPOSAL_KEEP: u8 = 1;
/// Disposal method 2: restore to background after display.
pub const DISPOSAL_BACKGROUND: u8 = 2;
/// Disposal method 3: restore to previous canvas after display.
pub const DISPOSAL_PREVIOUS: u8 = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: usize,
    pub y: usize,
    pub w: usize,
    pub h: usize,
}

impl Rect {
    pub fn area(&self) -> usize {
        self.w * self.h
    }
    pub fn contains(&self, x: usize, y: usize) -> bool {
        x >= self.x && x < self.x + self.w && y >= self.y && y < self.y + self.h
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Frame {
    pub rect: Rect,
    /// Palette indices, row-major, `rect.w * rect.h` long.
    pub pixels: Vec<u8>,
    pub delay_cs: u16,
    pub disposal: u8,
    /// Transparent index for unchanged pixels inside a dirty rect
    /// (doc spec steal). Chosen absent from the frame's changed
    /// pixels, so a real pixel can never quantise to invisible.
    pub transparent: Option<u8>,
}

/// Smallest rectangle covering every pixel that differs between two
/// same-sized canvases, or `None` when they are identical.
pub fn dirty_rect(prev: &[u8], cur: &[u8], w: usize, h: usize) -> Option<Rect> {
    assert_eq!(prev.len(), w * h, "prev canvas size");
    assert_eq!(cur.len(), w * h, "cur canvas size");
    let (mut x0, mut y0, mut x1, mut y1) = (w, h, 0usize, 0usize);
    let mut any = false;
    for y in 0..h {
        let row = y * w;
        for x in 0..w {
            if prev[row + x] != cur[row + x] {
                any = true;
                if x < x0 {
                    x0 = x;
                }
                if y < y0 {
                    y0 = y;
                }
                if x + 1 > x1 {
                    x1 = x + 1;
                }
                if y + 1 > y1 {
                    y1 = y + 1;
                }
            }
        }
    }
    if any {
        Some(Rect {
            x: x0,
            y: y0,
            w: x1 - x0,
            h: y1 - y0,
        })
    } else {
        None
    }
}

/// Crop `canvas` to `rect`.
pub fn crop(canvas: &[u8], w: usize, rect: Rect) -> Vec<u8> {
    let mut out = Vec::with_capacity(rect.area());
    for y in rect.y..rect.y + rect.h {
        out.extend_from_slice(&canvas[y * w + rect.x..y * w + rect.x + rect.w]);
    }
    out
}

/// Bounding boxes of the connected dirty regions between two canvases
/// (4-connectivity), with overlapping boxes merged. Scattered small
/// changes (pulse dots across a heatmap) stay separate small rects
/// instead of one canvas-sized bounding box.
pub fn dirty_components(prev: &[u8], cur: &[u8], w: usize, h: usize) -> Vec<Rect> {
    assert_eq!(prev.len(), w * h, "prev canvas size");
    assert_eq!(cur.len(), w * h, "cur canvas size");
    let mut seen = vec![false; w * h];
    let mut boxes: Vec<Rect> = Vec::new();
    for start in 0..w * h {
        if seen[start] || prev[start] == cur[start] {
            continue;
        }
        // Flood fill this component, tracking its bounding box.
        let (mut x0, mut y0, mut x1, mut y1) = (w, h, 0usize, 0usize);
        let mut stack = vec![start];
        seen[start] = true;
        while let Some(idx) = stack.pop() {
            let (x, y) = (idx % w, idx / w);
            x0 = x0.min(x);
            y0 = y0.min(y);
            x1 = x1.max(x + 1);
            y1 = y1.max(y + 1);
            for (nx, ny) in [
                (x.wrapping_sub(1), y),
                (x + 1, y),
                (x, y.wrapping_sub(1)),
                (x, y + 1),
            ] {
                if nx < w && ny < h {
                    let nidx = ny * w + nx;
                    if !seen[nidx] && prev[nidx] != cur[nidx] {
                        seen[nidx] = true;
                        stack.push(nidx);
                    }
                }
            }
        }
        boxes.push(Rect {
            x: x0,
            y: y0,
            w: x1 - x0,
            h: y1 - y0,
        });
    }
    // Merge overlapping boxes (disjoint pixels can still overlap in
    // box space; overlapping frames would repaint each other).
    let mut merged = true;
    while merged {
        merged = false;
        'outer: for i in 0..boxes.len() {
            for j in i + 1..boxes.len() {
                let (a, b) = (boxes[i], boxes[j]);
                if a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h {
                    let x = a.x.min(b.x);
                    let y = a.y.min(b.y);
                    boxes[i] = Rect {
                        x,
                        y,
                        w: (a.x + a.w).max(b.x + b.w) - x,
                        h: (a.y + a.h).max(b.y + b.h) - y,
                    };
                    boxes.remove(j);
                    merged = true;
                    break 'outer;
                }
            }
        }
    }
    boxes
}

/// Build the frame sequence for a canvas animation: full first frame,
/// dirty-rect deltas (disposal=1) after. An unchanged canvas still gets
/// a 1x1 no-op frame so its delay is honoured.
///
/// When one bounding box would cover more than a quarter of the canvas
/// but the actual changes are scattered components totalling less than
/// half that box, the phase is split into per-component sub-frames.
/// Sub-frames carry 2cs each (browsers clamp 0-1cs delays to 10cs,
/// which would stall playback); the last sub-frame carries the rest
/// of the phase delay, so total phase timing is preserved. Splitting
/// is capped at 26 components so sub-delays never exceed the phase.
/// Small deltas — the common case — stay exactly one frame per phase.
fn delta_frame(
    prev: &[u8],
    canvas: &[u8],
    w: usize,
    rect: Rect,
    delay_cs: u16,
    palette_len: usize,
) -> Frame {
    let mut pixels = crop(canvas, w, rect);
    // Candidate transparent index: unused by changed pixels in rect.
    let mut used = [false; 256];
    let mut unchanged = 0usize;
    for y in rect.y..rect.y + rect.h {
        for x in rect.x..rect.x + rect.w {
            let idx = y * w + x;
            if prev[idx] == canvas[idx] {
                unchanged += 1;
            } else {
                used[canvas[idx] as usize] = true;
            }
        }
    }
    let transparent = if unchanged > 0 {
        (0..palette_len.min(256))
            .find(|&c| !used[c])
            .map(|c| c as u8)
    } else {
        None
    };
    if let Some(t) = transparent {
        let mut n = 0;
        for y in rect.y..rect.y + rect.h {
            for x in rect.x..rect.x + rect.w {
                if prev[y * w + x] == canvas[y * w + x] {
                    pixels[n] = t;
                }
                n += 1;
            }
        }
    }
    Frame {
        rect,
        pixels,
        delay_cs,
        disposal: DISPOSAL_KEEP,
        transparent,
    }
}

pub fn delta_frames(canvases: &[Vec<u8>], w: usize, h: usize, delays_cs: &[u16]) -> Vec<Frame> {
    delta_frames_palette(canvases, w, h, delays_cs, 16)
}

/// [`delta_frames`] for a generic 16/32/64-entry palette.
pub fn delta_frames_palette(
    canvases: &[Vec<u8>],
    w: usize,
    h: usize,
    delays_cs: &[u16],
    palette_len: usize,
) -> Vec<Frame> {
    let mut frames = Vec::with_capacity(canvases.len());
    for (i, canvas) in canvases.iter().enumerate() {
        let delay_cs = delays_cs.get(i).copied().unwrap_or(50);
        if i == 0 {
            frames.push(Frame {
                rect: Rect { x: 0, y: 0, w, h },
                pixels: canvas.clone(),
                delay_cs,
                disposal: DISPOSAL_KEEP,
                transparent: None,
            });
            continue;
        }
        match dirty_rect(&canvases[i - 1], canvas, w, h) {
            None => frames.push(Frame {
                rect: Rect {
                    x: 0,
                    y: 0,
                    w: 1,
                    h: 1,
                },
                pixels: vec![canvas[0]],
                delay_cs,
                disposal: DISPOSAL_KEEP,
                transparent: None,
            }),
            Some(rect) => {
                let components = if rect.area() * 4 > w * h {
                    dirty_components(&canvases[i - 1], canvas, w, h)
                } else {
                    Vec::new()
                };
                let comp_area: usize = components.iter().map(|r| r.area()).sum();
                if components.len() > 1 && components.len() <= 26 && comp_area * 2 < rect.area() {
                    let last = components.len() - 1;
                    let last_delay = delay_cs.saturating_sub(2 * last as u16).max(2);
                    for (j, comp) in components.into_iter().enumerate() {
                        frames.push(delta_frame(
                            &canvases[i - 1],
                            canvas,
                            w,
                            comp,
                            if j == last { last_delay } else { 2 },
                            palette_len,
                        ));
                    }
                } else {
                    frames.push(delta_frame(
                        &canvases[i - 1],
                        canvas,
                        w,
                        rect,
                        delay_cs,
                        palette_len,
                    ));
                }
            }
        }
    }
    frames
}

/// Append sub-block chunking (<=255-byte blocks, zero terminator).
pub fn write_sub_blocks(out: &mut Vec<u8>, data: &[u8]) {
    for chunk in data.chunks(255) {
        out.push(chunk.len() as u8);
        out.extend_from_slice(chunk);
    }
    out.push(0);
}

/// Serialize one frame: Graphic Control Extension + Image Descriptor +
/// LZW image data. No local color table — indices are global-palette.
pub fn write_frame(out: &mut Vec<u8>, frame: &Frame) {
    write_frame_min(out, frame, MIN_CODE_SIZE)
}

/// [`write_frame`] with an explicit LZW minimum code size (4/5/6 for
/// 16/32/64-entry palettes).
pub fn write_frame_min(out: &mut Vec<u8>, frame: &Frame, min_code_size: u8) {
    // GCE: disposal in bits 2..5, transparent flag when set.
    let packed = ((frame.disposal & 0x07) << 2) | u8::from(frame.transparent.is_some());
    out.extend_from_slice(&[0x21, 0xf9, 0x04, packed]);
    out.extend_from_slice(&frame.delay_cs.to_le_bytes());
    out.extend_from_slice(&[frame.transparent.unwrap_or(0), 0x00]);
    // Image descriptor.
    out.push(0x2c);
    out.extend_from_slice(&(frame.rect.x as u16).to_le_bytes());
    out.extend_from_slice(&(frame.rect.y as u16).to_le_bytes());
    out.extend_from_slice(&(frame.rect.w as u16).to_le_bytes());
    out.extend_from_slice(&(frame.rect.h as u16).to_le_bytes());
    out.push(0x00); // no local color table, not interlaced
    out.push(min_code_size);
    write_sub_blocks(out, &encode(&frame.pixels, min_code_size));
}
