//! Live watch TUI state + frame rendering (pure; IO lives in main).
//!
//! The watch view is the terminal form of the GIF's frame 0: line 1
//! is the triage header (tier word + exact counts + `HHMMZ` stamp),
//! line 2 names the first exception to act on, and the rows below
//! are urgency-sorted with glyph + status word + age + note — color
//! reinforces, never carries, the signal. `j`/`k` focus exceptions
//! (needs/failed/blocked/stale); `J`/`K` step one lane; `t` filters
//! to exceptions only.
//!
//! Safety rules baked into this module:
//! - Every file-derived string is sanitized before it reaches the
//!   terminal: C0/C1 control characters (including ESC and the C1
//!   CSI) become `·`, and bidi/format (Cf) characters are stripped,
//!   so a check-in note can neither inject terminal escape
//!   sequences nor reorder the text around it (Trojan-Source).
//! - Truncation and padding measure terminal cells, not chars:
//!   wide/fullwidth/emoji glyphs count 2, combining marks and
//!   variation selectors count 0.
//! - `a` (ack) and `c` (assign) never execute anything here. They
//!   produce actions; main runs `command.sh` as an argv array (no
//!   shell) only after an explicit confirm (ack) or a typed note +
//!   Enter (assign). Notes are inert data end to end.
//! - Cursor identity is tracked by (agent, lane), so a refresh that
//!   re-sorts the fleet keeps focus on the same lane.

use crate::ingest::{int_field, string_field};
use crate::model::{Fleet, Lane, Status};
use crate::triage::{self, Tier};
use std::path::Path;
use std::time::UNIX_EPOCH;

/// Cheap change detector for the check-ins file: existence, length,
/// and mtime. Polled between key reads; no watcher daemon, no deps.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct FileStamp {
    pub exists: bool,
    pub len: u64,
    pub mtime_secs: i64,
    pub mtime_nanos: u32,
}

pub fn stamp_of(path: &Path) -> FileStamp {
    match std::fs::metadata(path) {
        Ok(md) => {
            let (secs, nanos) = md
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map(|d| (d.as_secs() as i64, d.subsec_nanos()))
                .unwrap_or((0, 0));
            FileStamp {
                exists: true,
                len: md.len(),
                mtime_secs: secs,
                mtime_nanos: nanos,
            }
        }
        Err(_) => FileStamp::default(),
    }
}

/// A pending command for the focused lane, as reported by
/// `command.sh poll` (the command lane stays Python-owned; watch
/// only reads its output and asks it to ack/assign).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PendingCommand {
    pub seq: u64,
    pub kind: String,
    pub from: String,
    pub note: String,
}

/// Parse `command.sh poll` stdout (one JSON row per pending
/// command, seq order). Rows without a positive integer `seq` are
/// ignored — watch never acks a seq it could not read exactly.
pub fn parse_poll(text: &str) -> Vec<PendingCommand> {
    let mut out = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        if let Some(seq) = int_field(line, "seq") {
            if seq > 0 {
                out.push(PendingCommand {
                    seq: seq as u64,
                    kind: string_field(line, "kind").unwrap_or_default(),
                    from: string_field(line, "from").unwrap_or_default(),
                    note: string_field(line, "note").unwrap_or_default(),
                });
            }
        }
    }
    out
}

pub fn poll_args(agent: &str, lane: &str) -> Vec<String> {
    vec![
        "poll".into(),
        "--agent".into(),
        agent.into(),
        "--lane".into(),
        lane.into(),
    ]
}

/// Ack argv. `--from` is the target agent because command.py only
/// lets the target ack; identity is self-asserted (docs/COMMANDS.md
/// spoof warning) — the confirm screen says so before this runs.
pub fn ack_args(pending: &PendingCommand, agent: &str, lane: &str) -> Vec<String> {
    vec![
        "ack".into(),
        "--seq".into(),
        pending.seq.to_string(),
        "--from".into(),
        agent.into(),
        "--lane".into(),
        lane.into(),
        "--note".into(),
        "ack via watch".into(),
    ]
}

