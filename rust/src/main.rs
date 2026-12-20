//! fleet-gif-core binary: the Rust default path where parity holds.
//!
//! Usage:
//!   fleet-gif-core render [checkins.jsonl] [out.gif] [now_epoch]
//!                  [--frames N] [--demo] [--keys] [--state FILE]
//!   fleet-gif-core checkin <agent> <lane> <status> <note>
//!                  [--file checkins.jsonl] [--out fleet.gif]
//!                  [--now EPOCH] [--frames N] [--no-render]
//!   fleet-gif-core watch [checkins.jsonl] [--out fleet.gif]
//!                  [--command-sh PATH] [--from NAME]
//!                  [--interval-ms N] [--now EPOCH] [--once]
//!                  [--no-color] [--no-render] [--frames N]
//!   fleet-gif-core [checkins.jsonl] [out.gif] [now_epoch]   (legacy)
//!
//! `render` is the legacy positional form with a name. `checkin`
//! appends one row under the same `.fleet-gif.lock` flock as
//! checkin.sh (by re-executing itself under `flock`), spools when
//! the lock is unavailable, then full-renders. `watch` is the live
//! terminal triage view (docs/WATCH.md): poll-mtime refresh, j/k
//! exception focus, confirm-gated ack/assign via `command.sh`.
//!
//! Exit discipline: this binary never exits the process abruptly.
//! Every error path returns through `run`, so a live
//! `TerminalGuard` is always restored (cursor, screen, saved
//! `stty` mode) before the process reports failure — a failed
//! refresh or write mid-session must not strand the user's
//! terminal in raw mode. Panic unwind drops the guard too.

