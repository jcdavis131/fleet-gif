//! GIF LZW codec (variable code size, deferred clear at 4096 entries).
//!
//! Encoder and decoder are independent implementations of the GIF89a
//! spec so the roundtrip acceptance test actually proves something, and
//! the decoder is additionally exercised against `assets/demo.gif`,
//! which this crate did not produce.

/// Minimum code size for our 16-color palette.
pub const MIN_CODE_SIZE: u8 = 4;
const MAX_CODE: u16 = 4096;
/// Largest image (pixels) the decoder will allocate for. A GIF header
/// can claim 65535x65535 (~4.3 Gpx); trusting it would allocate
/// gigabytes from a 13-byte file. 16 Mpx is far above any fleet canvas.
pub const MAX_PIXELS: usize = 16 * 1024 * 1024;

struct BitWriter {
    bytes: Vec<u8>,
    acc: u32,
    nbits: u32,
}

impl BitWriter {
    fn new() -> Self {
        BitWriter {
            bytes: Vec::new(),
            acc: 0,
            nbits: 0,
        }
    }
    fn write(&mut self, code: u16, size: u32) {
        self.acc |= (code as u32) << self.nbits;
        self.nbits += size;
        while self.nbits >= 8 {
            self.bytes.push((self.acc & 0xff) as u8);
            self.acc >>= 8;
            self.nbits -= 8;
        }
    }
    fn finish(mut self) -> Vec<u8> {
        if self.nbits > 0 {
            self.bytes.push((self.acc & 0xff) as u8);
        }
        self.bytes
    }
}

/// Compress palette indices (each < 2^min_code_size) into a raw LZW
/// stream (no sub-block chunking; see [`super::frame`]).
pub fn encode(pixels: &[u8], min_code_size: u8) -> Vec<u8> {
    assert!(
        (2..=8).contains(&min_code_size),
        "GIF minimum code size must be 2..=8, got {}",
        min_code_size
    );
    assert!(
        pixels
            .iter()
            .all(|&px| (px as u16) < (1u16 << min_code_size)),
        "pixel index out of range for minimum code size {}",
        min_code_size
    );
    let min = min_code_size as u32;
    let clear: u16 = 1 << min;
    let eoi: u16 = clear + 1;
    let mut w = BitWriter::new();
    // Stack-allocated open-addressing dictionary (doc spec steal):
    // composite key (prefix<<8)|byte, no heap, no HashMap hashing cost.
    // 8192 slots > 4096 max codes, load factor stays under 1/2.
    const HASH_SIZE: usize = 8192;
    let mut keys = [-1i32; HASH_SIZE];
    let mut vals = [0u16; HASH_SIZE];
    let mut next: u16 = eoi + 1;
    let mut size: u32 = min + 1;
    w.write(clear, size);
    if pixels.is_empty() {
        w.write(eoi, size);
        return w.finish();
    }
    let mut prefix: u16 = pixels[0] as u16;
    for &k in &pixels[1..] {
        let key = ((prefix as i32) << 8) | k as i32;
        let mut slot = ((key as usize) ^ ((key as usize) >> 5)) & (HASH_SIZE - 1);
        while keys[slot] != -1 && keys[slot] != key {
            slot = (slot + 1) & (HASH_SIZE - 1);
        }
        if keys[slot] == key {
            prefix = vals[slot];
        } else {
            w.write(prefix, size);
            if next < MAX_CODE {
                keys[slot] = key;
                vals[slot] = next;
                next += 1;
                // The decoder lags the encoder by one dictionary entry,
                // so the code size grows one entry early.
                if next - 1 == (1u16 << size) && size < 12 {
                    size += 1;
                }
            } else {
                w.write(clear, size);
                keys = [-1i32; HASH_SIZE];
                next = eoi + 1;
                size = min + 1;
            }
            prefix = k as u16;
        }
    }
    w.write(prefix, size);
    w.write(eoi, size);
    w.finish()
}

struct BitReader<'a> {
    bytes: &'a [u8],
    pos: usize, // bit position
}