pub fn assign_args(from: &str, agent: &str, lane: &str, note: &str, id: &str) -> Vec<String> {
    vec![
        "assign".into(),
        "--from".into(),
        from.into(),
        "--agent".into(),
        agent.into(),
        "--lane".into(),
        lane.into(),
        "--note".into(),
        note.into(),
        "--id".into(),
        id.into(),
    ]
}

/// Idempotency key for a watch assign: `[A-Za-z0-9._-]` per
/// command.py, unique per process/second/counter.
pub fn assign_id(pid: u32, now: i64, counter: u64) -> String {
    format!("watch-{}-{}-{}", pid, now, counter)
}

/// Bidi controls: embedding/override/isolate marks that reorder
/// displayed text (Trojan-Source class).
pub fn is_bidi_control(c: char) -> bool {
    matches!(c as u32,
        0x061c | 0x200e | 0x200f | 0x202a..=0x202e | 0x2066..=0x2069)
}

/// Unicode format characters (general category Cf), by range —
/// zero-dependency, so no category table. Includes the bidi
/// controls above plus zero-width joiner/non-joiner, word joiner,
/// soft hyphen, BOM, and the tag characters. Stripping ZWJ/ZWNJ
/// can split an emoji sequence or a joined script word into its
/// parts; that is the honest price of a display that cannot be
/// reordered or hidden inside.
pub fn is_format_char(c: char) -> bool {
    matches!(c as u32,
        0x00ad | 0x0600..=0x0605 | 0x061c | 0x06dd | 0x070f
        | 0x0890..=0x0891 | 0x08e2 | 0x180e | 0x200b..=0x200f
        | 0x202a..=0x202e | 0x2060..=0x2064 | 0x2066..=0x206f
        | 0xfeff | 0xfff9..=0xfffb | 0x110bd | 0x110cd
        | 0x13430..=0x13438 | 0x1bca0..=0x1bca3 | 0x1d173..=0x1d17a
        | 0xe0001 | 0xe0020..=0xe007f)
}

/// Sanitize file-derived text for the terminal: C0/C1 controls
/// (ESC and the C1 CSI 0x9b included) become a visible `·` — never
/// a silent deletion that could change meaning — and bidi/format
/// (Cf) characters are stripped, since they are invisible by
/// design and exist only to reorder or hide the text around them.
pub fn sanitize(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        let n = c as u32;
        if n < 0x20 || (0x7f..=0x9f).contains(&n) {
            out.push('·');
        } else if !is_format_char(c) {
            out.push(c);
        }
    }
    out
}

