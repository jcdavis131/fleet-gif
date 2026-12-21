//! Check-in append: the write side of the default path.
//!
//! Parity target is `checkin.sh`: validate agent/lane/status/note,
//! append one JSONL row with a monotonic `seq` under the same
//! `.fleet-gif.lock` flock, fsync, drain any spooled rows first, and
//! never drop a row silently — when the lock is unavailable the row
//! spools to `checkins.spool.jsonl` (exit 3 at the CLI) and the next
//! successful check-in drains it in spool order.
//!
//! Locking without dependencies: `std::fs::File::try_lock`
//! (stable since Rust 1.89) on the same lock file `checkin.sh`
//! flocks. On Unix std locking is `flock(2)`, so Rust and shell
//! writers still exclude each other; on Windows it is
//! `LockFileEx`, so a native Windows check-in appends (and drains
//! the spool) instead of spooling for want of a `flock` program.
//! No re-exec, no shell: a note is inert data however shell-like
//! it looks.
//!
//! Honest gaps vs `checkin.sh`: no `--micro` decode, no `MICRO=1` /
//! `ARCH=1` modes, and the render that follows is a full render
//! (frame 0 always current) rather than a micro-append.
//!
//! Render freshness (K2): the append releases the flock before the
//! render, so an unlocked render could rename a stale GIF over a
//! newer one a concurrent check-in just wrote — burying its
//! `needs_human`. [`render_fresh`] therefore renders unlocked,
//! then re-checks the input under the lock and renames only if
//! the input is byte-identical to the snapshot rendered; on a
//! change it reloads and re-renders, with a final render-under-
//! lock fallback so it cannot livelock under a burst.

use crate::ingest::{int_field, parse_jsonl, parse_line, MAX_SEQ};
use crate::model::{Fleet, Status};
use crate::renderer::{render_gif, RenderOpts};
use std::io::Write;
use std::path::{Path, PathBuf};

/// Field limits, mirroring checkin.sh (agent/lane <= 64, note <= 1024).
pub const MAX_NAME_CHARS: usize = 64;
pub const MAX_NOTE_CHARS: usize = 1024;

/// Validate an agent/lane name. Stricter than checkin.sh's charset
/// check (which admits `-a`, `a//b`, `a.`): same rule as command.py
/// names — start alphanumeric, `[A-Za-z0-9._/-]`, no `..`, no `//`,
/// no trailing `/` or `.`. A name the command lane would reject
/// must not enter the fleet through check-in either.
pub fn validate_name(v: &str, field: &str) -> Result<(), String> {
    let ok = !v.is_empty()
        && v.chars().count() <= MAX_NAME_CHARS
        && v.bytes().next().is_some_and(|b| b.is_ascii_alphanumeric())
        && v.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'/' | b'-'))
        && !v.contains("..")
        && !v.contains("//")
        && !v.ends_with('/')
        && !v.ends_with('.');
    if ok {
        Ok(())
    } else {
        Err(format!(
            "bad {} {:?}: [A-Za-z0-9._/-], <=64, start alphanumeric, no ..",
            field, v
        ))
    }
}

/// Validate a check-in status: exactly the five wire statuses.
/// Unknown statuses are rejected here (checkin.sh parity) even
/// though ingest renders them fail-visible when they arrive by file.
pub fn validate_status(v: &str) -> Result<Status, String> {
    match v {
        "working" => Ok(Status::Working),
        "done" => Ok(Status::Done),
        "blocked" => Ok(Status::Blocked),
        "needs_human" | "needs-human" => Ok(Status::NeedsHuman),
        "failed" => Ok(Status::Failed),
        "expired" => Ok(Status::Expired),
        _ => Err(format!(
            "bad status {:?}: working|done|blocked|needs_human|failed|expired",
            v
        )),
    }
}

pub fn validate_note(v: &str) -> Result<(), String> {
    if v.chars().count() <= MAX_NOTE_CHARS {
        Ok(())
    } else {
        Err(format!("note too long: >{} chars", MAX_NOTE_CHARS))
    }
}

