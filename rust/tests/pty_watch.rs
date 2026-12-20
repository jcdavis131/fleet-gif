//! PTY end-to-end test for the `watch` TUI: runs
//! `tests/pty_watch.py` against the real binary on a
//! pseudo-terminal (triage header, j exception focus, poll-mtime
//! refresh, confirm-gated ack/assign via a fake command.sh, q
//! quit, terminal restore). Unit tests cannot prove tty behaviour;
//! this can.
//!
//! Unix-only. Skips with a loud note when python3/pty is
//! unavailable (the script itself fails hard on any behavioural
//! regression).

#![cfg(unix)]

use std::process::Command;

#[test]
fn pty_watch_triage_refresh_ack_assign_restore() {
    let script = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/pty_watch.py");
    let bin = env!("CARGO_BIN_EXE_fleet-gif-core");
    let work = std::env::temp_dir().join(format!("fleet-gif-pty-watch-{}", std::process::id()));
    let out = Command::new("python3")
        .args([script, bin])
        .arg(&work)
        .output();
    let out = match out {
        Ok(out) => out,
        Err(e) => {
            eprintln!("SKIP pty_watch: python3 unavailable ({})", e);
            return;
        }
    };
    let stdout = String::from_utf8_lossy(&out.stdout);
    let stderr = String::from_utf8_lossy(&out.stderr);
    if stderr.contains("ModuleNotFoundError") && stderr.contains("pty") {
        eprintln!("SKIP pty_watch: python pty module unavailable");
        return;
    }
    assert!(
        out.status.success() && stdout.contains("PASS pty_watch"),
        "pty_watch.py failed\nstdout: {}\nstderr: {}",
        stdout,
        stderr
    );
    let _ = std::fs::remove_dir_all(&work);
}