/// Terminal cell width of one char (approximate wcwidth, zero
/// dependencies): combining marks / variation selectors 0,
/// East-Asian wide/fullwidth and the emoji planes 2, else 1.
/// Ambiguous-width glyphs count 1 (the common terminal default).
pub fn char_width(c: char) -> usize {
    let n = c as u32;
    if matches!(n,
        // Combining diacriticals and the common combining blocks,
        // Hebrew/Arabic/Devanagari vowel signs, Thai/Lao marks,
        // variation selectors. Conservative: a missed combining
        // mark counts 1 and may wrap early, never overflow.
        0x0300..=0x036f | 0x0483..=0x0489 | 0x0591..=0x05bd | 0x05bf
        | 0x05c1..=0x05c2 | 0x05c4..=0x05c7 | 0x0610..=0x061a
        | 0x064b..=0x065f | 0x0670 | 0x06d6..=0x06dc | 0x06df..=0x06e4
        | 0x06e7..=0x06e8 | 0x06ea..=0x06ed | 0x0711 | 0x0730..=0x074a
        | 0x07a6..=0x07b0 | 0x07eb..=0x07f3 | 0x0816..=0x0819
        | 0x081b..=0x0823 | 0x0825..=0x0827 | 0x0829..=0x082d
        | 0x0859..=0x085b | 0x08d3..=0x0902 | 0x093a | 0x093c
        | 0x0941..=0x0948 | 0x094d | 0x0951..=0x0957 | 0x0962..=0x0963
        | 0x0e31 | 0x0e34..=0x0e3a | 0x0e47..=0x0e4e | 0x0eb1
        | 0x0eb4..=0x0eb9 | 0x0ebb..=0x0ebc | 0x0ec8..=0x0ecd
        | 0x1ab0..=0x1aff | 0x1dc0..=0x1dff | 0x20d0..=0x20ff
        | 0xfe00..=0xfe0f | 0xfe20..=0xfe2f | 0xe0100..=0xe01ef)
    {
        0
    } else if matches!(n,
        0x1100..=0x115f | 0x2329..=0x232a | 0x2e80..=0x303e
        | 0x3041..=0x33ff | 0x3400..=0x4dbf | 0x4e00..=0x9fff
        | 0xa000..=0xa4cf | 0xac00..=0xd7a3 | 0xf900..=0xfaff
        | 0xfe10..=0xfe19 | 0xfe30..=0xfe6f | 0xff00..=0xff60
        | 0xffe0..=0xffe6 | 0x16fe0..=0x16fe4 | 0x17000..=0x187f7
        | 0x18800..=0x18cd5 | 0x1b000..=0x1b152 | 0x1b164..=0x1b167
        | 0x1b170..=0x1b2fb | 0x1f004 | 0x1f0cf | 0x1f18e
        | 0x1f191..=0x1f19a | 0x1f200..=0x1f320 | 0x1f32d..=0x1f335
        | 0x1f337..=0x1f37c | 0x1f37e..=0x1f393 | 0x1f3a0..=0x1f3ca
        | 0x1f3cf..=0x1f3d3 | 0x1f3e0..=0x1f3f0 | 0x1f3f4
        | 0x1f3f8..=0x1f43e | 0x1f440 | 0x1f442..=0x1f4fc
        | 0x1f4ff..=0x1f53d | 0x1f54b..=0x1f54e | 0x1f550..=0x1f567
        | 0x1f57a | 0x1f595..=0x1f596 | 0x1f5a4 | 0x1f5fb..=0x1f64f
        | 0x1f680..=0x1f6c5 | 0x1f6cc | 0x1f6d0..=0x1f6d2
        | 0x1f6d5..=0x1f6d7 | 0x1f6dc..=0x1f6df | 0x1f6eb..=0x1f6ec
        | 0x1f6f4..=0x1f6fc | 0x1f7e0..=0x1f7eb | 0x1f7f0
        | 0x1f90c..=0x1f93a | 0x1f93c..=0x1f945 | 0x1f947..=0x1f9ff
        | 0x1fa70..=0x1fa74 | 0x1fa78..=0x1fa7c | 0x1fa80..=0x1fa86
        | 0x1fa90..=0x1faac | 0x1fab0..=0x1faba | 0x1fac0..=0x1fac5
        | 0x1fad0..=0x1fad9 | 0x1fae0..=0x1fae7 | 0x1faf0..=0x1faf6
        | 0x20000..=0x2fffd | 0x30000..=0x3fffd)
    {
        2
    } else {
        1
    }
}

/// Display width of a string in terminal cells.
pub fn display_width(s: &str) -> usize {
    s.chars().map(char_width).sum()
}

/// Truncate to `width` terminal cells with a visible ellipsis.
/// A wide glyph that would straddle the boundary is dropped whole
/// (never half a glyph); counts and status words are never
/// truncated because they are short ASCII by construction.
pub fn truncate_cells(s: &str, width: usize) -> String {
    if display_width(s) <= width {
        return s.to_string();
    }
    if width == 0 {
        return String::new();
    }
    let mut out = String::new();
    let mut used = 0usize;
    for c in s.chars() {
        let w = char_width(c);
        if used + w > width - 1 {
            break;
        }
        out.push(c);
        used += w;
    }
    out.push('…');
    out
}

/// Back-compat name; width is terminal cells, not chars.
pub fn truncate_chars(s: &str, width: usize) -> String {
    truncate_cells(s, width)
}

fn pad(s: &str, width: usize) -> String {
    let n = display_width(s);
    if n >= width {
        s.to_string()
    } else {
        format!("{}{}", s, " ".repeat(width - n))
    }
}

/// Human age for rows: `45s`, `2m`, `3h`, `2d`, `FUT` when the
/// stamp is beyond the future clock-skew allowance.
pub fn fmt_age(age_secs: i64) -> String {
    if age_secs < -crate::model::FUTURE_SKEW_SECS {
        return "FUT".to_string();
    }
    let a = age_secs.max(0);
    if a < 60 {
        format!("{}s", a)
    } else if a < 3600 {
        format!("{}m", a / 60)
    } else if a < 86_400 {
        format!("{}h", a / 3600)
    } else {
        format!("{}d", a / 86_400)
    }
}