use fleet_gif_core::checkin;
use fleet_gif_core::hook::{self, Action, HookState, TerminalGuard};
use fleet_gif_core::ingest::parse_jsonl;
use fleet_gif_core::layout::Mode;
use fleet_gif_core::model::{Fleet, Lane, Status};
use fleet_gif_core::renderer::{
    display_lanes, render_gif, RenderOpts, MAX_DISPLAY_LANES, MAX_FRAMES,
};
use fleet_gif_core::triage;
use fleet_gif_core::watch::{self, FileStamp, WatchAction, WatchState};
use std::io::{IsTerminal, Read, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const USAGE: &str = "\
fleet-gif-core render [checkins.jsonl] [out.gif] [now_epoch] [--frames N] [--demo] [--keys] [--state FILE]
fleet-gif-core checkin <agent> <lane> <status> <note> [--file F] [--out GIF] [--now EPOCH] [--frames N] [--no-render]
fleet-gif-core watch [checkins.jsonl] [--out GIF] [--command-sh PATH] [--from NAME] [--interval-ms N] [--now EPOCH] [--once] [--no-color] [--no-render] [--frames N]
fleet-gif-core [checkins.jsonl] [out.gif] [now_epoch]  (legacy render)
status: working|done|blocked|needs_human|failed
render --keys (opt-in, stdin only): j/k move, Enter expand, t triage-only, v view, p pause, r refresh, q/Ctrl-C quit
watch keys: j/k exceptions, J/K lane, t triage, a ack (confirm), c assign prompt, r refresh, q/Ctrl-C quit";

/// CLI error with process exit code: 2 usage/validation/IO,
/// 3 spooled (lock unavailable, row saved), 4 render debt / corrupt.
struct CliError {
    msg: String,
    code: u8,
}

impl CliError {
    fn new(msg: String, code: u8) -> CliError {
        CliError { msg, code }
    }
}

impl From<String> for CliError {
    fn from(msg: String) -> CliError {
        CliError { msg, code: 2 }
    }
}

impl From<&str> for CliError {
    fn from(msg: &str) -> CliError {
        CliError {
            msg: msg.to_string(),
            code: 2,
        }
    }
}

type CliResult<T> = Result<T, CliError>;

fn now_epoch() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn demo_fleet(now: i64) -> Fleet {
    // Synthetic example fleet, labelled as such in every note.
    let mk = |lane: &str, status: Status, note: &str, ago: i64| {
        Lane::new("demo", lane, status, note, now - ago)
    };
    Fleet::new(vec![
        mk(
            "publish",
            Status::NeedsHuman,
            "synthetic example license decision",
            60,
        ),
        mk(
            "predict",
            Status::Failed,
            "synthetic example greedy dead end",
            120,
        ),
        mk(
            "fanout",
            Status::Blocked,
            "synthetic example paths truncated",
            180,
        ),
        mk(
            "curate",
            Status::Working,
            "synthetic example student training",
            30,
        ),
        mk("spec", Status::Working, "synthetic example next lane", 45),
        mk("render", Status::Working, "synthetic example frames", 20),
        mk("ingest", Status::Done, "synthetic example 2100 labels", 600),
        mk("agreement", Status::Done, "synthetic example 87 pct", 540),
    ])
}

// ---------------------------------------------------------------- render

struct RenderArgs {
    input: String,
    output: String,
    now: i64,
    frames: usize,
    demo: bool,
    keys: bool,
    state_file: Option<String>,
}

/// Parse render argv strictly: unknown flags, missing flag values,
/// bad numbers, and excess positionals are loud errors, never
/// silently reinterpreted as filenames or defaults.
fn parse_render_args(argv: &[String]) -> CliResult<Option<RenderArgs>> {
    let mut positional: Vec<String> = Vec::new();
    let (mut frames, mut demo, mut keys, mut state_file) = (10usize, false, false, None);
    let mut i = 0;
    while i < argv.len() {
        match argv[i].as_str() {
            "--frames" => {
                i += 1;
                let v = argv
                    .get(i)
                    .ok_or_else(|| "--frames needs a value".to_string())?;
                frames = parse_frames(v)?;
            }
            "--demo" => demo = true,
            "--keys" => keys = true,
            "--state" => {
                i += 1;
                state_file = Some(
                    argv.get(i)
                        .cloned()
                        .ok_or_else(|| "--state needs a file".to_string())?,
                );
            }
            "--help" | "-h" => {
                println!("{}", USAGE);
                return Ok(None);
            }
            other if other.starts_with('-') && other.len() > 1 => {
                return Err(format!("unknown flag {:?}\n{}", other, USAGE).into());
            }
            other => positional.push(other.to_string()),
        }
        i += 1;
    }
    // With --demo there is no input positional: [out.gif] [now_epoch].
    let max_positional = if demo { 2 } else { 3 };
    if positional.len() > max_positional {
        return Err(format!(
            "too many arguments: {:?}\n{}",
            &positional[max_positional..],
            USAGE
        )
        .into());
    }
    let (input, output, now_arg) = if demo {
        (
            "checkins.jsonl".to_string(),
            positional
                .first()
                .cloned()
                .unwrap_or_else(|| "fleet.gif".into()),
            positional.get(1),
        )
    } else {
        (
            positional
                .first()
                .cloned()
                .unwrap_or_else(|| "checkins.jsonl".into()),
            positional
                .get(1)
                .cloned()
                .unwrap_or_else(|| "fleet.gif".into()),
            positional.get(2),
        )
    };
    let now = parse_now(now_arg)?;
    Ok(Some(RenderArgs {
        input,
        output,
        now,
        frames,
        demo,
        keys,
        state_file,
    }))
}

fn parse_frames(v: &str) -> CliResult<usize> {
    let mut frames = v
        .parse::<usize>()
        .ok()
        .filter(|&n| n >= 1)
        .ok_or_else(|| format!("--frames: bad count {:?}", v))?;
    if frames > MAX_FRAMES {
        eprintln!(
            "fleet-gif-core: warning: --frames {} capped at {}",
            frames, MAX_FRAMES
        );
        frames = MAX_FRAMES;
    }
    Ok(frames)
}

fn parse_now(arg: Option<&String>) -> CliResult<i64> {
    match arg {
        Some(s) => s
            .parse::<i64>()
            .map_err(|_| format!("now_epoch: bad integer {:?}", s).into()),
        None => Ok(now_epoch()),
    }
}

fn load_fleet(input: &str) -> CliResult<Fleet> {
    let text =
        std::fs::read_to_string(input).map_err(|e| format!("cannot read {}: {}", input, e))?;
    Ok(parse_jsonl(&text))
}

/// Loud, on stderr, whenever the picture is not the whole
/// trustworthy story: empty/garbage/future data, or folded lanes.
fn warn_fleet(fleet: &Fleet, now: i64, triage_only: bool) {
    if fleet.is_empty() {
        eprintln!(
            "fleet-gif-core: warning: no lanes (empty or all-malformed check-ins); rendering red E{}",
            triage::error_count(fleet, now)
        );
    } else if triage::error_count(fleet, now) > 0 {
        eprintln!(
            "fleet-gif-core: warning: {} ingest/future error(s); header E{} and red tier",
            triage::error_count(fleet, now),
            triage::error_count(fleet, now)
        );
    }
    let folded = display_lanes(fleet, now, triage_only).folded;
    if folded > 0 {
        eprintln!(
            "fleet-gif-core: warning: {} lanes exceeds display cap {}; {} folded into summary cells (header counts exact)",
            fleet.len(),
            MAX_DISPLAY_LANES,
            folded
        );
    }
}

/// Atomic GIF write: temp sibling + fsync + rename, so a reader
/// never sees a torn GIF and a crash never truncates the old one.
fn write_bytes_atomic(path: &Path, bytes: &[u8]) -> CliResult<()> {
    let tmp = path.with_extension(format!("gif.tmp{}", std::process::id()));
    let write = (|| -> std::io::Result<()> {
        let mut fh = std::fs::File::create(&tmp)?;
        fh.write_all(bytes)?;
        fh.sync_all()?;
        drop(fh);
        std::fs::rename(&tmp, path)
    })();
    if let Err(e) = write {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("cannot write {}: {}", path.display(), e).into());
    }
    Ok(())
}