impl<'a> BitReader<'a> {
    fn read(&mut self, size: u32) -> Option<u16> {
        let mut code: u32 = 0;
        for i in 0..size {
            let byte = *self.bytes.get(self.pos / 8)?;
            let bit = (byte >> (self.pos % 8)) & 1;
            code |= (bit as u32) << i;
            self.pos += 1;
        }
        Some(code as u16)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LzwError {
    /// Minimum code size outside the GIF range 2..=8. Rejected before
    /// any shift/allocation: 255 would overflow `1 << min`, and even
    /// 16 would build a 65536-entry table from one header byte.
    BadMinCodeSize(u8),
    /// Claimed pixel count exceeds the decoder allocation cap.
    TooLarge { expected: usize, max: usize },
    /// Code referenced a dictionary entry that does not exist yet.
    BadCode(u16),
    /// Stream ended before `expected` pixels were produced.
    Truncated { got: usize, expected: usize },
}

impl std::fmt::Display for LzwError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LzwError::BadMinCodeSize(m) => {
                write!(f, "lzw: bad minimum code size {} (must be 2..=8)", m)
            }
            LzwError::TooLarge { expected, max } => {
                write!(f, "lzw: image too large ({} pixels, cap {})", expected, max)
            }
            LzwError::BadCode(c) => write!(f, "lzw: bad code {}", c),
            LzwError::Truncated { got, expected } => {
                write!(f, "lzw: truncated stream ({} of {} pixels)", got, expected)
            }
        }
    }
}
impl std::error::Error for LzwError {}

/// Decompress a raw LZW stream, producing exactly `expected` indices
/// (extra output past `expected` is an error-free stop, matching how
/// GIF decoders treat a full image rectangle).
pub fn decode(data: &[u8], min_code_size: u8, expected: usize) -> Result<Vec<u8>, LzwError> {
    if !(2..=8).contains(&min_code_size) {
        return Err(LzwError::BadMinCodeSize(min_code_size));
    }
    if expected > MAX_PIXELS {
        return Err(LzwError::TooLarge {
            expected,
            max: MAX_PIXELS,
        });
    }
    let min = min_code_size as u32;
    let clear: u16 = 1 << min;
    let eoi: u16 = clear + 1;
    let fresh_table = |clear: u16| -> Vec<Vec<u8>> {
        let mut t: Vec<Vec<u8>> = (0..clear).map(|i| vec![i as u8]).collect();
        t.push(Vec::new()); // clear code slot
        t.push(Vec::new()); // eoi slot
        t
    };
    let mut table = fresh_table(clear);
    let mut size: u32 = min + 1;
    let mut reader = BitReader {
        bytes: data,
        pos: 0,
    };
    // Bounded by the MAX_PIXELS check above: no header-driven alloc bomb.
    let mut out: Vec<u8> = Vec::with_capacity(expected);
    let mut prev: Option<Vec<u8>> = None;

    while out.len() < expected {
        let code = match reader.read(size) {
            Some(c) => c,
            None => {
                return Err(LzwError::Truncated {
                    got: out.len(),
                    expected,
                });
            }
        };
        if code == clear {
            table = fresh_table(clear);
            size = min + 1;
            prev = None;
            continue;
        }
        if code == eoi {
            break;
        }
        let entry: Vec<u8> = match &prev {
            None => {
                // First code after a clear must be a literal.
                if (code as usize) >= table.len() || table[code as usize].is_empty() {
                    return Err(LzwError::BadCode(code));
                }
                table[code as usize].clone()
            }
            Some(p) => {
                let entry = if (code as usize) < table.len() && !table[code as usize].is_empty() {
                    table[code as usize].clone()
                } else if code as usize == table.len() {
                    // KwKwK: code not yet in table = prev + first(prev).
                    let mut e = p.clone();
                    e.push(p[0]);
                    e
                } else {
                    return Err(LzwError::BadCode(code));
                };
                if table.len() < MAX_CODE as usize {
                    let mut added = p.clone();
                    added.push(entry[0]);
                    table.push(added);
                    // Mirror of the encoder's early size bump: grow when
                    // the next entry to be added no longer fits.
                    if table.len() == (1usize << size) && size < 12 {
                        size += 1;
                    }
                }
                entry
            }
        };
        out.extend_from_slice(&entry);
        prev = Some(entry);
    }
    if out.len() < expected {
        return Err(LzwError::Truncated {
            got: out.len(),
            expected,
        });
    }
    out.truncate(expected);
    Ok(out)
}