/// Status word for a row: stale/future/unknown are named, not just
/// colored. `stale` is working-but-silent; `future?` is corrupt data.
pub fn status_word(lane: &Lane, now: i64) -> &'static str {
    if lane.is_future(now) {
        "future?"
    } else if lane.is_stale(now) {
        "stale"
    } else {
        lane.status.as_str()
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Mode {
    Normal,
    /// `a` pressed and poll found pending commands: waiting for
    /// y/Enter to ack the oldest, n/Esc to cancel.
    ConfirmAck {
        agent: String,
        lane: String,
        pending: PendingCommand,
        /// Total pending for this lane (ack consumes the oldest).
        total: usize,
    },
    /// `c` pressed: typing the assign note for the focused lane.
    AssignPrompt {
        agent: String,
        lane: String,
        note: String,
    },
}

/// What main must do after feeding keys. Command actions carry
/// everything needed to exec `command.sh` without a shell.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum WatchAction {
    None,
    Redraw,
    Quit,
    Refresh,
    /// Run `command.sh poll` for this lane, then call
    /// [`WatchState::offer_ack`] with the result.
    AckRequest {
        agent: String,
        lane: String,
    },
    /// Confirmed: run `command.sh ack ...`.
    AckConfirm {
        agent: String,
        lane: String,
        pending: PendingCommand,
    },
    /// Note submitted: run `command.sh assign ...`.
    AssignSubmit {
        agent: String,
        lane: String,
        note: String,
    },
}

#[derive(Clone, Debug)]
pub struct WatchState {
    pub cursor: usize,
    pub triage_only: bool,
    pub expanded: bool,
    pub mode: Mode,
    /// Last action result / error, shown in the footer. Sanitized
    /// at render time like every other string.
    pub status: String,
    pub refreshes: u64,
    scroll: usize,
    focus: Option<(String, String)>,
    pending_bytes: Vec<u8>,
}

impl Default for WatchState {
    fn default() -> Self {
        WatchState {
            cursor: 0,
            triage_only: false,
            expanded: false,
            mode: Mode::Normal,
            status: String::new(),
            refreshes: 0,
            scroll: 0,
            focus: None,
            pending_bytes: Vec::new(),
        }
    }
}

impl WatchState {
    /// Lanes in watch order: urgency-sorted, optionally filtered to
    /// exceptions. Unlike the GIF there is no display cap — the
    /// terminal scrolls, and the header counts stay exact.
    pub fn visible(&self, fleet: &Fleet, now: i64) -> Vec<Lane> {
        triage::sorted_lanes(fleet, now)
            .into_iter()
            .filter(|l| !self.triage_only || triage::is_exception(l, now))
            .cloned()
            .collect()
    }