/// JSON-escape a string for one JSONL row (quotes, backslash, and
/// control characters; other Unicode passes through as UTF-8, the
/// same shape Python's `json.dumps(..., ensure_ascii=False)`-ish
/// rows ingest already accepts — ingest unescapes either form).
pub fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

/// One check-in row as a JSONL line (no trailing newline).
pub fn row_json(agent: &str, lane: &str, status: &str, note: &str, ts: i64, seq: u64) -> String {
    format!(
        "{{\"agent\":\"{}\",\"lane\":\"{}\",\"status\":\"{}\",\"note\":\"{}\",\"ts\":{},\"seq\":{}}}",
        json_escape(agent),
        json_escape(lane),
        json_escape(status),
        json_escape(note),
        ts,
        seq
    )
}

/// Spool path beside a check-ins file: `checkins.jsonl` spools to
/// `checkins.spool.jsonl` (checkin.sh parity); any other name gets
/// `<file>.spool.jsonl` so two fleets in one directory never mix.
pub fn spool_path(checkins: &Path) -> PathBuf {
    let name = checkins
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "checkins.jsonl".to_string());
    let spool_name = match name.strip_suffix(".jsonl") {
        Some(stem) => format!("{}.spool.jsonl", stem),
        None => format!("{}.spool.jsonl", name),
    };
    checkins.with_file_name(spool_name)
}

/// Lock path beside a check-ins file — the same `.fleet-gif.lock`
/// checkin.sh/update.sh flock, so writers exclude each other.
pub fn lock_path(checkins: &Path) -> PathBuf {
    checkins.with_file_name(".fleet-gif.lock")
}

/// Spool-lock path: `checkins.spool.jsonl` locks via
/// `checkins.spool.lock` (checkin.sh parity, same file). Spool append
/// and the drainer's rename-aside are mutually exclusive under this
/// flock; a bare rename-drain still loses a row whose writer opened
/// the spool before the rename and writes after the remove
/// (docs/STRESS.md D1). Holders never wait on the main lock while
/// holding it, so there is no lock-ordering cycle.
pub fn spool_lock_path(checkins: &Path) -> PathBuf {
    let spool = spool_path(checkins);
    let name = spool
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "checkins.spool.jsonl".to_string());
    let lock_name = match name.strip_suffix(".jsonl") {
        Some(stem) => format!("{}.lock", stem),
        None => format!("{}.lock", name),
    };
    spool.with_file_name(lock_name)
}

/// Spool file name without `.jsonl` (`checkins.spool`), the stem
/// draining-aside names are built from.
fn spool_stem(spool: &Path) -> String {
    let name = spool
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "checkins.spool.jsonl".to_string());
    name.strip_suffix(".jsonl")
        .map(|stem| stem.to_string())
        .unwrap_or(name)
}

/// RAII spool lock (blocking; holders only append or rename, so
/// waits are short). Zero dependencies: `File::lock` is `flock(2)`
/// on Unix (same file the Python spool lock flocks, so the two
/// writers exclude each other) and `LockFileEx` on Windows. If
/// the lock cannot be taken (filesystem without locking) the
/// guard is inert and the caller proceeds unlocked — append
/// anyway, never drop the row.
struct SpoolLock {
    _file: Option<std::fs::File>,
}

fn spool_lock(checkins: &Path) -> SpoolLock {
    let path = spool_lock_path(checkins);
    let file = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(&path)
        .ok();
    if let Some(f) = &file {
        let _ = f.lock();
    }
    SpoolLock { _file: file }
    // Dropping the file closes the handle and releases the lock.
}

fn sync_parent(path: &Path) {
    // Directory fsync so the append survives a crash, not just the
    // file data. Best-effort: some filesystems refuse dir handles.
    if let Some(parent) = path.parent() {
        let dir = if parent.as_os_str().is_empty() {
            Path::new(".")
        } else {
            parent
        };
        if let Ok(f) = std::fs::File::open(dir) {
            let _ = f.sync_all();
        }
    }
}

