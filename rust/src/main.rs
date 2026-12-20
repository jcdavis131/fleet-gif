//! fleet-gif-core binary.
//!
//! Usage:
//!   fleet-gif-core [checkins.jsonl] [out.gif] [now_epoch]
//!                  [--frames N] [--demo]
//!                  [--keys] [--state FILE]
//!
//! `--keys` is the opt-in keyboard hook: it reads j/k/Enter/t/v/p/r/q
//! (and Ctrl-C) from this process's stdin only (see `hook` module docs
//! for why there is no global hook). `--state FILE` restores/saves the
//! hook UI state across sessions.
//!
//! Exit discipline: this binary never exits the process abruptly. Every
//! error path returns through `run`, so a live `TerminalGuard` is
//! always restored (cursor, screen, saved `stty` mode) before the
//! process reports failure — a failed refresh or write mid-session
//! must not strand the user's terminal in raw mode.

use fleet_gif_core::hook::{self, Action, HookState, TerminalGuard};
use fleet_gif_core::ingest::parse_jsonl;
use fleet_gif_core::layout::Mode;
use fleet_gif_core::model::{Fleet, Lane, Status};
use fleet_gif_core::renderer::{
    display_lanes, render_gif, RenderOpts, MAX_DISPLAY_LANES, MAX_FRAMES,
};
use fleet_gif_core::triage;
use std::io::{IsTerminal, Read, Write};
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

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

struct Args {
    input: String,
    output: String,
    now: i64,
    frames: usize,
    demo: bool,
    keys: bool,
    state_file: Option<String>,
}

const USAGE: &str = "fleet-gif-core [checkins.jsonl] [out.gif] [now_epoch] \
     [--frames N] [--demo] [--keys] [--state FILE]\n\
     keys (opt-in, stdin only): j/k move, Enter expand, \
     t triage-only, v view, p pause, r refresh, q/Ctrl-C quit";

/// Parse argv strictly: unknown flags, missing flag values, bad
/// numbers, and excess positionals are loud errors, never silently
/// reinterpreted as filenames or defaults.
fn parse_args() -> Result<Option<Args>, String> {
    let argv: Vec<String> = std::env::args().skip(1).collect();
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
                frames = v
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
                return Err(format!("unknown flag {:?}\n{}", other, USAGE));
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
        ));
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
    let now = match now_arg {
        Some(s) => s
            .parse::<i64>()
            .map_err(|_| format!("now_epoch: bad integer {:?}", s))?,
        None => SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0),
    };
    Ok(Some(Args {
        input,
        output,
        now,
        frames,
        demo,
        keys,
        state_file,
    }))
}

fn load_fleet(args: &Args) -> Result<Fleet, String> {
    if args.demo {
        return Ok(demo_fleet(args.now));
    }
    let text = std::fs::read_to_string(&args.input)
        .map_err(|e| format!("cannot read {}: {}", args.input, e))?;
    Ok(parse_jsonl(&text))
}

/// Loud, on stderr, whenever the picture is not the whole trustworthy
/// story: empty/garbage/future data, or lanes folded past the cap.
fn warn_fleet(args: &Args, fleet: &Fleet, state: &HookState) {
    if fleet.is_empty() {
        eprintln!(
            "fleet-gif-core: warning: no lanes (empty or all-malformed check-ins); rendering red E{}",
            triage::error_count(fleet, args.now)
        );
    } else if triage::error_count(fleet, args.now) > 0 {
        eprintln!(
            "fleet-gif-core: warning: {} ingest/future error(s); header E{} and red tier",
            triage::error_count(fleet, args.now),
            triage::error_count(fleet, args.now)
        );
    }
    let folded = display_lanes(fleet, args.now, state.triage_only).folded;
    if folded > 0 {
        eprintln!(
            "fleet-gif-core: warning: {} lanes exceeds display cap {}; {} folded into summary cells (header counts exact)",
            fleet.len(),
            MAX_DISPLAY_LANES,
            folded
        );
    }
}

fn write_gif(args: &Args, fleet: &Fleet, state: &HookState) -> Result<usize, String> {
    let opts = RenderOpts {
        frame: 0,
        selected: if args.keys { Some(state.cursor) } else { None },
        expanded: state.expanded,
        forced_mode: state.view,
        triage_only: state.triage_only,
        folded: 0,
    };
    let frames = if state.paused { 1 } else { args.frames };
    let gif = render_gif(fleet, args.now, &opts, frames);
    std::fs::write(&args.output, &gif)
        .map_err(|e| format!("cannot write {}: {}", args.output, e))?;
    Ok(gif.len())
}

fn status_line(args: &Args, fleet: &Fleet, state: &HookState, bytes: usize) -> String {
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

fn display_count(args: &Args, fleet: &Fleet, state: &HookState) -> usize {
    display_lanes(fleet, args.now, state.triage_only)
        .lanes
        .len()
}

fn run() -> Result<(), String> {
    let args = match parse_args()? {
        Some(args) => args,
        None => return Ok(()), // --help already printed
    };
    let mut fleet = load_fleet(&args)?;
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
    state.clamp_cursor(display_count(&args, &fleet, &state));
    warn_fleet(&args, &fleet, &state);

    if !args.keys {
        let bytes = write_gif(&args, &fleet, &state)?;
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
    let mut guard = TerminalGuard::new(stdout.lock(), saved_stty)
        .map_err(|e| format!("terminal guard: {}", e))?;

    // Everything inside the guard returns errors as values; the guard
    // is restored below before any error is reported or propagated.
    let session = (|| -> Result<(), String> {
        let bytes = write_gif(&args, &fleet, &state)?;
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
                Err(e) => return Err(format!("reading keys: {}", e)),
                Ok(n) => {
                    let mut dirty = false;
                    for key in hook::parse_keys(&buf[..n]) {
                        let count = display_count(&args, &fleet, &state);
                        match state.apply(key, count) {
                            Action::Quit => break,
                            Action::Refresh => {
                                fleet = load_fleet(&args)?;
                                state.clamp_cursor(display_count(&args, &fleet, &state));
                                dirty = true;
                            }
                            Action::Redraw => dirty = true,
                            Action::None => {}
                        }
                    }
                    if dirty {
                        // Render before honouring quit: keys arriving in
                        // one chunk (j, Enter, q) must still land their
                        // final state.
                        state.clamp_cursor(display_count(&args, &fleet, &state));
                        let bytes = write_gif(&args, &fleet, &state)?;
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

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("fleet-gif-core: {}", e);
            ExitCode::from(2)
        }
    }
}