    pub fn focused<'a>(&self, visible: &'a [Lane]) -> Option<&'a Lane> {
        visible.get(self.cursor)
    }

    /// Re-anchor the cursor after a reload/re-sort: same (agent,
    /// lane) if it is still visible, else clamped into range. On
    /// first sight, focus the first exception (the ACT lane).
    pub fn reanchor(&mut self, visible: &[Lane], now: i64) {
        if visible.is_empty() {
            self.cursor = 0;
            self.focus = None;
            return;
        }
        if let Some((agent, lane)) = &self.focus {
            if let Some(pos) = visible
                .iter()
                .position(|l| &l.agent == agent && &l.lane == lane)
            {
                self.cursor = pos;
                return;
            }
        }
        if self.focus.is_none() {
            self.cursor = visible
                .iter()
                .position(|l| triage::is_exception(l, now))
                .unwrap_or(0);
        } else if self.cursor >= visible.len() {
            self.cursor = visible.len() - 1;
        }
        self.remember_focus(visible);
    }

    fn remember_focus(&mut self, visible: &[Lane]) {
        self.focus = visible
            .get(self.cursor)
            .map(|l| (l.agent.clone(), l.lane.clone()));
    }

    fn move_exception(&mut self, visible: &[Lane], now: i64, dir: i64) -> WatchAction {
        if visible.is_empty() {
            return WatchAction::None;
        }
        let exceptions: Vec<usize> = visible
            .iter()
            .enumerate()
            .filter(|(_, l)| triage::is_exception(l, now))
            .map(|(i, _)| i)
            .collect();
        if exceptions.is_empty() {
            // Nothing to triage: j/k walk the whole list.
            return self.move_lane(visible, dir);
        }
        let next = if dir > 0 {
            exceptions.iter().copied().find(|&i| i > self.cursor)
        } else {
            exceptions.iter().rev().copied().find(|&i| i < self.cursor)
        };
        match next {
            Some(i) => {
                self.cursor = i;
                self.remember_focus(visible);
                WatchAction::Redraw
            }
            None => WatchAction::None, // clamp, never wrap
        }
    }

    fn move_lane(&mut self, visible: &[Lane], dir: i64) -> WatchAction {
        if visible.is_empty() {
            return WatchAction::None;
        }
        let next = (self.cursor as i64 + dir).clamp(0, visible.len() as i64 - 1) as usize;
        if next == self.cursor {
            WatchAction::None
        } else {
            self.cursor = next;
            self.remember_focus(visible);
            WatchAction::Redraw
        }
    }

    /// Poll finished: offer the oldest pending command for confirm
    /// (with the full pending count), or report nothing to ack.
    /// Never acks directly — confirm is a separate keypress.
    pub fn offer_ack(&mut self, agent: &str, lane: &str, pending: Vec<PendingCommand>) {
        let total = pending.len();
        match pending.into_iter().next() {
            Some(first) => {
                self.mode = Mode::ConfirmAck {
                    agent: agent.to_string(),
                    lane: lane.to_string(),
                    pending: first,
                    total,
                };
            }
            None => {
                self.status = format!("no pending commands for {}/{}", agent, lane);
                self.mode = Mode::Normal;
            }
        }
    }

    /// Feed raw stdin bytes; returns actions for main to perform.
    /// Partial escape/UTF-8 sequences are buffered across reads.
    pub fn feed(&mut self, bytes: &[u8], fleet: &Fleet, now: i64) -> Vec<WatchAction> {
        self.pending_bytes.extend_from_slice(bytes);
        let mut actions = Vec::new();
        // Incomplete sequence at the tail: wait for more bytes.
        while let Some((key, used)) = decode_key(&self.pending_bytes) {
            self.pending_bytes.drain(..used);
            let visible = self.visible(fleet, now);
            self.reanchor(&visible, now);
            let action = self.apply(key, &visible, now);
            if action != WatchAction::None {
                actions.push(action);
            }
            if actions.contains(&WatchAction::Quit) {
                break;
            }
        }
        if actions.is_empty() {
            actions.push(WatchAction::None);
        }
        actions
    }

    fn apply(&mut self, key: Key, visible: &[Lane], now: i64) -> WatchAction {
        // Ctrl-C quits from every mode (raw mode has no SIGINT).
        if key == Key::CtrlC {
            return WatchAction::Quit;
        }
        match &mut self.mode {
            Mode::ConfirmAck {
                agent,
                lane,
                pending,
                ..
            } => match key {
                Key::Char('y') | Key::Char('Y') | Key::Enter => {
                    let action = WatchAction::AckConfirm {
                        agent: agent.clone(),
                        lane: lane.clone(),
                        pending: pending.clone(),
                    };
                    self.mode = Mode::Normal;
                    action
                }
                Key::Char('n') | Key::Char('N') | Key::Escape | Key::Char('q') => {
                    self.mode = Mode::Normal;
                    self.status = "ack cancelled".to_string();
                    WatchAction::Redraw
                }
                _ => WatchAction::None,
            },
            Mode::AssignPrompt { agent, lane, note } => match key {
                Key::Escape => {
                    self.mode = Mode::Normal;
                    self.status = "assign cancelled".to_string();
                    WatchAction::Redraw
                }
                Key::Backspace => {
                    note.pop();
                    WatchAction::Redraw
                }
                Key::Enter => {
                    let note = note.trim().to_string();
                    if note.is_empty() {
                        self.status = "assign note is empty; type a note or Esc".to_string();
                        return WatchAction::Redraw;
                    }
                    if note.chars().count() > crate::checkin::MAX_NOTE_CHARS {
                        self.status = format!(
                            "assign note too long (>{} chars)",
                            crate::checkin::MAX_NOTE_CHARS
                        );
                        return WatchAction::Redraw;
                    }
                    let action = WatchAction::AssignSubmit {
                        agent: agent.clone(),
                        lane: lane.clone(),
                        note,
                    };
                    self.mode = Mode::Normal;
                    action
                }
                Key::Char(c)
                    if !c.is_control()
                        && !is_format_char(c)
                        && !(0x7f..=0x9f).contains(&(c as u32)) =>
                {
                    note.push(c);
                    WatchAction::Redraw
                }
                _ => WatchAction::None,
            },
            Mode::Normal => match key {
                Key::Char('q') | Key::Char('Q') | Key::CtrlD => WatchAction::Quit,
                Key::Char('j') | Key::Down => self.move_exception(visible, now, 1),
                Key::Char('k') | Key::Up => self.move_exception(visible, now, -1),
                Key::Char('J') => self.move_lane(visible, 1),
                Key::Char('K') => self.move_lane(visible, -1),
                Key::Char('g') => {
                    self.cursor = 0;
                    self.remember_focus(visible);
                    WatchAction::Redraw
                }
                Key::Char('G') => {
                    if !visible.is_empty() {
                        self.cursor = visible.len() - 1;
                        self.remember_focus(visible);
                    }
                    WatchAction::Redraw
                }
                Key::Char('t') => {
                    self.triage_only = !self.triage_only;
                    self.focus = None; // reanchor picks first exception
                    WatchAction::Refresh
                }
                Key::Enter => {
                    self.expanded = !self.expanded;
                    WatchAction::Redraw
                }
                Key::Char('r') => {
                    self.refreshes += 1;
                    WatchAction::Refresh
                }
                Key::Char('a') => match self.focused(visible) {
                    Some(l) => WatchAction::AckRequest {
                        agent: l.agent.clone(),
                        lane: l.lane.clone(),
                    },
                    None => {
                        self.status = "no lane focused to ack".to_string();
                        WatchAction::Redraw
                    }
                },
                Key::Char('c') => match self.focused(visible) {
                    Some(l) => {
                        self.mode = Mode::AssignPrompt {
                            agent: l.agent.clone(),
                            lane: l.lane.clone(),
                            note: String::new(),
                        };
                        WatchAction::Redraw
                    }
                    None => {
                        self.status = "no lane focused to assign".to_string();
                        WatchAction::Redraw
                    }
                },
                _ => WatchAction::None,
            },
        }
    }

    /// Render one frame as terminal lines (no trailing newline).
    /// `width`/`height` are terminal cells; every line is truncated
    /// to width. With `color`, tier/status get ANSI color and the
    /// cursor row is reverse-video — glyph + word always present.
    pub fn render_frame(
        &mut self,
        fleet: &Fleet,
        now: i64,
        width: usize,
        height: usize,
        color: bool,
        path_label: &str,
    ) -> Vec<String> {
        let width = width.max(40);
        let height = height.max(10);
        let visible = self.visible(fleet, now);
        self.reanchor(&visible, now);
        let counts = triage::counts(fleet, now);
        let errors = triage::error_count(fleet, now);
        let tier = triage::tier(fleet, now);
        let tier_word = match tier {
            Tier::Alert => "ALERT",
            Tier::Warn => "WARN",
            Tier::Ok => "OK",
        };
        let exceptions = visible
            .iter()
            .filter(|l| triage::is_exception(l, now))
            .count();
        let mut lines: Vec<String> = Vec::new();

        let header = format!(
            "{} {}  {}  lanes={} exc={}{}  {}",
            tier_word,
            triage::header_label(fleet, now),
            triage::stamp_hhmmz(now),
            fleet.len(),
            exceptions,
            if self.triage_only { " [triage]" } else { "" },
            sanitize(path_label),
        );
        lines.push(colorize(
            &truncate_chars(&header, width),
            tier_color(tier),
            color,
            true,
        ));

        // Line 2: the 3-second answer — first exception, or clear.
        let act = if fleet.is_empty() {
            format!("ACT no lanes — empty or unreadable check-ins (E{})", errors)
        } else if let Some(l) = visible.iter().find(|l| triage::is_exception(l, now)) {
            format!(
                "ACT {}/{} {} {} {}",
                sanitize(&l.agent),
                sanitize(&l.lane),
                status_word(l, now),
                fmt_age(l.age_secs(now)),
                sanitize(&l.note),
            )
        } else if errors > 0 {
            format!("ACT data errors E{} — inspect the check-ins file", errors)
        } else {
            format!(
                "OK no exceptions — W{} D{} (newest {} ago)",
                counts.working,
                counts.done,
                triage::newest_ts(fleet)
                    .map(|t| fmt_age(now - t))
                    .unwrap_or_else(|| "?".to_string()),
            )
        };
        lines.push(truncate_chars(&act, width));
        lines.push(truncate_chars(
            "  ! status       agent/lane                age  note",
            width,
        ));

        // Rows: viewport over the urgency-sorted list.
        let footer_lines = 3usize;
        let row_budget = height.saturating_sub(lines.len() + footer_lines).max(1);
        if self.cursor < self.scroll {
            self.scroll = self.cursor;
        } else if self.cursor >= self.scroll + row_budget {
            self.scroll = self.cursor + 1 - row_budget;
        }
        if visible.is_empty() {
            lines.push(truncate_chars(
                "  (no lanes — waiting for check-ins)",
                width,
            ));
        } else {
            for (i, lane) in visible
                .iter()
                .enumerate()
                .skip(self.scroll)
                .take(row_budget)
            {
                let marker = if i == self.cursor { ">" } else { " " };
                let who = truncate_chars(
                    &format!("{}/{}", sanitize(&lane.agent), sanitize(&lane.lane)),
                    26,
                );
                let row = format!(
                    "{} {} {} {} {:>4}  {}",
                    marker,
                    lane.glyph(now),
                    pad(status_word(lane, now), 12),
                    pad(&who, 26),
                    fmt_age(lane.age_secs(now)),
                    sanitize(&lane.note),
                );
                let row = truncate_chars(&row, width);
                let row = if color && i == self.cursor {
                    format!("\x1b[7m{}\x1b[0m", row)
                } else if color {
                    colorize(&row, status_color(lane, now), true, false)
                } else {
                    row
                };
                lines.push(row);
            }
        }
        let shown_end = (self.scroll + row_budget).min(visible.len());
        lines.push(truncate_chars(
            &format!(
                "showing {}-{} of {}{}",
                if visible.is_empty() {
                    0
                } else {
                    self.scroll + 1
                },
                shown_end,
                visible.len(),
                if self.triage_only {
                    " (exceptions only)"
                } else {
                    ""
                },
            ),
            width,
        ));

        // Footer: mode prompt / confirm / help + status.
        match &self.mode {
            Mode::ConfirmAck {
                agent,
                lane,
                pending,
                total,
            } => {
                lines.push(truncate_chars(
                    &format!(
                        "ack seq {} ({} from {}, {} pending) for {}/{} as {}? note: {}",
                        pending.seq,
                        sanitize(&pending.kind),
                        sanitize(&pending.from),
                        total,
                        sanitize(agent),
                        sanitize(lane),
                        sanitize(agent),
                        sanitize(&pending.note),
                    ),
                    width,
                ));
                lines.push(truncate_chars(
                    "y/Enter ack (identity self-asserted)  n/Esc cancel",
                    width,
                ));
            }
            Mode::AssignPrompt { agent, lane, note } => {
                lines.push(truncate_chars(
                    &format!(
                        "assign {}/{} note> {}▌",
                        sanitize(agent),
                        sanitize(lane),
                        sanitize(note),
                    ),
                    width,
                ));
                lines.push(truncate_chars(
                    "Enter send via command.sh  Esc cancel  (note is inert data)",
                    width,
                ));
            }
            Mode::Normal => {
                if self.expanded {
                    if let Some(l) = self.focused(&visible) {
                        lines.push(truncate_chars(
                            &format!(
                                "{}/{} {} age={} seq={} note: {}",
                                sanitize(&l.agent),
                                sanitize(&l.lane),
                                status_word(l, now),
                                fmt_age(l.age_secs(now)),
                                l.seq,
                                sanitize(&l.note),
                            ),
                            width,
                        ));
                    } else {
                        lines.push(String::new());
                    }
                } else {
                    lines.push(String::new());
                }
                lines.push(truncate_chars(
                    "j/k exceptions  J/K lane  t triage  a ack  c assign  r refresh  q quit",
                    width,
                ));
            }
        }
        lines.push(truncate_chars(&sanitize(&self.status), width));
        lines.truncate(height);
        lines
    }
}

