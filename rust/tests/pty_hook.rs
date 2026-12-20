//! PTY end-to-end test for the `--keys` hook: runs
//! `tests/pty_hook.py` against the real binary on a pseudo-terminal
//! (raw-mode entry via `stty` on inherited stdin, `j` move, Ctrl-C
//! quit, terminal restore, state round-trip). Unit tests cannot prove
//! the tty behaviour; this can.
//!
//! Unix-only. Skips with a loud note when python3/pty is unavailable
//! (the script itself fails hard on any behavioural regression).

#![cfg(unix)]

use std::process::Command;

#[test]
fn pty_hook_raw_ctrl_c_and_restore() {
    let script = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/pty_hook.py");
    let bin = env!("CARGO_BIN_EXE_fleet-gif-core");
    let work = std::env::temp_dir().join(format!("fleet-gif-pty-{}", std::process::id()));
    let out = Command::new("python3")
        .args([script, bin])
        .arg(&work)
        .output();
    let out = match out {
        Ok(out) => out,
        Err(e) => {
            eprintln!("SKIP pty_hook: python3 unavailable ({})", e);
            return;
        }
    };
    let stdout = String::from_utf8_lossy(&out.stdout);
    let stderr = String::from_utf8_lossy(&out.stderr);
    if stderr.contains("ModuleNotFoundError") && stderr.contains("pty") {
        eprintln!("SKIP pty_hook: python pty module unavailable");
        return;
    }
    assert!(
        out.status.success() && stdout.contains("PASS pty_hook"),
        "pty_hook.py failed\nstdout: {}\nstderr: {}",
        stdout,
        stderr
    );
    let _ = std::fs::remove_dir_all(&work);
}
