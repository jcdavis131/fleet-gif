//! GIF89a encode/decode over the fixed 16-color palette.
//!
//! Encoder: header, logical screen descriptor, global color table,
//! NETSCAPE2.0 loop extension, delta frames (see [`frame`]), trailer.
//! Decoder: full block walk (extensions, local color tables, interlace
//! de-ordering) with disposal 1/2/3 compositing, so roundtrip tests
//! compare composited canvases, not just block structure. Decoder
//! allocations are capped (`MAX_PIXELS`, frame count, retained canvas
//! bytes) and the LZW minimum code size is validated, so a hostile
//! header cannot turn a tiny file into a multi-gigabyte allocation.

pub mod frame;
pub mod lzw;
pub mod palette;

pub use frame::{
    delta_frames, delta_frames_palette, dirty_components, dirty_rect, Frame, Rect, DISPOSAL_KEEP,
};
pub use palette::{Palette, PALETTE};

/// Decoder caps: pixels per canvas/frame, frames per file, and total
/// retained composited-canvas bytes across frames.
pub const MAX_PIXELS: usize = lzw::MAX_PIXELS;
pub const MAX_FRAMES: usize = 4096;
pub const MAX_DECODED_BYTES: usize = 256 * 1024 * 1024;

/// Encode same-sized indexed canvases as an animated GIF: full first
/// frame, dirty-rectangle deltas with disposal=1 after, looping forever.
///
/// Fallible form: dimensions past the GIF u16 limit, empty input,
/// canvas size mismatches, and out-of-palette indices are errors,
/// never panics or silent u16 truncation.
pub fn try_encode_animation(
    canvases: &[Vec<u8>],
    w: usize,
    h: usize,
    delays_cs: &[u16],
) -> Result<Vec<u8>, GifError> {
    if canvases.is_empty() || w == 0 || h == 0 || w > u16::MAX as usize || h > u16::MAX as usize {
        return Err(GifError::BadDimensions { w, h });
    }
    let pixels = w.checked_mul(h).ok_or(GifError::BadDimensions { w, h })?;
    for c in canvases {
        if c.len() != pixels {
            return Err(GifError::BadDimensions { w, h });
        }
        if let Some(&bad) = c.iter().find(|&&px| px >= 16) {
            return Err(GifError::BadIndex(bad));
        }
    }
    let mut out = Vec::new();
    out.extend_from_slice(b"GIF89a");
    out.extend_from_slice(&(w as u16).to_le_bytes());
    out.extend_from_slice(&(h as u16).to_le_bytes());
    // GCT present, 8-bit color resolution, 16-entry table (size field 3).
    out.extend_from_slice(&[0xf3, 0x00, 0x00]);
    for rgb in PALETTE {
        out.extend_from_slice(&rgb);
    }
    // NETSCAPE2.0 looping extension, loop count 0 = forever.
    out.extend_from_slice(&[0x21, 0xff, 0x0b]);
    out.extend_from_slice(b"NETSCAPE2.0");
    out.extend_from_slice(&[0x03, 0x01, 0x00, 0x00, 0x00]);
    for f in delta_frames(canvases, w, h, delays_cs) {
        frame::write_frame(&mut out, &f);
    }
    out.push(0x3b); // trailer
    Ok(out)
}

/// Encode with a generic 16/32/64-entry [`Palette`] (doc spec steal).
/// Same delta/disposal=1/transparent-unchanged rules; indices must fit
/// the palette. The fixed 16-colour path stays the fleet default.
pub fn try_encode_animation_palette(
    canvases: &[Vec<u8>],
    w: usize,
    h: usize,
    delays_cs: &[u16],
    palette: &Palette,
) -> Result<Vec<u8>, GifError> {
    if canvases.is_empty() || w == 0 || h == 0 || w > u16::MAX as usize || h > u16::MAX as usize {
        return Err(GifError::BadDimensions { w, h });
    }
    let pixels = w.checked_mul(h).ok_or(GifError::BadDimensions { w, h })?;
    for c in canvases {
        if c.len() != pixels {
            return Err(GifError::BadDimensions { w, h });
        }
        if let Some(&bad) = c.iter().find(|&&px| px as usize >= palette.colors.len()) {
            return Err(GifError::BadIndex(bad));
        }
    }
    let mut out = Vec::new();
    out.extend_from_slice(b"GIF89a");
    out.extend_from_slice(&(w as u16).to_le_bytes());
    out.extend_from_slice(&(h as u16).to_le_bytes());
    out.extend_from_slice(&[0xf0 | palette.gct_size_field(), 0x00, 0x00]);
    out.extend_from_slice(&palette.global_color_table_bytes());
    out.extend_from_slice(&[0x21, 0xff, 0x0b]);
    out.extend_from_slice(b"NETSCAPE2.0");
    out.extend_from_slice(&[0x03, 0x01, 0x00, 0x00, 0x00]);
    for f in delta_frames_palette(canvases, w, h, delays_cs, palette.colors.len()) {
        frame::write_frame_min(&mut out, &f, palette.min_code_size());
    }
    out.push(0x3b);
    Ok(out)
}