fn append_lines(path: &Path, lines: &[String]) -> Result<(), String> {
    let mut fh = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| format!("cannot append {}: {}", path.display(), e))?;
    let mut buf = String::new();
    for line in lines {
        buf.push_str(line);
        buf.push('\n');
    }
    fh.write_all(buf.as_bytes())
        .map_err(|e| format!("cannot append {}: {}", path.display(), e))?;
    fh.sync_all()
        .map_err(|e| format!("cannot fsync {}: {}", path.display(), e))?;
    drop(fh);
    sync_parent(path);
    Ok(())
}

/// Highest `seq` already in the file (0 when none/unreadable rows).
/// Strict per-line parse: a malformed or duplicate-key line never
/// contributes a seq (its row renders as an ingest error instead).
pub fn max_seq(text: &str) -> u64 {
    let mut seq = 0u64;
    for line in text.lines() {
        if let Some(n) = int_field(line.trim(), "seq") {
            if (0..=MAX_SEQ).contains(&n) {
                seq = seq.max(n as u64);
            }
        }
    }
    seq
}

/// Outcome of a locked append: the seqs assigned, spool rows first.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AppendOutcome {
    /// Seq assigned to the caller's own row.
    pub seq: u64,
    /// Spooled rows drained ahead of it (0 in the common case).
    pub drained: usize,
}

/// Append one check-in row. **Caller must hold the main lock**
/// ([`append_with_lock`] is the locking entry point; tests call
/// this directly on private temp files). Drains the spool first, in
/// spool order, assigning fresh seqs; a corrupt spool row becomes
/// an `error/spool` failed row (checkin.sh parity), never dropped
/// and never fatal. The spool is renamed aside under the spool
/// flock before reading, so a concurrent spooler either lands in
/// the renamed file before the rename (and drains now) or appends
/// to a fresh spool file (and drains next check-in) — never into
/// a removed inode (docs/STRESS.md D1).
pub fn append_under_lock(
    checkins: &Path,
    agent: &str,
    lane: &str,
    status: &str,
    note: &str,
    ts: i64,
) -> Result<AppendOutcome, String> {
    validate_name(agent, "agent")?;
    validate_name(lane, "lane")?;
    validate_status(status)?;
    validate_note(note)?;

    let existing = match std::fs::read_to_string(checkins) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => String::new(),
        Err(e) => return Err(format!("cannot read {}: {}", checkins.display(), e)),
    };
    let mut seq = max_seq(&existing);

    // Caller holds the main flock, so any pre-existing draining
    // file is an orphan from a crashed drainer (no live drainer can
    // exist): drain those first. Then rename the live spool aside
    // under the spool flock: spool appends serialize against the
    // rename, so no row lands in the inode being read/removed.
    // Asides are only removed after their rows are durably
    // appended; on failure their bytes go back to the spool under
    // the spool lock — never silently dropped.
    let spool = spool_path(checkins);
    let mut asides: Vec<PathBuf> = Vec::new();
    if let Some(parent) = spool.parent() {
        let dir = if parent.as_os_str().is_empty() {
            Path::new(".")
        } else {
            parent
        };
        // Aside names drop the `.jsonl`: checkins.spool.draining.*
        // (checkin.sh parity, so either drainer sweeps the other's
        // orphans).
        let prefix = format!("{}.draining.", spool_stem(&spool));
        if let Ok(entries) = std::fs::read_dir(dir) {
            let mut orphans: Vec<(std::time::SystemTime, PathBuf)> = entries
                .flatten()
                .filter(|e| e.file_name().to_string_lossy().starts_with(&prefix))
                .map(|e| {
                    let mtime = e
                        .metadata()
                        .and_then(|m| m.modified())
                        .unwrap_or(std::time::SystemTime::UNIX_EPOCH);
                    (mtime, e.path())
                })
                .collect();
            orphans.sort();
            asides.extend(orphans.into_iter().map(|(_, p)| p));
        }
    }
    {
        let _guard = spool_lock(checkins);
        if spool.exists() {
            let nanos = std::time::SystemTime::now()
                .duration_since(std::time::SystemTime::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            let aside = spool.with_file_name(format!(
                "{}.draining.{}.{}",
                spool_stem(&spool),
                std::process::id(),
                nanos
            ));
            if std::fs::rename(&spool, &aside).is_ok() {
                asides.push(aside);
            }
        }
    }
    let mut spool_rows: Vec<String> = Vec::new();
    for aside in &asides {
        // Per-line UTF-8: one invalid byte poisons only its own
        // row (it becomes error/spool below), never the whole
        // spool — read_to_string().unwrap_or_default() silently
        // dropped every spooled row behind one bad byte.
        let bytes = std::fs::read(aside).unwrap_or_default();
        for raw in bytes.split(|b| *b == b'\n') {
            let line = match std::str::from_utf8(raw) {
                Ok(t) => t.trim().to_string(),
                Err(_) => "\u{fffd}invalid-utf8-spool-row".to_string(),
            };
            if !line.is_empty() {
                spool_rows.push(line);
            }
        }
    }
    let restore_spool = |asides: &[PathBuf]| {
        if asides.is_empty() {
            return;
        }
        let _guard = spool_lock(checkins);
        let mut bytes: Vec<u8> = Vec::new();
        for aside in asides {
            if let Ok(b) = std::fs::read(aside) {
                bytes.extend_from_slice(&b);
                if !b.is_empty() && !b.ends_with(b"\n") {
                    bytes.push(b'\n');
                }
            }
        }
        if !bytes.is_empty() {
            if let Ok(mut fh) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(&spool)
            {
                let _ = fh.write_all(&bytes);
                let _ = fh.sync_all();
            }
        }
        for aside in asides {
            let _ = std::fs::remove_file(aside);
        }
    };
    if seq + spool_rows.len() as u64 + 1 > MAX_SEQ as u64 {
        restore_spool(&asides);
        return Err(format!(
            "seq space exhausted at {}; nothing appended -- archive/rotate {}",
            MAX_SEQ,
            checkins.display()
        ));
    }

    let mut lines: Vec<String> = Vec::new();
    for (i, line) in spool_rows.iter().enumerate() {
        seq += 1;
        match parse_line(line, i as u64) {
            Some(row) => lines.push(row_json(
                &row.agent,
                &row.lane,
                row.status.as_str(),
                &row.note,
                row.ts,
                seq,
            )),
            None => lines.push(row_json(
                "error",
                "spool",
                "failed",
                "corrupt spool row",
                ts,
                seq,
            )),
        }
    }
    let drained = lines.len();
    seq += 1;
    lines.push(row_json(agent, lane, status, note, ts, seq));
    if let Err(e) = append_lines(checkins, &lines) {
        restore_spool(&asides);
        return Err(e);
    }
    for aside in &asides {
        let _ = std::fs::remove_file(aside);
    }
    Ok(AppendOutcome { seq, drained })
}

