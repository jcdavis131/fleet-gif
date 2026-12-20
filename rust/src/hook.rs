//! Keyboard hook: opt-in, terminal-stdin only.
//!
//! ## What this is
//! When (and only when) the user passes `--keys`, the binary reads key
//! bytes from its own stdin — the terminal it was launched in, while
//! that terminal is focused on this process — and maps them to fleet
//! navigation: `j`/`k` move, `Enter` expands detail, `t` triage-only,
//! `v` cycles view, `p` pauses animation, `r` refreshes, `q` (or Ctrl-C) quits.
//! Arrow keys work as aliases for `j`/`k`. Ctrl-C matters: raw mode
//! disables SIGINT generation, so byte 0x03 must quit in the state
//! machine itself or the user is trapped in the alternate screen.
//!
//! ## What this deliberately is not
//! There is **no global keyboard hook** and there never will be in this
//! crate by default: no `/dev/input` reads, no X11/Wayland key capture,
//! no OS accessibility APIs, no background daemon listening while other
//! apps are focused. A global hook would need unsafe platform FFI
//! (breaking the zero-dependency rule), elevated permissions on most
//! systems, and would observe keystrokes meant for other programs —
//! a keylogger-shaped surface for a status GIF. That trade is declined.
//! If a future host wants global keys, it can feed bytes to
//! [`HookState::apply`] itself; the state machine stays pure and safe.
//!
//! ## Restore guarantee
//! [`TerminalGuard`] restores the terminal (cursor, screen, and the
//! saved `stty` mode) on drop — including panic unwind — and
//! [`HookState::serialize`]/[`HookState::restore`] round-trip the UI
//! state so a session can resume exactly where it left off.

use crate::layout::Mode;
use std::io::Write;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Key {
    Down,       // j
    Up,         // k
    Enter,      // \r or \n
    TriageOnly, // t
    View,       // v
    Pause,      // p
    Refresh,    // r
    Quit,       // q or Ctrl-C (0x03)
    Unknown(u8),
}

impl Key {
    pub fn from_byte(b: u8) -> Key {
        match b {
            b'j' | b'J' => Key::Down,
            b'k' | b'K' => Key::Up,
            b'\r' | b'\n' => Key::Enter,
            b't' | b'T' => Key::TriageOnly,
            b'v' | b'V' => Key::View,
            b'p' | b'P' => Key::Pause,
            b'r' | b'R' => Key::Refresh,
            b'q' | b'Q' | 0x03 => Key::Quit, // q, or Ctrl-C in raw mode
            other => Key::Unknown(other),
        }
    }
}

/// Parse a byte chunk into keys, folding `ESC [ A/B` arrow sequences.
/// A lone trailing `ESC` is ignored (it may be a split sequence; the
/// stdin loop reads byte-wise enough that this is cosmetic).
pub fn parse_keys(bytes: &[u8]) -> Vec<Key> {
    let mut keys = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == 0x1b && i + 2 < bytes.len() && bytes[i + 1] == b'[' {
            match bytes[i + 2] {
                b'A' => keys.push(Key::Up),
                b'B' => keys.push(Key::Down),
                _ => keys.push(Key::Unknown(bytes[i + 2])),
            }
            i += 3;
        } else if bytes[i] == 0x1b {
            i += 1; // stray escape: skip, never quit on it
        } else {
            keys.push(Key::from_byte(bytes[i]));
            i += 1;
        }
    }
    keys
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    None,
    Redraw,
    Refresh,
    Quit,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct HookState {
    pub cursor: usize,
    pub expanded: bool,
    pub triage_only: bool,
    /// `None` = adaptive layout; `Some` = forced by `v`.
    pub view: Option<Mode>,
    pub paused: bool,
    pub refreshes: u64,
    pub quit: bool,
}

impl HookState {
    /// Apply one key against the current visible lane count.
    /// Cursor clamps (never wraps past either end, never panics on 0).
    pub fn apply(&mut self, key: Key, lane_count: usize) -> Action {
        if self.quit {
            return Action::Quit;
        }
        // A restored/stale cursor past the end must not stick: clamp
        // before moving so j/k always operate inside the list.
        self.clamp_cursor(lane_count);
        match key {
            Key::Down => {
                if lane_count > 0 && self.cursor + 1 < lane_count {
                    self.cursor += 1;
                    Action::Redraw
                } else {
                    Action::None
                }
            }
            Key::Up => {
                if self.cursor > 0 {
                    self.cursor -= 1;
                    Action::Redraw
                } else {
                    Action::None
                }
            }
            Key::Enter => {
                self.expanded = !self.expanded;
                Action::Redraw
            }
            Key::TriageOnly => {
                self.triage_only = !self.triage_only;
                self.cursor = 0;
                Action::Redraw
            }
            Key::View => {
                self.view = match self.view {
                    None => Some(Mode::Cards),
                    Some(Mode::Heatmap) => None,
                    Some(m) => Some(m.next()),
                };
                Action::Redraw
            }
            Key::Pause => {
                self.paused = !self.paused;
                Action::Redraw
            }
            Key::Refresh => {
                self.refreshes += 1;
                Action::Refresh
            }
            Key::Quit => {
                self.quit = true;
                Action::Quit
            }
            Key::Unknown(_) => Action::None,
        }
    }

