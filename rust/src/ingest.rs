//! JSONL ingest: append-only check-ins are the single source of truth.
//!
//! One JSON object per line: `{"agent","lane","status","note","ts"}`.
//! Latest line per (agent, lane) wins — by `ts`, then by line order, so
//! correcting a mistake means appending, never editing history.
//! Malformed lines are counted (`Fleet::ingest_errors`, header `En`),
//! never silently swallowed and never fatal to the whole render.
//!
//! Parsing is a strict, hand-rolled JSON object parser (zero
//! dependencies), *not* substring field extraction. That distinction is
//! the security/fail-visible contract:
//!
//! - Only top-level keys count. A nested object
//!   (`{"meta":{"agent":"evil"},...}`) or a string that merely contains
//!   `"agent":"evil"` (e.g. inside `note`) cannot spoof a field.
//! - Keys are compared after JSON unescaping, so `"ag\u0065nt"` *is*
//!   `agent` — and a second spelling of the same key is a duplicate.
//! - Duplicate keys (at any object depth), trailing garbage, invalid
//!   escapes, lone surrogates, and unescaped control characters are
//!   malformed lines: counted as ingest errors, never first/last-wins.
//! - `agent`/`lane`/`status` are required non-empty strings; `note`,
//!   when present, must be a string; unknown fields may hold any valid
//!   JSON value (e.g. checkin.sh's `"spooled":true`) but are validated.
//! - `ts` is required and must be a plain JSON integer in
//!   `1..=MAX_TS` (epoch seconds). Missing, quoted, fractional,
//!   exponent, boolean/null/object, zero/negative, and overflowing
//!   values are malformed — never defaulted to 0 or "now". A `ts` in
//!   the future (beyond clock-skew allowance) is syntactically valid
//!   but fails visible at triage time (see `model::Lane::is_future`).
//! - An empty document (no check-in lines at all) is one ingest error,
//!   so an empty fleet renders red with `E1`, never green "all clear".
//! - `seq`, when present, must be a plain integer in `0..=2^53-1`
//!   (exact in every consumer, incl. JS; same cap as command.py).
//!   Latest-wins is grid-parity: when either row for a lane carries
//!   `seq > 0`, the higher seq wins and an equal-seq replay keeps the
//!   first row; legacy rows (no seq) fall back to `ts`, then line
//!   order. A quoted/fractional/negative/oversized seq is malformed,
//!   never coerced to 0 (the grid coerces; this core fails visible).

use crate::model::{Fleet, Lane, Status};
use std::collections::HashMap;

/// Largest accepted `ts`: 2100-01-01T00:00:00Z. Anything past this is a
/// corrupt clock or a unit error (milliseconds/microseconds), not a
/// check-in, and must not pin a lane "fresh" for centuries.
pub const MAX_TS: i64 = 4_102_444_800;

/// Per-line byte cap. Check-in notes are short labels; a longer line is
/// corrupt or hostile and is counted, not allocated into the fleet.
pub const MAX_LINE_BYTES: usize = 64 * 1024;

/// Largest accepted `seq`: 2^53-1, exact in JS consumers too.
pub const MAX_SEQ: i64 = (1 << 53) - 1;

/// Maximum JSON nesting depth for unknown-field values.
const MAX_DEPTH: usize = 32;

#[derive(Clone, Debug, PartialEq)]
enum Value {
    Str(String),
    /// Plain JSON integer token that fits in i64.
    Int(i64),
    /// Any other valid JSON number (fraction/exponent/overflow).
    Number,
    Bool,
    Null,
    Object(Vec<(String, Value)>),
    Array(Vec<Value>),
}

struct Parser<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl<'a> Parser<'a> {
    fn new(s: &'a str) -> Self {
        Parser {
            bytes: s.as_bytes(),
            pos: 0,
        }
    }