fn write_gif(
    output: &str,
    fleet: &Fleet,
    now: i64,
    frames: usize,
    state: &HookState,
    keys: bool,
) -> CliResult<usize> {
    let opts = RenderOpts {
        frame: 0,
        selected: if keys { Some(state.cursor) } else { None },
        expanded: state.expanded,
        forced_mode: state.view,
        triage_only: state.triage_only,
        folded: 0,
    };
    let frames = if state.paused { 1 } else { frames };
    let gif = render_gif(fleet, now, &opts, frames);
    write_bytes_atomic(Path::new(output), &gif)?;
    Ok(gif.len())
}

fn status_line(args: &RenderArgs, fleet: &Fleet, state: &HookState, bytes: usize) -> String {
    let display = display_lanes(fleet, args.now, state.triage_only);
    let visible = &display.lanes;
    let mode = state.view.unwrap_or_else(|| Mode::for_count(visible.len()));
    let cursor_lane = visible
        .get(state.cursor)
        .map(|l| format!("{}/{}", l.agent, l.lane))
        .unwrap_or_else(|| "-".into());
    format!(
        "{} tier={} lanes={} visible={} folded={} mode={} cursor={} ({}) expanded={} triage_only={} paused={} refreshes={} gif={}B -> {}",
        triage::header_label(fleet, args.now),
        triage::tier(fleet, args.now).name(),
        fleet.len(),
        visible.len(),
        display.folded,
        mode.name(),
        state.cursor,
        cursor_lane,
        state.expanded,
        state.triage_only,
        state.paused,
        state.refreshes,
        bytes,
        args.output,
    )
}

fn display_count(fleet: &Fleet, now: i64, state: &HookState) -> usize {
    display_lanes(fleet, now, state.triage_only).lanes.len()
}

fn run_render(args: RenderArgs) -> CliResult<()> {
    let load = |args: &RenderArgs| -> CliResult<Fleet> {
        if args.demo {
            Ok(demo_fleet(args.now))
        } else {
            load_fleet(&args.input)
        }
    };
    let mut fleet = load(&args)?;
    let mut state = HookState::default();
    if let Some(path) = &args.state_file {
        if let Ok(saved) = std::fs::read_to_string(path) {
            match HookState::restore(&saved) {
                Ok(restored) => state = restored,
                Err(e) => eprintln!("fleet-gif-core: ignoring saved state: {}", e),
            }
        }
    }
    state.quit = false;
    // Serialized cursor is never trusted as an index into this fleet.
    state.clamp_cursor(display_count(&fleet, args.now, &state));
    warn_fleet(&fleet, args.now, state.triage_only);

    if !args.keys {
        let bytes = write_gif(&args.output, &fleet, args.now, args.frames, &state, false)?;
        println!("{}", status_line(&args, &fleet, &state, bytes));
        return Ok(());
    }

    // Opt-in keyboard hook: this process's stdin only, never global.
    let saved_stty = if std::io::stdin().is_terminal() {
        hook::enter_raw_mode()
    } else {
        None
    };
    let stdout = std::io::stdout();
    let mut guard = match TerminalGuard::new(stdout.lock(), saved_stty.clone()) {
        Ok(guard) => guard,
        Err(e) => {
            if let Some(saved) = &saved_stty {
                hook::restore_stty(saved);
            }
            return Err(format!("terminal guard: {}", e).into());
        }
    };

    // Everything inside the guard returns errors as values; the
    // guard is restored below before any error is reported.
    let session = (|| -> CliResult<()> {
        let bytes = write_gif(&args.output, &fleet, args.now, args.frames, &state, true)?;
        let _ = writeln!(
            guard.writer(),
            "{}\r\nkeys: j/k move  Enter expand  t triage  v view  p pause  r refresh  q/Ctrl-C quit",
            status_line(&args, &fleet, &state, bytes)
        );
        let _ = guard.writer().flush();

        let mut stdin = std::io::stdin().lock();
        let mut buf = [0u8; 64];
        loop {
            match stdin.read(&mut buf) {
                Ok(0) => break, // EOF: restore and exit cleanly
                Err(e) => return Err(format!("reading keys: {}", e).into()),
                Ok(n) => {
                    let mut dirty = false;
                    for key in hook::parse_keys(&buf[..n]) {
                        let count = display_count(&fleet, args.now, &state);
                        match state.apply(key, count) {
                            Action::Quit => break,
                            Action::Refresh => {
                                fleet = load(&args)?;
                                state.clamp_cursor(display_count(&fleet, args.now, &state));
                                dirty = true;
                            }
                            Action::Redraw => dirty = true,
                            Action::None => {}
                        }
                    }
                    if dirty {
                        // Render before honouring quit: keys arriving
                        // in one chunk (j, Enter, q) must still land
                        // their final state.
                        state.clamp_cursor(display_count(&fleet, args.now, &state));
                        let bytes =
                            write_gif(&args.output, &fleet, args.now, args.frames, &state, true)?;
                        let _ = writeln!(
                            guard.writer(),
                            "\r{}",
                            status_line(&args, &fleet, &state, bytes)
                        );
                        let _ = guard.writer().flush();
                    }
                    if state.quit {
                        break;
                    }
                }
            }
        }
        Ok(())
    })();

    guard.restore();
    drop(guard);

    if let Some(path) = &args.state_file {
        let _ = std::fs::write(path, state.serialize());
    }
    println!("fleet-gif-core: hook state {}", state.serialize());
    session
}