/// Encode, panicking on invalid input (programmer error). Callers with
/// untrusted dimensions must use [`try_encode_animation`].
pub fn encode_animation(canvases: &[Vec<u8>], w: usize, h: usize, delays_cs: &[u16]) -> Vec<u8> {
    try_encode_animation(canvases, w, h, delays_cs).expect("valid canvases for encode_animation")
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DecodedFrame {
    pub rect: Rect,
    pub delay_cs: u16,
    pub disposal: u8,
    /// Full composited canvas after this frame is drawn.
    pub canvas: Vec<u8>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Decoded {
    pub width: usize,
    pub height: usize,
    pub frames: Vec<DecodedFrame>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum GifError {
    BadMagic,
    Truncated,
    BadBlock(u8),
    /// Zero/oversized dimensions, or a canvas that does not match them.
    BadDimensions {
        w: usize,
        h: usize,
    },
    /// Palette index outside the fixed 16-color table.
    BadIndex(u8),
    /// Decoder allocation cap exceeded (pixels/frames/retained bytes).
    TooLarge(&'static str),
    Lzw(lzw::LzwError),
}

impl std::fmt::Display for GifError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            GifError::BadMagic => write!(f, "gif: bad magic (not GIF87a/89a)"),
            GifError::Truncated => write!(f, "gif: truncated file"),
            GifError::BadBlock(b) => write!(f, "gif: unknown block 0x{:02x}", b),
            GifError::BadDimensions { w, h } => {
                write!(f, "gif: bad dimensions {}x{}", w, h)
            }
            GifError::BadIndex(i) => write!(f, "gif: palette index {} out of range", i),
            GifError::TooLarge(what) => write!(f, "gif: too large ({})", what),
            GifError::Lzw(e) => write!(f, "gif: {}", e),
        }
    }
}
impl std::error::Error for GifError {}
impl From<lzw::LzwError> for GifError {
    fn from(e: lzw::LzwError) -> Self {
        GifError::Lzw(e)
    }
}

struct Cursor<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Cursor<'a> {
    fn byte(&mut self) -> Result<u8, GifError> {
        let b = *self.data.get(self.pos).ok_or(GifError::Truncated)?;
        self.pos += 1;
        Ok(b)
    }
    fn bytes(&mut self, n: usize) -> Result<&'a [u8], GifError> {
        let end = self.pos.checked_add(n).ok_or(GifError::Truncated)?;
        let s = self.data.get(self.pos..end).ok_or(GifError::Truncated)?;
        self.pos = end;
        Ok(s)
    }
    fn u16le(&mut self) -> Result<usize, GifError> {
        let b = self.bytes(2)?;
        Ok(u16::from_le_bytes([b[0], b[1]]) as usize)
    }
    fn sub_blocks(&mut self) -> Result<Vec<u8>, GifError> {
        let mut out = Vec::new();
        loop {
            let n = self.byte()? as usize;
            if n == 0 {
                return Ok(out);
            }
            out.extend_from_slice(self.bytes(n)?);
        }
    }
    fn skip_sub_blocks(&mut self) -> Result<(), GifError> {
        loop {
            let n = self.byte()? as usize;
            if n == 0 {
                return Ok(());
            }
            self.bytes(n)?;
        }
    }
}