/// Outcome of [`append_with_lock`]: appended under the main lock,
/// or the lock was unavailable and the caller must spool (never
/// drop) — the `checkin.sh` exit-3 path.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LockedAppend {
    Appended(AppendOutcome),
    /// Lock timeout / lock error, with the reason for the receipt.
    Unavailable(String),
}

/// Locking entry point: take the main lock (`.fleet-gif.lock`,
/// the `checkin.sh` lock file) with a deadline, then
/// [`append_under_lock`] — spool drain included, on every
/// platform std locking supports (Unix `flock(2)`, Windows
/// `LockFileEx`). Validation errors return `Err` before any lock
/// attempt, so a bad row never spools. A lock that cannot be
/// taken within `timeout` (or at all) is `Unavailable`, never an
/// unlocked append: seq uniqueness is a lock guarantee.
pub fn append_with_lock(
    checkins: &Path,
    agent: &str,
    lane: &str,
    status: &str,
    note: &str,
    ts: i64,
    timeout: std::time::Duration,
) -> Result<LockedAppend, String> {
    validate_name(agent, "agent")?;
    validate_name(lane, "lane")?;
    validate_status(status)?;
    validate_note(note)?;
    match acquire_main_lock(checkins, timeout, true) {
        Ok(_guard) => Ok(LockedAppend::Appended(append_under_lock(
            checkins, agent, lane, status, note, ts,
        )?)),
        Err(why) => Ok(LockedAppend::Unavailable(why)),
    }
}