// --------------------------------------------------------------- checkin

struct CheckinArgs {
    agent: String,
    lane: String,
    status: String,
    note: String,
    file: PathBuf,
    out: Option<PathBuf>,
    now: i64,
    frames: usize,
    render: bool,
}

fn sibling(path: &Path, name: &str) -> PathBuf {
    path.with_file_name(name)
}

fn parse_checkin_args(argv: &[String]) -> CliResult<Option<CheckinArgs>> {
    let mut positional: Vec<String> = Vec::new();
    let (mut file, mut out, mut now_arg, mut frames, mut render) =
        (PathBuf::from("checkins.jsonl"), None, None, 10usize, true);
    let mut i = 0;
    let mut literal = false;
    while i < argv.len() {
        let arg = &argv[i];
        if literal {
            positional.push(arg.clone());
        } else {
            match arg.as_str() {
                "--" => literal = true,
                "--file" => {
                    i += 1;
                    file = PathBuf::from(
                        argv.get(i)
                            .ok_or_else(|| "--file needs a path".to_string())?,
                    );
                }
                "--out" => {
                    i += 1;
                    out = Some(PathBuf::from(
                        argv.get(i)
                            .ok_or_else(|| "--out needs a path".to_string())?,
                    ));
                }
                "--now" => {
                    i += 1;
                    now_arg = Some(
                        argv.get(i)
                            .cloned()
                            .ok_or_else(|| "--now needs epoch seconds".to_string())?,
                    );
                }
                "--frames" => {
                    i += 1;
                    frames = parse_frames(
                        argv.get(i)
                            .ok_or_else(|| "--frames needs a value".to_string())?,
                    )?;
                }
                "--no-render" => render = false,
                "--help" | "-h" => {
                    println!("{}", USAGE);
                    return Ok(None);
                }
                other if other.starts_with('-') && other.len() > 1 && positional.len() < 3 => {
                    return Err(format!("unknown flag {:?}\n{}", other, USAGE).into());
                }
                // The note (4th positional) may start with '-'.
                _ => positional.push(arg.clone()),
            }
        }
        i += 1;
    }
    if positional.len() != 4 {
        return Err(format!(
            "checkin needs <agent> <lane> <status> <note> (got {} args)\n{}",
            positional.len(),
            USAGE
        )
        .into());
    }
    let now = parse_now(now_arg.as_ref())?;
    Ok(Some(CheckinArgs {
        agent: positional[0].clone(),
        lane: positional[1].clone(),
        status: positional[2].clone(),
        note: positional[3].clone(),
        file,
        out,
        now,
        frames,
        render,
    }))
}

fn validate_checkin(args: &CheckinArgs) -> CliResult<()> {
    checkin::validate_name(&args.agent, "agent")?;
    checkin::validate_name(&args.lane, "lane")?;
    checkin::validate_status(&args.status)?;
    checkin::validate_note(&args.note)?;
    Ok(())
}

/// Hidden child: runs under `flock`, does the append, prints
/// `seq=N drained=M`. Exit codes avoid 1 so the parent can tell a
/// flock timeout (exit 1 without --conflict-exit-code support)
/// apart from a child failure.
fn run_append_child(argv: &[String]) -> CliResult<()> {
    let args = parse_checkin_args(argv)?.ok_or_else(|| "append child: no args".to_string())?;
    validate_checkin(&args)?;
    let outcome = checkin::append_under_lock(
        &args.file,
        &args.agent,
        &args.lane,
        &args.status,
        &args.note,
        args.now,
    )
    .map_err(|e| CliError::new(e, 4))?;
    println!("seq={} drained={}", outcome.seq, outcome.drained);
    Ok(())
}

enum LockOutcome {
    Appended {
        seq: u64,
        drained: usize,
    },
    /// flock missing or timed out: caller spools (never drops).
    Unavailable(String),
}

fn flock_program(checkins: &Path) -> PathBuf {
    // Installer shim beside the fleet (macOS has no system flock),
    // else PATH lookup. Mirrors update.sh.
    let shim = sibling(checkins, "bin/flock");
    if is_executable(&shim) {
        shim
    } else {
        PathBuf::from("flock")
    }
}

fn is_executable(path: &Path) -> bool {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::metadata(path)
            .map(|md| md.is_file() && md.permissions().mode() & 0o111 != 0)
            .unwrap_or(false)
    }
    #[cfg(not(unix))]
    {
        path.is_file()
    }
}

