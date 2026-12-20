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
    // Doc-schema aliases (steal): agent_id/role/task/alert/progress/
    // parent_id/updated_at and running/waiting/idle/stale statuses map
    // onto the canonical model. Both spellings at once is ambiguous:
    // malformed, fail-visible, never first/last-wins.
    let aliased = |a: &str, b: &str| -> Option<Option<String>> {
        match (top(&fields, a), top(&fields, b)) {
            (Some(_), Some(_)) => None,
            (Some(Value::Str(s)), None) | (None, Some(Value::Str(s))) => {
                if s.trim().is_empty() {
                    None
                } else {
                    Some(Some(s.clone()))
                }
            }
            (Some(_), None) | (None, Some(_)) => None,
            (None, None) => Some(None),
        }
    };
    let agent = aliased("agent", "agent_id")??;
    let lane = match aliased("lane", "role")? {
        Some(l) => l,
        None if top(&fields, "agent_id").is_some() => "worker".to_string(),
        None => return None,
    };
    let status_raw = req_str("status")?;
    let status = match status_raw.as_str() {
        "running" => "working",
        "waiting" | "idle" | "stale" => "blocked",
        other => other,
    }
    .to_string();
    let opt_str = |key: &str| -> Option<Option<String>> {
        match top(&fields, key) {
            None | Some(Value::Null) => Some(None),
            Some(Value::Str(s)) => Some(Some(s.clone())),
            Some(_) => None,
        }
    };
    let _parent_id = opt_str("parent_id")?;
    let progress = match top(&fields, "progress") {
        None | Some(Value::Null) => None,
        Some(Value::Int(n)) if (0..=100).contains(n) => Some(*n),
        Some(_) => return None,
    };
    let mut note = match (opt_str("note")?, opt_str("task")?, opt_str("alert")?) {
        (Some(n), None, None) => n,
        (None, Some(t), None) => t.chars().take(48).collect(),
        (None, None, Some(a)) => a,
        (None, Some(t), Some(a)) => format!("{}: {}", a, t.chars().take(48).collect::<String>()),
        (None, None, None) => String::new(),
        _ => return None,
    };
    if let Some(p) = progress {
        if !note.is_empty() {
            note.push(' ');
        }
        note.push_str(&format!("{p}%"));
    }
    if top(&fields, "ts").is_some() && top(&fields, "updated_at").is_some() {
        return None;
    }
    let ts = match top(&fields, "ts").or_else(|| top(&fields, "updated_at")) {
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

/// Doc staleness threshold: 15 minutes of silence.
pub const DEFAULT_STALENESS_SECS: i64 = 900;

/// Count working lanes stale at `now` (derived, model rule; status is
/// never rewritten, so a late check-in un-stales naturally).
pub fn apply_staleness(fleet: &Fleet, now: i64) -> usize {
    fleet.lanes.iter().filter(|l| l.is_stale(now)).count()
}

/// Append-only JSONL tailer (doc spec steal): byte offset across
/// polls, partial final line held until its newline lands, truncate/
/// rotation resets to 0. Bounded: at most 16 MiB consumed per poll,
/// malformed complete lines counted, never fatal.
pub struct JsonlTailer {
    pub path: std::path::PathBuf,
    pub offset: u64,
    #[cfg(unix)]
    identity: Option<(u64, u64)>,
}

#[derive(Debug, Default, PartialEq, Eq)]
pub struct TailPoll {
    pub lanes: Vec<Lane>,
    pub errors: usize,
}

impl JsonlTailer {
    pub fn new(path: std::path::PathBuf) -> Self {
        Self {
            path,
            offset: 0,
            #[cfg(unix)]
            identity: None,
        }
    }
    pub fn poll_new_records(&mut self) -> std::io::Result<TailPoll> {
        use std::io::{Read, Seek, SeekFrom};
        let meta = match std::fs::metadata(&self.path) {
            Ok(m) => m,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(TailPoll::default()),
            Err(e) => return Err(e),
        };
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            let id = (meta.dev(), meta.ino());
            if self.identity.is_some_and(|old| old != id) {
                self.offset = 0;
            }
            self.identity = Some(id);
        }
        if meta.len() < self.offset {
            self.offset = 0;
        }
        let want = (meta.len() - self.offset).min(16 * 1024 * 1024);
        if want == 0 {
            return Ok(TailPoll::default());
        }
        let mut f = std::fs::File::open(&self.path)?;
        f.seek(SeekFrom::Start(self.offset))?;
        let mut raw = vec![0u8; want as usize];
        f.read_exact(&mut raw)?;
        let valid = match raw.iter().rposition(|&b| b == b'\n') {
            Some(i) => i + 1,
            None => return Ok(TailPoll::default()), // partial write: wait
        };
        let text = String::from_utf8_lossy(&raw[..valid]);
        let mut out = TailPoll::default();
        for (i, line) in text.lines().enumerate() {
            let line = line.trim();
            if line.is_empty() {
                continue;
            }
            match parse_line(line, i as u64) {
                Some(l) => out.lanes.push(l),
                None => out.errors += 1,
            }
        }
        self.offset += valid as u64;
        Ok(out)
    }
}

/// Zero-dependency Xorshift64 (doc synthetic generator steal).
pub struct Xorshift64 {
    state: u64,
}
impl Xorshift64 {
    pub fn new(seed: u64) -> Self {
        Self {
            state: if seed == 0 { 0xDEAD_BEEF } else { seed },
        }
    }
    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.state;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.state = x;
        x
    }
    pub fn range(&mut self, min: u64, max: u64) -> u64 {
        min + self.next_u64() % (max - min + 1)
    }
}

/// Synthetic fleet in the doc schema (labelled synthetic; tests/demo
/// only, never dressed as real). Every 5th agent is 20m silent.
pub fn generate_synthetic_fleet_jsonl(count: usize, now: u64) -> String {
    let mut rng = Xorshift64::new(42);
    let roles = ["scout", "builder", "reviewer", "conductor"];
    let statuses = ["running", "running", "waiting", "idle", "done", "blocked"];
    let mut out = String::new();
    for i in 1..=count {
        let updated = if i % 5 == 0 {
            now.saturating_sub(1200)
        } else {
            now.saturating_sub(rng.range(10, 300))
        };
        let parent = if i > 1 && rng.range(0, 2) == 1 {
            format!(
                ", \"parent_id\": \"agent-{:02}\"",
                rng.range(1, (i - 1) as u64)
            )
        } else {
            String::new()
        };
        out.push_str(&format!(
            "{{\"agent_id\": \"agent-{i:02}\", \"role\": \"{}\", \"status\": \"{}\", \"progress\": {}, \"updated_at\": {updated}{parent}}}\n",
            roles[rng.range(0, 3) as usize],
            statuses[rng.range(0, 5) as usize],
            rng.range(0, 100),
        ));
    }
    out
}