/// Spool one row when the lock is unavailable (checkin.sh parity:
/// exit 3 at the CLI, row never dropped). The spooled row carries
/// `"spooled":true` and no seq; the draining check-in assigns seqs
/// in spool order and strips the flag by rewriting the row. The
/// append holds the spool flock so it serializes against a
/// drainer's rename-aside (docs/STRESS.md D1).
pub fn spool_row(
    checkins: &Path,
    agent: &str,
    lane: &str,
    status: &str,
    note: &str,
    ts: i64,
) -> Result<PathBuf, String> {
    validate_name(agent, "agent")?;
    validate_name(lane, "lane")?;
    validate_status(status)?;
    validate_note(note)?;
    let spool = spool_path(checkins);
    let line = format!(
        "{{\"agent\":\"{}\",\"lane\":\"{}\",\"status\":\"{}\",\"note\":\"{}\",\"ts\":{},\"spooled\":true}}",
        json_escape(agent),
        json_escape(lane),
        json_escape(status),
        json_escape(note),
        ts
    );
    let _guard = spool_lock(checkins);
    append_lines(&spool, &[line])?;
    Ok(spool)
}

/// Outcome of [`render_fresh`]: the fleet actually rendered (its
/// triage is what the renamed GIF shows), GIF bytes, and how many
/// renders it took (1 unless the input changed mid-render).
#[derive(Clone, Debug)]
pub struct RenderOutcome {
    pub fleet: Fleet,
    pub bytes: usize,
    pub attempts: usize,
}

/// Input snapshot identity: byte-exact text, missing, or unreadable
/// (error string). Freshness is snapshot equality, not seq alone —
/// legacy rows carry no seq and a same-seq edit must still count.
#[derive(Clone, Debug, PartialEq, Eq)]
enum Snapshot {
    Missing,
    Text(String),
    Unreadable(String),
}

fn snapshot(input: &Path) -> Snapshot {
    match std::fs::read_to_string(input) {
        Ok(text) => Snapshot::Text(text),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Snapshot::Missing,
        Err(e) => Snapshot::Unreadable(e.to_string()),
    }
}

fn fleet_of(snap: &Snapshot) -> Fleet {
    match snap {
        Snapshot::Text(text) => parse_jsonl(text),
        // Missing/unreadable renders the red E1 empty fleet, never
        // a green all-clear (watch parity).
        _ => parse_jsonl(""),
    }
}

/// RAII main lock (`.fleet-gif.lock`, the checkin.sh lock file).
/// Acquired non-blocking with a deadline via `File::try_lock`
/// (`flock(2)` on Unix — interops with `checkin.sh` — and
/// `LockFileEx` on Windows). `strict` (check-in append): any
/// lock error is `Err`, so the caller spools instead of
/// appending unlocked. Non-strict (render freshness): a
/// filesystem without locking yields an inert guard and
/// freshness falls back to the snapshot check alone (best
/// effort, NFS is documented undefined).
struct MainLock {
    _file: Option<std::fs::File>,
}

fn acquire_main_lock(
    input: &Path,
    deadline: std::time::Duration,
    strict: bool,
) -> Result<MainLock, String> {
    let path = lock_path(input);
    let file = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(&path)
        .map_err(|e| format!("cannot open lock {}: {}", path.display(), e))?;
    let start = std::time::Instant::now();
    loop {
        match file.try_lock() {
            Ok(()) => break,
            Err(std::fs::TryLockError::WouldBlock) => {
                if start.elapsed() >= deadline {
                    return Err(format!(
                        "lock timeout after {}s on {} (another check-in/render holds it)",
                        deadline.as_secs_f64(),
                        path.display()
                    ));
                }
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            Err(std::fs::TryLockError::Error(e)) => {
                if strict {
                    return Err(format!("cannot lock {}: {}", path.display(), e));
                }
                break; // no locking here: inert guard, check-only
            }
        }
    }
    Ok(MainLock { _file: Some(file) })
}

fn write_tmp_gif(out: &Path, gif: &[u8]) -> Result<PathBuf, String> {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let tmp = out.with_extension(format!("gif.tmp{}-{}", std::process::id(), nanos));
    let write = (|| -> std::io::Result<()> {
        let mut fh = std::fs::File::create(&tmp)?;
        fh.write_all(gif)?;
        fh.sync_all()
    })();
    if let Err(e) = write {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("cannot write {}: {}", out.display(), e));
    }
    Ok(tmp)
}