    /// Keep the cursor inside a (possibly shrunk) lane list, e.g. after
    /// a refresh or triage filter change.
    pub fn clamp_cursor(&mut self, lane_count: usize) {
        if lane_count == 0 {
            self.cursor = 0;
        } else if self.cursor >= lane_count {
            self.cursor = lane_count - 1;
        }
    }

    /// Serialize UI state for session restore, e.g.
    /// `v1;cursor=2;expanded=1;triage=0;view=auto;paused=0;refreshes=3;quit=0`.
    pub fn serialize(&self) -> String {
        format!(
            "v1;cursor={};expanded={};triage={};view={};paused={};refreshes={};quit={}",
            self.cursor,
            self.expanded as u8,
            self.triage_only as u8,
            self.view.map(|m| m.name()).unwrap_or("auto"),
            self.paused as u8,
            self.refreshes,
            self.quit as u8,
        )
    }

    /// Restore state produced by [`HookState::serialize`]. Validation
    /// is strict, never a silent half-restore: the version must be
    /// `v1`, every known field must be present exactly once (duplicate
    /// keys are an error, not last-wins), flags must be `0`/`1`,
    /// numbers must be plain bounded decimals, and the view must be a
    /// known mode. Unknown `key=value` pairs are ignored for forward
    /// compatibility, but only when well-formed (`[a-z_]+`, non-empty
    /// value, no duplicates). Use [`HookState::restore_clamped`] (or
    /// [`HookState::clamp_cursor`]) to bound the cursor to the live
    /// lane count — a serialized cursor is never trusted as an index.
    pub fn restore(s: &str) -> Result<HookState, String> {
        /// Serialized numbers past this are corrupt, not a big fleet:
        /// display is capped at 64 cells and refreshes are human-paced.
        const MAX_SERIALIZED: u64 = 1_000_000;
        let mut parts = s.trim().split(';');
        match parts.next() {
            Some("v1") => {}
            other => return Err(format!("hook state: bad version {:?}", other)),
        }
        let mut state = HookState::default();
        let mut seen: Vec<&str> = Vec::new();
        let number = |v: &str| -> Result<u64, String> {
            if v.is_empty() || !v.bytes().all(|b| b.is_ascii_digit()) {
                return Err(format!("hook state: bad number {:?}", v));
            }
            let n: u64 = v
                .parse()
                .map_err(|_| format!("hook state: bad number {:?}", v))?;
            if n > MAX_SERIALIZED {
                return Err(format!("hook state: number too large {:?}", v));
            }
            Ok(n)
        };
        for part in parts {
            if part.is_empty() {
                return Err("hook state: empty field".to_string());
            }
            let (k, v) = part
                .split_once('=')
                .ok_or_else(|| format!("hook state: malformed {:?}", part))?;
            if k.is_empty()
                || !k.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
                || v.is_empty()
                || v.bytes().any(|b| b.is_ascii_whitespace())
            {
                return Err(format!("hook state: malformed {:?}", part));
            }
            if seen.contains(&k) {
                return Err(format!("hook state: duplicate key {:?}", k));
            }
            seen.push(k);
            let flag = |v: &str| match v {
                "0" => Ok(false),
                "1" => Ok(true),
                _ => Err(format!("hook state: bad flag {:?}", v)),
            };
            match k {
                "cursor" => state.cursor = number(v)? as usize,
                "expanded" => state.expanded = flag(v)?,
                "triage" => state.triage_only = flag(v)?,
                "paused" => state.paused = flag(v)?,
                "quit" => state.quit = flag(v)?,
                "refreshes" => state.refreshes = number(v)?,
                "view" => {
                    state.view = match v {
                        "auto" => None,
                        "cards" => Some(Mode::Cards),
                        "flowchart" => Some(Mode::Flowchart),
                        "clustered" => Some(Mode::Clustered),
                        "heatmap" => Some(Mode::Heatmap),
                        _ => return Err(format!("hook state: bad view {:?}", v)),
                    }
                }
                _ => {} // forward compatibility, already validated above
            }
        }
        for required in [
            "cursor",
            "expanded",
            "triage",
            "view",
            "paused",
            "refreshes",
            "quit",
        ] {
            if !seen.contains(&required) {
                return Err(format!("hook state: missing {:?}", required));
            }
        }
        Ok(state)
    }

    /// [`HookState::restore`] plus clamping the cursor into
    /// `lane_count`, so a state saved against a larger fleet can never
    /// index past the current one.
    pub fn restore_clamped(s: &str, lane_count: usize) -> Result<HookState, String> {
        let mut state = Self::restore(s)?;
        state.clamp_cursor(lane_count);
        Ok(state)
    }
}

/// Escape sequences: enter alternate screen + hide cursor, and the
/// exact inverse for restore.
pub const ENTER_SEQ: &[u8] = b"\x1b[?1049h\x1b[?25l";
pub const RESTORE_SEQ: &[u8] = b"\x1b[?25h\x1b[?1049l";

