# Homebrew formula TEMPLATE for fleet-gif — not yet published to any tap.
#
# Status: prep only. The url/sha256 below are placeholders for the v2.0.0
# tag tarball; fill them in after tagging (see packaging/README.md for the
# exact owner steps). This formula has NOT been run through
# `brew audit` / `brew test` on a Mac yet — do that before announcing it.
#
# Design note: fleet-gif keeps its state (checkins.jsonl, fleet.gif,
# micro-lanes.json) next to its scripts, by design. A Homebrew Cellar is
# the wrong home for mutable state, so this formula installs:
#   bin/fleet-gif       renderer (main.rs, zero crates; human-first, micro opt-in)
#   bin/fleet-gif-core  pure-Rust core (rust/, zero dependencies)
#   bin/fleet-gif-init  seeder: copies the runtime into a directory YOU
#                       own and runs ./install.sh there (flock shim on
#                       macOS, lane registry seed, smoke test)
#   share/fleet-gif/    the runtime files the seeder copies
# Your fleet then lives in your directory, never in the Cellar, and
# `brew upgrade` never touches your check-in history.

class FleetGif < Formula
  desc "Whole agent fleet in one GIF, in plain words; silence is a stall"
  homepage "https://github.com/jcdavis131/fleet-gif"
  # TODO(owner): point at the real v2.0.0 tag tarball and fill sha256 with
  #   curl -sL <url> | shasum -a 256
  url "https://github.com/jcdavis131/fleet-gif/archive/refs/tags/v2.0.0.tar.gz"
  sha256 "0000000000000000000000000000000000000000000000000000000000000000"
  license "Apache-2.0"
  head "https://github.com/jcdavis131/fleet-gif.git", branch: "main"

  # rust is a runtime dependency, not just build: update.sh rebuilds and
  # hash-verifies ./fleet-gif from main.rs on every compaction, and
  # checkin.sh rebuilds it if main.rs is newer. python3 runs the
  # check-in/micro/flowchart layer. Pillow (flowchart/board only) is NOT
  # a formula dependency: install.sh treats it as optional and warns;
  # users who want the board run `pip install 'Pillow>=10.1,<12'`.
  depends_on "python@3.12"
  depends_on "rust"

  def install
    # Grid renderer: single file, zero crates.
    system "rustc", "-O", "-o", "fleet-gif", "main.rs"
    bin.install "fleet-gif"

    # Pure-Rust core (lib + bin), zero dependencies.
    system "cargo", "install", "--locked", "--path", "rust",
           "--root", prefix
    # cargo also drops .crates.toml/.crates2.json in the prefix; Homebrew
    # does not want them.
    rm_f [prefix/".crates.toml", prefix/".crates2.json"]

    # Runtime tree for the seeder. Keep this list in sync with
    # RUNTIME_FILES + RUNTIME_DIRS in install.sh (guarded by
    # tests/test_integrations.py): sync/watch/integrations/action/
    # bench_stress and the Rust core source watch.sh builds from are
    # runtime, not repo-only extras. The release tarball carries no
    # rust/target (gitignored build output), so "rust" is source only.
    (share/"fleet-gif").install Dir[
      "main.rs", "checkin.sh", "cron-checkin.sh", "update.sh", "install.sh",
      "command.py", "command.sh", "micro.py", "codec.py",
      "flowchart.py", "arch_fleet.py", "theme.py", "bench_tokens.py",
      "bench_stress.py", "sync.py", "watch.sh", "doctor.py", "decision.py", "decision.sh", "hotspots.py",
      "bench_decision.py", "bench_formats.py", "action.yml",
      "micro-dict.json", "SKILL.md", "README.md", "LICENSE", "NOTICE",
      "examples", "docs", "integrations", "rust"
    ]

    (bin/"fleet-gif-init").write <<~SH
      #!/bin/sh
      # fleet-gif-init DIR — seed a fleet-gif home you own, then install.
      # Refuses to overwrite an existing checkins.jsonl/micro-lanes.json:
      # install.sh never overwrites fleet state, and neither do we.
      set -eu
      if [ $# -ne 1 ]; then
        echo "usage: fleet-gif-init DIR" >&2
        exit 2
      fi
      SRC="#{share}/fleet-gif"
      DST=$1
      mkdir -p "$DST"
      # Copy runtime files that are absent or identical; never clobber a
      # locally modified file silently.
      for f in "$SRC"/*; do
        base=$(basename "$f")
        if [ -d "$f" ] && [ -e "$DST/$base" ]; then
          # Existing tree (examples/, docs/, integrations/, rust/):
          # merge in files that are missing, never overwrite a file
          # that differs -- a re-seed must not clobber local edits,
          # and must not silently skip new runtime files either.
          find "$f" -type f | while IFS= read -r src_file; do
            rel=${src_file#"$SRC"/}
            if [ ! -e "$DST/$rel" ]; then
              mkdir -p "$(dirname "$DST/$rel")"
              cp "$src_file" "$DST/$rel"
            elif ! cmp -s "$src_file" "$DST/$rel"; then
              echo "keeping modified $DST/$rel (not overwritten)" >&2
            fi
          done
          continue
        fi
        if [ -e "$DST/$base" ] && ! cmp -s "$f" "$DST/$base" 2>/dev/null; then
          echo "refusing to overwrite modified $DST/$base" >&2
          echo "move it aside or pick another directory" >&2
          exit 1
        fi
        cp -R "$f" "$DST/$base"
      done
      # cp without -p (ownership preservation fails for non-root users
      # on some filesystems); restore exec bits explicitly.
      chmod +x "$DST"/checkin.sh "$DST"/update.sh "$DST"/install.sh \
               "$DST"/command.sh "$DST"/command.py "$DST"/micro.py \
               "$DST"/codec.py "$DST"/flowchart.py "$DST"/arch_fleet.py \
               "$DST"/bench_tokens.py "$DST"/bench_stress.py \
               "$DST"/sync.py "$DST"/watch.sh 2>/dev/null || true
      cd "$DST"
      exec ./install.sh
    SH
    chmod 0755, bin/"fleet-gif-init"
  end

  def caveats
    <<~EOS
      fleet-gif state lives in a directory you own, not in the Cellar.
      Seed one, then check in:

        fleet-gif-init ~/fleet
        cd ~/fleet && ./bin/fleet-checkin my-agent ingest working "reading index"
        # then look at fleet.gif — red header = act now

      (bin/fleet-checkin puts the macOS flock shim on PATH; on Linux
      ./checkin.sh works directly.)

      Optional, for the flowchart/board only:
        pip install 'Pillow>=10.1,<12'

      The renderers also work standalone:
        fleet-gif checkins.jsonl fleet.gif
        fleet-gif-core --demo fleet.gif
    EOS
  end

  test do
    # Synthetic example fleet only; never real state.
    system bin/"fleet-gif", share/"fleet-gif/examples/checkins.jsonl",
           testpath/"demo.gif", "1797523500"
    assert_equal "GIF89a", File.binread(testpath/"demo.gif", 6)

    system bin/"fleet-gif-core", "--demo", testpath/"core.gif"
    assert_equal "GIF89a", File.binread(testpath/"core.gif", 6)

    # Seeder end-to-end: seed, install (flock shim on macOS), check in.
    system bin/"fleet-gif-init", testpath/"fleet"
    assert_path_exists testpath/"fleet/micro-lanes.json"
    system testpath/"fleet/bin/fleet-checkin", "ci-agent", "ingest",
           "working", "brew test checkin"
    assert_equal "GIF89a", File.binread(testpath/"fleet/fleet.gif", 6)
  end
end