fn rename_tmp(tmp: &Path, out: &Path) -> Result<(), String> {
    std::fs::rename(tmp, out).map_err(|e| {
        let _ = std::fs::remove_file(tmp);
        format!("cannot write {}: {}", out.display(), e)
    })?;
    sync_parent(out);
    Ok(())
}

/// Render `input` to `out` without ever renaming a stale GIF over
/// a newer one (K2). Each attempt renders unlocked (appends are
/// not blocked behind a render), writes a temp GIF, then takes
/// the main flock only to re-check that the input still equals
/// the rendered snapshot and rename. If a concurrent check-in
/// landed mid-render — its row, and possibly its own newer GIF —
/// the stale temp is discarded and the fresh input re-rendered.
/// After 8 changed attempts one final render runs entirely under
/// the lock, so a burst cannot livelock this into giving up with
/// a stale GIF in place. Caller must not hold the main flock.
/// `require_input` (check-in) errors on a missing/unreadable
/// input instead of rendering the E1 empty fleet (watch).
pub fn render_fresh(
    input: &Path,
    out: &Path,
    now: i64,
    frames: usize,
    require_input: bool,
) -> Result<RenderOutcome, String> {
    render_fresh_with_hook(input, out, now, frames, require_input, &mut |_| {})
}

/// [`render_fresh`] with a test hook fired after each unlocked
/// render, before the locked freshness check — the exact window
/// a concurrent check-in races in.
#[doc(hidden)]
pub fn render_fresh_with_hook(
    input: &Path,
    out: &Path,
    now: i64,
    frames: usize,
    require_input: bool,
    hook: &mut dyn FnMut(usize),
) -> Result<RenderOutcome, String> {
    let check_snap = |snap: &Snapshot| -> Result<(), String> {
        if require_input {
            match snap {
                Snapshot::Missing => {
                    return Err(format!("cannot read {}: not found", input.display()))
                }
                Snapshot::Unreadable(e) => {
                    return Err(format!("cannot read {}: {}", input.display(), e))
                }
                Snapshot::Text(_) => {}
            }
        }
        Ok(())
    };
    for attempt in 0..8 {
        let snap = snapshot(input);
        check_snap(&snap)?;
        let fleet = fleet_of(&snap);
        let gif = render_gif(&fleet, now, &RenderOpts::default(), frames);
        hook(attempt);
        let tmp = write_tmp_gif(out, &gif)?;
        match acquire_main_lock(input, std::time::Duration::from_secs(2), false) {
            Ok(_guard) => {
                if snapshot(input) == snap {
                    let bytes = gif.len();
                    rename_tmp(&tmp, out)?;
                    return Ok(RenderOutcome {
                        fleet,
                        bytes,
                        attempts: attempt + 1,
                    });
                }
                // Input moved under us: our GIF is already stale
                // and a newer one may already be renamed in place.
                // Discard, never overwrite, re-render fresh.
                let _ = std::fs::remove_file(&tmp);
            }
            Err(_) => {
                // Lock held past the deadline (a long append/render
                // is in flight): same discard-and-retry; the final
                // locked render below bounds the total wait.
                let _ = std::fs::remove_file(&tmp);
            }
        }
    }
    // Final attempt under the lock: appends wait for one render
    // (milliseconds), freshness is then unconditional.
    let _guard = acquire_main_lock(input, std::time::Duration::from_secs(10), false)?;
    let snap = snapshot(input);
    check_snap(&snap)?;
    let fleet = fleet_of(&snap);
    let gif = render_gif(&fleet, now, &RenderOpts::default(), frames);
    let tmp = write_tmp_gif(out, &gif)?;
    let bytes = gif.len();
    rename_tmp(&tmp, out)?;
    Ok(RenderOutcome {
        fleet,
        bytes,
        attempts: 9,
    })
}