/// RAII terminal guard. On drop (or explicit [`TerminalGuard::restore`])
/// it writes [`RESTORE_SEQ`] and, if a saved `stty` state was given,
/// runs `stty <saved>` to put the tty mode back. Restore is idempotent.
pub struct TerminalGuard<W: Write> {
    writer: W,
    saved_stty: Option<String>,
    restored: bool,
}

impl<W: Write> TerminalGuard<W> {
    pub fn new(mut writer: W, saved_stty: Option<String>) -> std::io::Result<Self> {
        writer.write_all(ENTER_SEQ)?;
        writer.flush()?;
        Ok(TerminalGuard {
            writer,
            saved_stty,
            restored: false,
        })
    }

    pub fn writer(&mut self) -> &mut W {
        &mut self.writer
    }

    pub fn is_restored(&self) -> bool {
        self.restored
    }

    pub fn restore(&mut self) {
        if self.restored {
            return;
        }
        self.restored = true;
        let _ = self.writer.write_all(RESTORE_SEQ);
        let _ = self.writer.flush();
        if let Some(saved) = self.saved_stty.take() {
            restore_stty(&saved);
        }
    }
}

impl<W: Write> Drop for TerminalGuard<W> {
    fn drop(&mut self) {
        self.restore();
    }
}

/// An `stty` command bound to *this process's stdin*.
///
/// This is load-bearing: `Command::output()` defaults stdin to null,
/// so a bare `stty -g` capture fails with "Inappropriate ioctl for
/// device" in a real terminal — raw mode would be entered (the
/// `status()` call inherits stdin) but never saved, and therefore
/// never restored. Every stty invocation inherits stdin explicitly.
fn stty_command() -> std::process::Command {
    let mut cmd = std::process::Command::new("stty");
    cmd.stdin(std::process::Stdio::inherit());
    cmd
}

/// A saved `stty -g` state is colon-separated hex. Anything else is
/// not passed to `stty` as an argument (no option injection via a
/// doctored saved-state string).
fn valid_saved_stty(saved: &str) -> bool {
    !saved.is_empty()
        && saved.len() <= 512
        && saved.bytes().all(|b| b.is_ascii_hexdigit() || b == b':')
        && saved.bytes().next().is_some_and(|b| b.is_ascii_hexdigit())
}

/// Put the controlling terminal into raw/no-echo mode via `stty`,
/// returning the saved state string for [`restore_stty`]. Only call
/// this after the user opted in (`--keys`) and stdin is a terminal.
/// Returns `None` when `stty` is unavailable — keys then arrive
/// line-buffered, which still works (Enter-terminated). If entering
/// raw mode fails part-way, the saved mode is put back before
/// returning `None`, so the terminal is never left half-raw.
pub fn enter_raw_mode() -> Option<String> {
    enter_raw_mode_args(&["raw", "-echo"])
}

/// Raw mode with a read timeout (`VMIN=0`, `VTIME` in deciseconds:
/// `read` returns 0 after that long with no key) so the watch TUI
/// can poll the check-ins file between keys without threads or
/// dependencies. A 0-byte read in this mode means "timeout", not
/// EOF; a closed terminal surfaces as a read error. Ctrl-D arrives
/// as byte 0x04. `deciseconds` is clamped to 1..=50 (100ms..5s).
pub fn enter_raw_mode_polling(deciseconds: u64) -> Option<String> {
    let ds = deciseconds.clamp(1, 50).to_string();
    enter_raw_mode_args(&["raw", "-echo", "min", "0", "time", &ds])
}

fn enter_raw_mode_args(args: &[&str]) -> Option<String> {
    let saved = stty_command()
        .arg("-g")
        .output()
        .ok()
        .filter(|o| o.status.success())?;
    let saved = String::from_utf8(saved.stdout).ok()?.trim().to_string();
    if !valid_saved_stty(&saved) {
        return None;
    }
    let ok = stty_command()
        .args(args)
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if ok {
        Some(saved)
    } else {
        restore_stty(&saved);
        None
    }
}

/// Terminal size `(rows, cols)` via `stty size` on inherited stdin,
/// clamped to a sane TUI range. `None` when unavailable or the tty
/// reports 0 (a fresh PTY) — callers fall back to 80x24.
pub fn terminal_size() -> Option<(usize, usize)> {
    let out = stty_command().arg("size").output().ok()?;
    if !out.status.success() {
        return None;
    }
    let text = String::from_utf8(out.stdout).ok()?;
    let mut parts = text.split_whitespace();
    let rows: usize = parts.next()?.parse().ok()?;
    let cols: usize = parts.next()?.parse().ok()?;
    if rows == 0 || cols == 0 {
        return None;
    }
    Some((rows.clamp(10, 500), cols.clamp(40, 1000)))
}

/// Restore a saved `stty -g` mode on this process's stdin. Returns
/// false (and runs nothing) for a malformed saved string.
pub fn restore_stty(saved: &str) -> bool {
    if !valid_saved_stty(saved) {
        return false;
    }
    stty_command()
        .arg(saved)
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}