    fn ws(&mut self) {
        while matches!(self.bytes.get(self.pos), Some(b' ' | b'\t' | b'\r' | b'\n')) {
            self.pos += 1;
        }
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.pos).copied()
    }

    fn expect(&mut self, b: u8) -> Option<()> {
        self.ws();
        if self.peek() == Some(b) {
            self.pos += 1;
            Some(())
        } else {
            None
        }
    }

    fn literal(&mut self, word: &str) -> Option<()> {
        if self.bytes[self.pos..].starts_with(word.as_bytes()) {
            self.pos += word.len();
            Some(())
        } else {
            None
        }
    }

    fn hex4(&mut self) -> Option<u32> {
        let s = self.bytes.get(self.pos..self.pos + 4)?;
        let s = std::str::from_utf8(s).ok()?;
        if !s.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        self.pos += 4;
        u32::from_str_radix(s, 16).ok()
    }

    /// Parse a JSON string starting at the opening quote. Strict:
    /// only the JSON escapes, `\uXXXX` with proper surrogate pairing,
    /// no unescaped control characters.
    fn string(&mut self) -> Option<String> {
        if self.peek() != Some(b'"') {
            return None;
        }
        self.pos += 1;
        let mut out = String::new();
        loop {
            let b = self.peek()?;
            match b {
                b'"' => {
                    self.pos += 1;
                    return Some(out);
                }
                b'\\' => {
                    self.pos += 1;
                    let esc = self.peek()?;
                    self.pos += 1;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{0008}'),
                        b'f' => out.push('\u{000c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let cp = self.hex4()?;
                            if (0xd800..0xdc00).contains(&cp) {
                                // High surrogate must pair with \uDC00..\uDFFF.
                                if self.peek() != Some(b'\\') {
                                    return None;
                                }
                                self.pos += 1;
                                if self.peek() != Some(b'u') {
                                    return None;
                                }
                                self.pos += 1;
                                let low = self.hex4()?;
                                if !(0xdc00..0xe000).contains(&low) {
                                    return None;
                                }
                                let cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
                                out.push(char::from_u32(cp)?);
                            } else if (0xdc00..0xe000).contains(&cp) {
                                return None; // lone low surrogate
                            } else {
                                out.push(char::from_u32(cp)?);
                            }
                        }
                        _ => return None, // invalid escape, never literalised
                    }
                }
                0x00..=0x1f => return None, // unescaped control character
                _ => {
                    // Copy one whole UTF-8 scalar (input is &str, so the
                    // bytes are already valid UTF-8).
                    let rest = std::str::from_utf8(&self.bytes[self.pos..]).ok()?;
                    let c = rest.chars().next()?;
                    out.push(c);
                    self.pos += c.len_utf8();
                }
            }
        }
    }

    /// Parse a JSON number per grammar. Plain integers that fit in i64
    /// become `Value::Int`; fractions/exponents/overflows are valid
    /// JSON but `Value::Number` (rejected where an integer is required).
    fn number(&mut self) -> Option<Value> {
        let start = self.pos;
        if self.peek() == Some(b'-') {
            self.pos += 1;
        }
        match self.peek()? {
            b'0' => self.pos += 1,
            b'1'..=b'9' => {
                while matches!(self.peek(), Some(b'0'..=b'9')) {
                    self.pos += 1;
                }
            }
            _ => return None,
        }
        let mut plain_int = true;
        if self.peek() == Some(b'.') {
            plain_int = false;
            self.pos += 1;
            if !matches!(self.peek(), Some(b'0'..=b'9')) {
                return None;
            }
            while matches!(self.peek(), Some(b'0'..=b'9')) {
                self.pos += 1;
            }
        }
        if matches!(self.peek(), Some(b'e' | b'E')) {
            plain_int = false;
            self.pos += 1;
            if matches!(self.peek(), Some(b'+' | b'-')) {
                self.pos += 1;
            }
            if !matches!(self.peek(), Some(b'0'..=b'9')) {
                return None;
            }
            while matches!(self.peek(), Some(b'0'..=b'9')) {
                self.pos += 1;
            }
        }
        if plain_int {
            let tok = std::str::from_utf8(&self.bytes[start..self.pos]).ok()?;
            if let Ok(n) = tok.parse::<i64>() {
                return Some(Value::Int(n));
            }
        }
        Some(Value::Number)
    }

    fn value(&mut self, depth: usize) -> Option<Value> {
        if depth > MAX_DEPTH {
            return None;
        }
        self.ws();
        match self.peek()? {
            b'"' => self.string().map(Value::Str),
            b'{' => self.object(depth).map(Value::Object),
            b'[' => {
                self.pos += 1;
                let mut items = Vec::new();
                if self.expect(b']').is_some() {
                    return Some(Value::Array(items));
                }
                loop {
                    items.push(self.value(depth + 1)?);
                    if self.expect(b',').is_some() {
                        continue;
                    }
                    self.expect(b']')?;
                    return Some(Value::Array(items));
                }
            }
            b't' => self.literal("true").map(|_| Value::Bool),
            b'f' => self.literal("false").map(|_| Value::Bool),
            b'n' => self.literal("null").map(|_| Value::Null),
            b'-' | b'0'..=b'9' => self.number(),
            _ => None,
        }
    }

    /// Parse a JSON object. Duplicate keys — compared after unescaping —
    /// are malformed at every depth, never first- or last-wins.
    fn object(&mut self, depth: usize) -> Option<Vec<(String, Value)>> {
        self.expect(b'{')?;
        let mut fields: Vec<(String, Value)> = Vec::new();
        if self.expect(b'}').is_some() {
            return Some(fields);
        }
        loop {
            self.ws();
            let key = self.string()?;
            if fields.iter().any(|(k, _)| *k == key) {
                return None; // duplicate key
            }
            self.expect(b':')?;
            let val = self.value(depth + 1)?;
            fields.push((key, val));
            if self.expect(b',').is_some() {
                continue;
            }
            self.expect(b'}')?;
            return Some(fields);
        }
    }
}