/// Append under the shared flock by re-executing this binary as
/// the hidden append child. Arguments are argv, never a shell.
fn append_locked(args: &CheckinArgs) -> CliResult<LockOutcome> {
    let timeout = std::env::var("FLEET_LOCK_TIMEOUT").unwrap_or_else(|_| "10".to_string());
    if timeout.parse::<f64>().map(|t| t < 0.0).unwrap_or(true) {
        return Err(format!("FLEET_LOCK_TIMEOUT: bad seconds {:?}", timeout).into());
    }
    let self_exe = std::env::current_exe()
        .map_err(|e| format!("cannot locate own binary for flock re-exec: {}", e))?;
    let lock = checkin::lock_path(&args.file);
    let child_args: Vec<String> = vec![
        "__checkin-append".into(),
        "--file".into(),
        args.file.to_string_lossy().into_owned(),
        "--now".into(),
        args.now.to_string(),
        "--no-render".into(),
        "--".into(),
        args.agent.clone(),
        args.lane.clone(),
        args.status.clone(),
        args.note.clone(),
    ];
    // GNU flock supports --conflict-exit-code; the installer shim
    // may not. Try with it, fall back without (child never exits 1,
    // so exit 1 then unambiguously means lock conflict).
    for conflict_flag in [true, false] {
        let mut cmd = std::process::Command::new(flock_program(&args.file));
        cmd.arg("-w").arg(&timeout);
        if conflict_flag {
            cmd.args(["--conflict-exit-code", "3"]);
        }
        cmd.arg(&lock).arg(&self_exe).args(&child_args);
        let output = match cmd.output() {
            Ok(output) => output,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                return Ok(LockOutcome::Unavailable("flock not found".to_string()));
            }
            Err(e) => return Err(format!("cannot run flock: {}", e).into()),
        };
        let stdout = String::from_utf8_lossy(&output.stdout).into_owned();
        let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
        if output.status.success() {
            let mut seq = None;
            let mut drained = 0usize;
            for part in stdout.split_whitespace() {
                if let Some(v) = part.strip_prefix("seq=") {
                    seq = v.parse::<u64>().ok();
                }
                if let Some(v) = part.strip_prefix("drained=") {
                    drained = v.parse::<usize>().unwrap_or(0);
                }
            }
            return match seq {
                Some(seq) => Ok(LockOutcome::Appended { seq, drained }),
                None => Err(CliError::new(
                    format!("append child gave no seq (stdout {:?})", stdout.trim()),
                    4,
                )),
            };
        }
        let code = output.status.code().unwrap_or(-1);
        if conflict_flag
            && (stderr.contains("conflict-exit-code") || stderr.contains("unrecognized"))
        {
            continue; // shim without the flag: retry plain
        }
        if code == 3 || (!conflict_flag && code == 1) {
            return Ok(LockOutcome::Unavailable(format!(
                "lock timeout after {}s",
                timeout
            )));
        }
        return Err(CliError::new(
            format!("checkin append failed (exit {}): {}", code, stderr.trim()),
            4,
        ));
    }
    unreachable!("flock loop returns on both iterations")
}

fn run_checkin(args: CheckinArgs) -> CliResult<()> {
    validate_checkin(&args)?;
    let (seq, drained) = match append_locked(&args)? {
        LockOutcome::Appended { seq, drained } => (seq, drained),
        LockOutcome::Unavailable(why) => {
            let spool = checkin::spool_row(
                &args.file,
                &args.agent,
                &args.lane,
                &args.status,
                &args.note,
                args.now,
            )
            .map_err(|e| CliError::new(e, 4))?;
            return Err(CliError::new(
                format!(
                    "spooled ({}): {} {} -> {}; not dropped, drains on next check-in",
                    why,
                    args.status,
                    args.lane,
                    spool.display()
                ),
                3,
            ));
        }
    };
    if drained > 0 {
        eprintln!(
            "fleet-gif-core: drained {} spooled row(s) ahead of seq {}",
            drained, seq
        );
    }
    if !args.render {
        println!(
            "checkin seq={} {}/{} {} -> {}",
            seq,
            args.agent,
            args.lane,
            args.status,
            args.file.display()
        );
        return Ok(());
    }
    // Full render (frame 0 always current; no micro-append here).
    let out = args
        .out
        .clone()
        .unwrap_or_else(|| sibling(&args.file, "fleet.gif"));
    // Freshness-guarded render (K2): the append flock is already
    // released, so a plain render could rename a stale GIF over a
    // concurrent check-in's newer one and bury its needs_human.
    let render_result = checkin::render_fresh(&args.file, &out, args.now, args.frames, true)
        .map(|r| (r.fleet, r.bytes))
        .map_err(|e| CliError::new(e, 4));
    match render_result {
        Ok((fleet, bytes)) => {
            let _ = std::fs::remove_file(sibling(&args.file, ".render-spool"));
            warn_fleet(&fleet, args.now, false);
            println!(
                "checkin seq={} {}/{} {} {} tier={} gif={}B -> {}",
                seq,
                args.agent,
                args.lane,
                args.status,
                triage::header_label(&fleet, args.now),
                triage::tier(&fleet, args.now).name(),
                bytes,
                out.display()
            );
            Ok(())
        }
        Err(e) => {
            // Row is saved; render debt is recorded like checkin.sh.
            let debt = sibling(&args.file, ".render-spool");
            if let Ok(mut fh) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(&debt)
            {
                let _ = writeln!(fh, "{} {} {}", args.now, args.agent, args.lane);
            }
            Err(CliError::new(
                format!(
                    "row saved seq={}; render failed: {}; debt in {}; run render",
                    seq,
                    e.msg,
                    debt.display()
                ),
                4,
            ))
        }
    }
}