/// Decode a GIF and composite every frame (disposal 1 keep, 2 restore
/// to background index, 3 restore to previous canvas; 0 treated as 1).
/// Transparency from the GCE is honoured.
pub fn decode(data: &[u8]) -> Result<Decoded, GifError> {
    let mut cur = Cursor { data, pos: 0 };
    let magic = cur.bytes(6)?;
    if magic != b"GIF89a" && magic != b"GIF87a" {
        return Err(GifError::BadMagic);
    }
    let width = cur.u16le()?;
    let height = cur.u16le()?;
    let packed = cur.byte()?;
    let bg_index = cur.byte()?;
    cur.byte()?; // aspect ratio
    if packed & 0x80 != 0 {
        let gct_entries = 1usize << ((packed & 0x07) + 1);
        cur.bytes(gct_entries * 3)?;
    }

    if width == 0 || height == 0 {
        return Err(GifError::BadDimensions {
            w: width,
            h: height,
        });
    }
    let canvas_pixels = width
        .checked_mul(height)
        .filter(|&n| n <= MAX_PIXELS)
        .ok_or(GifError::TooLarge("canvas pixels"))?;
    let mut canvas = vec![bg_index; canvas_pixels];
    let mut retained_bytes = 0usize;
    let mut frames = Vec::new();
    let (mut delay_cs, mut disposal, mut transparent) = (0u16, 0u8, None::<u8>);

    loop {
        match cur.byte()? {
            0x3b => break, // trailer
            0x21 => {
                // Extension: label byte, then label-specific payload.
                match cur.byte()? {
                    0xf9 => {
                        // Graphic Control Extension (fixed 4-byte block).
                        let n = cur.byte()? as usize;
                        let block = cur.bytes(n)?;
                        if n >= 4 {
                            disposal = (block[0] >> 2) & 0x07;
                            delay_cs = u16::from_le_bytes([block[1], block[2]]);
                            transparent = if block[0] & 0x01 != 0 {
                                Some(block[3])
                            } else {
                                None
                            };
                        }
                        cur.byte()?; // block terminator
                    }
                    0xff => {
                        // Application extension: 11-byte id + sub-blocks.
                        let n = cur.byte()? as usize;
                        cur.bytes(n)?;
                        cur.skip_sub_blocks()?;
                    }
                    0x01 => {
                        // Plain text: fixed header block + sub-blocks.
                        let n = cur.byte()? as usize;
                        cur.bytes(n)?;
                        cur.skip_sub_blocks()?;
                    }
                    _ => cur.skip_sub_blocks()?, // comment and anything else
                }
            }
            0x2c => {
                let x = cur.u16le()?;
                let y = cur.u16le()?;
                let w = cur.u16le()?;
                let h = cur.u16le()?;
                let ipacked = cur.byte()?;
                if ipacked & 0x80 != 0 {
                    let lct_entries = 1usize << ((ipacked & 0x07) + 1);
                    cur.bytes(lct_entries * 3)?;
                }
                if w == 0 || h == 0 {
                    return Err(GifError::BadDimensions { w, h });
                }
                let frame_pixels = w
                    .checked_mul(h)
                    .filter(|&n| n <= MAX_PIXELS)
                    .ok_or(GifError::TooLarge("frame pixels"))?;
                if frames.len() >= MAX_FRAMES {
                    return Err(GifError::TooLarge("frame count"));
                }
                retained_bytes = retained_bytes
                    .checked_add(canvas_pixels)
                    .filter(|&n| n <= MAX_DECODED_BYTES)
                    .ok_or(GifError::TooLarge("retained canvas bytes"))?;
                let min_code = cur.byte()?;
                let compressed = cur.sub_blocks()?;
                let mut pixels = lzw::decode(&compressed, min_code, frame_pixels)?;
                if ipacked & 0x40 != 0 {
                    pixels = deinterlace(&pixels, w, h);
                }
                let before = canvas.clone();
                for row in 0..h {
                    for col in 0..w {
                        let p = pixels[row * w + col];
                        if Some(p) == transparent {
                            continue;
                        }
                        let (cx, cy) = (x + col, y + row);
                        if cx < width && cy < height {
                            canvas[cy * width + cx] = p;
                        }
                    }
                }
                frames.push(DecodedFrame {
                    rect: Rect { x, y, w, h },
                    delay_cs,
                    disposal,
                    canvas: canvas.clone(),
                });
                // Apply disposal before the next frame.
                match disposal {
                    frame::DISPOSAL_BACKGROUND => {
                        for row in 0..h {
                            for col in 0..w {
                                let (cx, cy) = (x + col, y + row);
                                if cx < width && cy < height {
                                    canvas[cy * width + cx] = bg_index;
                                }
                            }
                        }
                    }
                    frame::DISPOSAL_PREVIOUS => canvas = before,
                    _ => {} // 0 unspecified and 1 keep: canvas stands
                }
                delay_cs = 0;
                disposal = 0;
                transparent = None;
            }
            other => return Err(GifError::BadBlock(other)),
        }
    }
    Ok(Decoded {
        width,
        height,
        frames,
    })
}

fn deinterlace(pixels: &[u8], w: usize, h: usize) -> Vec<u8> {
    // GIF interlace pass order: rows 0,8,.. then 4,12,.. 2,6,.. 1,3,..
    let mut out = vec![0u8; w * h];
    let mut src = 0usize;
    for (start, step) in [(0usize, 8usize), (4, 8), (2, 4), (1, 2)] {
        let mut y = start;
        while y < h {
            out[y * w..(y + 1) * w].copy_from_slice(&pixels[src * w..(src + 1) * w]);
            src += 1;
            y += step;
        }
    }
    out
}