fn tier_color(tier: Tier) -> &'static str {
    match tier {
        Tier::Alert => "31",
        Tier::Warn => "33",
        Tier::Ok => "32",
    }
}

fn status_color(lane: &Lane, now: i64) -> &'static str {
    if lane.is_future(now) || lane.status == Status::Failed || lane.status == Status::Unknown {
        "35"
    } else {
        match lane.status {
            Status::NeedsHuman => "31",
            Status::Blocked => "33",
            Status::Working if lane.is_stale(now) => "33",
            Status::Working => "32",
            Status::Expired => "33",
            Status::Done => "34",
            Status::Failed | Status::Unknown => "35",
        }
    }
}

fn colorize(s: &str, code: &str, color: bool, bold: bool) -> String {
    if !color {
        return s.to_string();
    }
    if bold {
        format!("\x1b[1;{}m{}\x1b[0m", code, s)
    } else {
        format!("\x1b[{}m{}\x1b[0m", code, s)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Key {
    Char(char),
    Enter,
    Escape,
    Backspace,
    Up,
    Down,
    CtrlC,
    CtrlD,
}

/// Decode one key from the front of `bytes`. `None` = incomplete
/// sequence (split escape or UTF-8), wait for more bytes. Invalid
/// bytes decode as a replacement char so input never wedges.
fn decode_key(bytes: &[u8]) -> Option<(Key, usize)> {
    let b = *bytes.first()?;
    match b {
        0x03 => Some((Key::CtrlC, 1)),
        0x04 => Some((Key::CtrlD, 1)),
        b'\r' | b'\n' => Some((Key::Enter, 1)),
        0x7f | 0x08 => Some((Key::Backspace, 1)),
        0x1b => {
            if bytes.len() == 1 {
                // Could be a split arrow sequence or a bare Esc.
                // The read timeout flushes: main feeds a lone Esc
                // through `flush_escape` when a poll tick passes
                // with no following bytes. Here, wait.
                return None;
            }
            if bytes[1] == b'[' {
                if bytes.len() < 3 {
                    return None;
                }
                return Some((
                    match bytes[2] {
                        b'A' => Key::Up,
                        b'B' => Key::Down,
                        _ => Key::Char('\u{fffd}'),
                    },
                    3,
                ));
            }
            Some((Key::Escape, 1))
        }
        _ if b < 0x80 => Some((Key::Char(b as char), 1)),
        _ => {
            // UTF-8 multibyte: wait until the sequence is complete.
            let need = if b >= 0xf0 {
                4
            } else if b >= 0xe0 {
                3
            } else if b >= 0xc0 {
                2
            } else {
                return Some((Key::Char('\u{fffd}'), 1));
            };
            if bytes.len() < need {
                return None;
            }
            match std::str::from_utf8(&bytes[..need]) {
                Ok(s) => Some((Key::Char(s.chars().next().unwrap_or('\u{fffd}')), need)),
                Err(_) => Some((Key::Char('\u{fffd}'), 1)),
            }
        }
    }
}

impl WatchState {
    /// A poll tick passed with only a lone ESC buffered: it was a
    /// bare Escape key, not a split arrow sequence. Flush it.
    pub fn flush_escape(&mut self, fleet: &Fleet, now: i64) -> Vec<WatchAction> {
        if self.pending_bytes == [0x1b] {
            self.pending_bytes.clear();
            let visible = self.visible(fleet, now);
            self.reanchor(&visible, now);
            return vec![self.apply(Key::Escape, &visible, now)];
        }
        Vec::new()
    }
}