// ----------------------------------------------------------------- watch

struct WatchArgs {
    input: PathBuf,
    out: Option<PathBuf>,
    command_sh: Option<PathBuf>,
    from: String,
    interval_ms: u64,
    now: Option<i64>,
    once: bool,
    color: bool,
    render_gif: bool,
    frames: usize,
    width: Option<usize>,
    height: Option<usize>,
}

fn parse_watch_args(argv: &[String]) -> CliResult<Option<WatchArgs>> {
    let mut positional: Vec<String> = Vec::new();
    let mut args = WatchArgs {
        input: PathBuf::from("checkins.jsonl"),
        out: None,
        command_sh: None,
        from: std::env::var("FLEET_WATCH_FROM").unwrap_or_else(|_| "watch".to_string()),
        interval_ms: 250,
        now: None,
        once: false,
        color: std::env::var_os("NO_COLOR").is_none(),
        render_gif: true,
        frames: 10,
        width: None,
        height: None,
    };
    let mut i = 0;
    while i < argv.len() {
        let value = |i: &mut usize, flag: &str| -> CliResult<String> {
            *i += 1;
            argv.get(*i)
                .cloned()
                .ok_or_else(|| format!("{} needs a value", flag).into())
        };
        match argv[i].as_str() {
            "--out" => args.out = Some(PathBuf::from(value(&mut i, "--out")?)),
            "--command-sh" => args.command_sh = Some(PathBuf::from(value(&mut i, "--command-sh")?)),
            "--from" => args.from = value(&mut i, "--from")?,
            "--interval-ms" => {
                let v = value(&mut i, "--interval-ms")?;
                args.interval_ms = v
                    .parse::<u64>()
                    .ok()
                    .filter(|n| (50..=5000).contains(n))
                    .ok_or_else(|| format!("--interval-ms: bad value {:?} (50..=5000)", v))?;
            }
            "--now" => {
                let v = value(&mut i, "--now")?;
                args.now = Some(
                    v.parse::<i64>()
                        .map_err(|_| format!("--now: bad integer {:?}", v))?,
                );
            }
            "--frames" => args.frames = parse_frames(&value(&mut i, "--frames")?)?,
            "--width" => {
                let v = value(&mut i, "--width")?;
                args.width = Some(
                    v.parse::<usize>()
                        .ok()
                        .filter(|n| (40..=1000).contains(n))
                        .ok_or_else(|| format!("--width: bad value {:?}", v))?,
                );
            }
            "--height" => {
                let v = value(&mut i, "--height")?;
                args.height = Some(
                    v.parse::<usize>()
                        .ok()
                        .filter(|n| (10..=500).contains(n))
                        .ok_or_else(|| format!("--height: bad value {:?}", v))?,
                );
            }
            "--once" => args.once = true,
            "--no-color" => args.color = false,
            "--no-render" => args.render_gif = false,
            "--help" | "-h" => {
                println!("{}", USAGE);
                return Ok(None);
            }
            other if other.starts_with('-') && other.len() > 1 => {
                return Err(format!("unknown flag {:?}\n{}", other, USAGE).into());
            }
            other => positional.push(other.to_string()),
        }
        i += 1;
    }
    if positional.len() > 1 {
        return Err(format!("watch takes one checkins file\n{}", USAGE).into());
    }
    if let Some(input) = positional.first() {
        args.input = PathBuf::from(input);
    }
    checkin::validate_name(&args.from, "--from")?;
    Ok(Some(args))
}

/// Load the fleet for watch: a missing file is a watchable state
/// (empty fleet, red E1, keep polling for creation), not a fatal
/// error. Other read errors surface in the status line.
fn load_watch_fleet(input: &Path) -> (Fleet, Option<String>) {
    match std::fs::read_to_string(input) {
        Ok(text) => (parse_jsonl(&text), None),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => (
            parse_jsonl(""),
            Some(format!("waiting for {} to appear", input.display())),
        ),
        Err(e) => (
            parse_jsonl(""),
            Some(format!("cannot read {}: {}", input.display(), e)),
        ),
    }
}