/// Parse one line as exactly one JSON object, nothing before or after.
fn parse_object(line: &str) -> Option<Vec<(String, Value)>> {
    if line.len() > MAX_LINE_BYTES {
        return None;
    }
    let mut p = Parser::new(line);
    let fields = p.object(0)?;
    p.ws();
    if p.pos != p.bytes.len() {
        return None; // trailing garbage
    }
    Some(fields)
}

fn top<'a>(fields: &'a [(String, Value)], key: &str) -> Option<&'a Value> {
    fields.iter().find(|(k, _)| k == key).map(|(_, v)| v)
}

/// Extract a top-level string field from one JSON object line.
/// Nested objects and string contents cannot spoof the field, and a
/// duplicate or malformed line yields `None`.
pub fn string_field(line: &str, key: &str) -> Option<String> {
    match top(&parse_object(line)?, key) {
        Some(Value::Str(s)) => Some(s.clone()),
        _ => None,
    }
}

/// Extract a top-level integer field. Only a plain JSON integer counts:
/// a quoted number, fraction, or exponent is `None`, never coerced.
pub fn int_field(line: &str, key: &str) -> Option<i64> {
    match top(&parse_object(line)?, key) {
        Some(Value::Int(n)) => Some(*n),
        _ => None,
    }
}

/// Parse one check-in line. `agent`, `lane`, `status` are required
/// non-empty strings, `ts` is a required integer in `1..=MAX_TS`,
/// `note` defaults empty but must be a string when present, `seq`
/// when present must be a plain integer in `0..=MAX_SEQ`. Anything
/// else is a malformed line (`None`, counted by [`parse_jsonl`]).
/// `ord` is the caller's line number (legacy tiebreak).
pub fn parse_line(line: &str, ord: u64) -> Option<Lane> {
    let fields = parse_object(line)?;
    let req_str = |key: &str| match top(&fields, key) {
        Some(Value::Str(s)) if !s.trim().is_empty() => Some(s.clone()),
        _ => None,
    };
    let agent = req_str("agent")?;
    let lane = req_str("lane")?;
    let status = req_str("status")?;
    let note = match top(&fields, "note") {
        None => String::new(),
        Some(Value::Str(s)) => s.clone(),
        Some(_) => return None,
    };
    let ts = match top(&fields, "ts") {
        Some(Value::Int(n)) if (1..=MAX_TS).contains(n) => *n,
        _ => return None,
    };
    let seq = match top(&fields, "seq") {
        None => 0,
        Some(Value::Int(n)) if (0..=MAX_SEQ).contains(n) => *n as u64,
        Some(_) => return None,
    };
    Some(Lane {
        agent,
        lane,
        status: Status::parse(&status),
        note,
        ts,
        seq,
        ord,
    })
}

/// Parse a whole JSONL document into the current fleet. Blank lines are
/// ignored, but a document with no check-in lines at all counts as one
/// ingest error: emptiness is a red `E1`, never a green all-clear.
pub fn parse_jsonl(text: &str) -> Fleet {
    let mut latest: HashMap<(String, String), Lane> = HashMap::new();
    let mut errors = 0usize;
    let mut saw_line = false;
    for (i, line) in text.lines().enumerate() {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        saw_line = true;
        match parse_line(line, i as u64) {
            Some(lane) => {
                let key = (lane.agent.clone(), lane.lane.clone());
                // Latest wins, grid parity: seq is authority when
                // either row carries one (higher seq wins; an
                // equal-seq replay keeps the first row, so history
                // cannot be rewritten by re-appending a seq). Legacy
                // rows: newer ts, or same ts later line.
                let replace = match latest.get(&key) {
                    None => true,
                    Some(old) if lane.seq > 0 || old.seq > 0 => lane.seq > old.seq,
                    Some(old) => (lane.ts, lane.ord) > (old.ts, old.ord),
                };
                if replace {
                    latest.insert(key, lane);
                }
            }
            None => errors += 1,
        }
    }
    if !saw_line {
        errors += 1;
    }
    let mut lanes: Vec<Lane> = latest.into_values().collect();
    // Deterministic base order; triage re-sorts for display.
    lanes.sort_by(|a, b| a.agent.cmp(&b.agent).then_with(|| a.lane.cmp(&b.lane)));
    Fleet {
        lanes,
        ingest_errors: errors,
    }
}