fn run_command_sh(path: &Path, argv: &[String]) -> Result<String, String> {
    let output = std::process::Command::new(path)
        .args(argv)
        .output()
        .map_err(|e| format!("cannot run {}: {}", path.display(), e))?;
    let stdout = String::from_utf8_lossy(&output.stdout).into_owned();
    let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
    if output.status.success() {
        Ok(stdout)
    } else {
        let detail = stderr.trim().lines().next().unwrap_or("").to_string();
        Err(format!(
            "command.sh {} failed (exit {}): {}",
            argv.first().cloned().unwrap_or_default(),
            output.status.code().unwrap_or(-1),
            if detail.is_empty() {
                stdout.trim().lines().next().unwrap_or("").to_string()
            } else {
                detail
            }
        ))
    }
}

fn run_watch(args: WatchArgs) -> CliResult<()> {
    let out_path = if args.render_gif {
        Some(
            args.out
                .clone()
                .unwrap_or_else(|| sibling(&args.input, "fleet.gif")),
        )
    } else {
        None
    };
    let command_sh = args
        .command_sh
        .clone()
        .unwrap_or_else(|| sibling(&args.input, "command.sh"));
    let path_label = args.input.to_string_lossy().into_owned();
    let mut state = WatchState::default();
    let (mut fleet, load_note) = load_watch_fleet(&args.input);
    if let Some(note) = load_note {
        state.status = note;
    }
    let fixed_now = args.now;
    let clock = || fixed_now.unwrap_or_else(now_epoch);

    if args.once {
        let (rows, cols) = hook::terminal_size().unwrap_or((24, 80));
        let lines = state.render_frame(
            &fleet,
            clock(),
            args.width.unwrap_or(cols),
            args.height.unwrap_or(rows),
            false, // --once is plain text for scripts/logs
            &path_label,
        );
        for line in lines {
            println!("{}", line.trim_end());
        }
        return Ok(());
    }

    if !std::io::stdin().is_terminal() || !std::io::stdout().is_terminal() {
        return Err("watch needs a terminal (stdin+stdout tty); use --once for scripts".into());
    }
    // Poll tick = --interval-ms rounded up to stty deciseconds
    // (100ms floor: VTIME granularity).
    let saved_stty = hook::enter_raw_mode_polling((args.interval_ms + 99) / 100);
    if saved_stty.is_none() {
        return Err(
            "watch needs stty raw mode to poll keys+file; stty unavailable, use --once".into(),
        );
    }
    let stdout = std::io::stdout();
    let mut guard = match TerminalGuard::new(stdout.lock(), saved_stty.clone()) {
        Ok(guard) => guard,
        Err(e) => {
            if let Some(saved) = &saved_stty {
                hook::restore_stty(saved);
            }
            return Err(format!("terminal guard: {}", e).into());
        }
    };

    // Everything inside the guard returns errors as values; the
    // guard restores on drop (panic included) and explicitly below.
    let session = (|| -> CliResult<()> {
        let mut stamp: FileStamp = watch::stamp_of(&args.input);
        let mut assign_counter = 0u64;
        let mut last_drawn_second = i64::MIN;
        let mut last_size_check = Instant::now() - Duration::from_secs(2);
        let mut size = (24usize, 80usize);
        let mut dirty = true;

        // Freshness-guarded render (K2): watch holds no lock, so
        // renaming a GIF rendered from a stale snapshot could bury
        // a check-in that landed (and rendered) meanwhile.
        // render_fresh re-reads the input and only renames when it
        // still matches the rendered snapshot; adopt its fleet so
        // terminal and GIF describe the same input.
        let render_gif_now = |fleet: &mut Fleet, state: &mut WatchState| {
            if let Some(out) = &out_path {
                match checkin::render_fresh(&args.input, out, clock(), args.frames, false) {
                    Ok(rendered) => *fleet = rendered.fleet,
                    Err(e) => state.status = format!("render failed: {} (watching continues)", e),
                }
            }
        };
        render_gif_now(&mut fleet, &mut state);

        let mut stdin = std::io::stdin().lock();
        let mut buf = [0u8; 256];
        loop {
            if dirty {
                if last_size_check.elapsed() >= Duration::from_secs(1) {
                    if let Some(found) = hook::terminal_size() {
                        size = found;
                    }
                    last_size_check = Instant::now();
                }
                let (rows, cols) = (args.height.unwrap_or(size.0), args.width.unwrap_or(size.1));
                let lines =
                    state.render_frame(&fleet, clock(), cols, rows, args.color, &path_label);
                let writer = guard.writer();
                let _ = write!(writer, "\x1b[H");
                for (i, line) in lines.iter().enumerate() {
                    if i > 0 {
                        let _ = write!(writer, "\r\n");
                    }
                    let _ = write!(writer, "{}\x1b[K", line);
                }
                let _ = write!(writer, "\x1b[J");
                let _ = writer.flush();
                last_drawn_second = clock();
                dirty = false;
            }

            // VMIN=0/VTIME: Ok(0) is a timeout tick at the
            // --interval-ms cadence; stamp is compared each tick.
            let n = match stdin.read(&mut buf) {
                Ok(n) => n,
                Err(e) => return Err(format!("reading keys: {}", e).into()),
            };
            let actions: Vec<WatchAction> = if n > 0 {
                state.feed(&buf[..n], &fleet, clock())
            } else {
                state.flush_escape(&fleet, clock())
            };
            for action in actions {
                match action {
                    WatchAction::Quit => return Ok(()),
                    WatchAction::Redraw => dirty = true,
                    WatchAction::Refresh => {
                        let (fresh, note) = load_watch_fleet(&args.input);
                        fleet = fresh;
                        stamp = watch::stamp_of(&args.input);
                        if let Some(note) = note {
                            state.status = note;
                        }
                        render_gif_now(&mut fleet, &mut state);
                        dirty = true;
                    }
                    WatchAction::AckRequest { agent, lane } => {
                        if !is_executable(&command_sh) {
                            state.status =
                                format!("ack unavailable: {} not executable", command_sh.display());
                        } else {
                            state.status = "polling command.sh…".to_string();
                            match run_command_sh(&command_sh, &watch::poll_args(&agent, &lane)) {
                                Ok(text) => {
                                    let pending = watch::parse_poll(&text);
                                    state.offer_ack(&agent, &lane, pending);
                                }
                                Err(e) => state.status = e,
                            }
                        }
                        dirty = true;
                    }
                    WatchAction::AckConfirm {
                        agent,
                        lane,
                        pending,
                    } => {
                        match run_command_sh(&command_sh, &watch::ack_args(&pending, &agent, &lane))
                        {
                            Ok(_) => {
                                state.status =
                                    format!("acked seq {} for {}/{}", pending.seq, agent, lane)
                            }
                            Err(e) => state.status = e,
                        }
                        dirty = true;
                    }
                    WatchAction::AssignSubmit { agent, lane, note } => {
                        if !is_executable(&command_sh) {
                            state.status = format!(
                                "assign unavailable: {} not executable",
                                command_sh.display()
                            );
                        } else {
                            assign_counter += 1;
                            let id = watch::assign_id(std::process::id(), clock(), assign_counter);
                            match run_command_sh(
                                &command_sh,
                                &watch::assign_args(&args.from, &agent, &lane, &note, &id),
                            ) {
                                Ok(text) => {
                                    let seq = text
                                        .lines()
                                        .next()
                                        .and_then(|l| fleet_gif_core::ingest::int_field(l, "seq"))
                                        .map(|s| format!(" seq {}", s))
                                        .unwrap_or_default();
                                    state.status = format!(
                                        "assigned{} to {}/{} from {}",
                                        seq, agent, lane, args.from
                                    );
                                }
                                Err(e) => state.status = e,
                            }
                        }
                        dirty = true;
                    }
                    WatchAction::None => {}
                }
            }

            // File-change refresh: poll stamp every tick.
            let current = watch::stamp_of(&args.input);
            if current != stamp {
                stamp = current;
                let (fresh, note) = load_watch_fleet(&args.input);
                fleet = fresh;
                state.refreshes += 1;
                if let Some(note) = note {
                    state.status = note;
                } else if state.status.starts_with("waiting for") {
                    state.status = String::new();
                }
                render_gif_now(&mut fleet, &mut state);
                dirty = true;
            }
            // Clock tick: ages/stale crossings redraw once a second.
            if clock() != last_drawn_second {
                dirty = true;
            }
        }
    })();

    guard.restore();
    drop(guard);
    println!(
        "watch: {} refreshes={} ({} lanes, {})",
        path_label,
        state.refreshes,
        fleet.len(),
        triage::header_label(&fleet, clock())
    );
    session
}

// ------------------------------------------------------------------ main

fn run() -> CliResult<()> {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    match argv.first().map(|s| s.as_str()) {
        Some("render") => match parse_render_args(&argv[1..])? {
            Some(args) => run_render(args),
            None => Ok(()),
        },
        Some("checkin") => match parse_checkin_args(&argv[1..])? {
            Some(args) => run_checkin(args),
            None => Ok(()),
        },
        Some("watch") => match parse_watch_args(&argv[1..])? {
            Some(args) => run_watch(args),
            None => Ok(()),
        },
        // Hidden: append child under flock (see checkin module).
        Some("__checkin-append") => run_append_child(&argv[1..]),
        Some("--help") | Some("-h") | Some("help") => {
            println!("{}", USAGE);
            Ok(())
        }
        // Legacy positional render (also --demo/--keys forms). A
        // check-ins file literally named render/checkin/watch must
        // be passed as ./render etc. — subcommands win.
        _ => match parse_render_args(&argv)? {
            Some(args) => run_render(args),
            None => Ok(()),
        },
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("fleet-gif-core: {}", e.msg);
            ExitCode::from(e.code)
        }
    }
}
