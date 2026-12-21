#!/usr/bin/env python3
"""Dry-run validation for the unpublished brew/crates channels.

Checks everything that can be checked WITHOUT the owner's accounts,
a Mac, or publishing anything:

  crates.io  rust/Cargo.toml metadata vs crates.io rules (name, semver,
             description, SPDX license, <=5 keywords <=20 chars,
             <=5 known categories, repository/homepage, readme +
             license-file exist, zero dependencies, rust-version),
             and `cargo package --list` when cargo is available.
  Homebrew   packaging/homebrew/fleet-gif.rb vs brew-audit basics
             (desc <=80 chars and not starting with an article,
             homepage, archive url, sha256 shape, license, depends_on,
             test block, runtime file list in sync with install.sh),
             and `ruby -c` when ruby is available.

Verdicts per check: PASS / DEFECT (fix in repo) / BLOCKED-OWNER (needs
the owner's tag, tarball sha256, accounts, or a Mac — see
packaging/OWNER-ONE-TAP.md) / SKIP (tool absent, labelled, never
counted as pass).

Exit: 0 = ready to publish, 2 = blocked on owner only, 1 = defects.
Nothing here publishes, uploads, tags, or touches the network
(cargo runs --offline; package --list only).
"""
import argparse, json, os, re, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# crates.io category slugs (subset; extend from crates.io/category_slugs)
CATEGORIES = {"command-line-utilities", "visualization",
              "multimedia::images", "multimedia", "development-tools",
              "data-structures", "encoding", "graphics", "wasm",
              "command-line-interface", "accessibility", "config",
              "date-and-time", "filesystem", "network-programming",
              "os", "parsing", "rendering", "text-processing"}
SPDX = {"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "ISC",
        "MPL-2.0", "Unlicense", "Zlib"}

results = []


def check(channel, name, ok, detail="", blocked=False, skip=False):
    status = "SKIP" if skip else "PASS" if ok else \
        "BLOCKED-OWNER" if blocked else "DEFECT"
    results.append({"channel": channel, "check": name,
                    "status": status, "detail": detail})
    return ok


def parse_cargo(path):
    try:
        import tomllib
        return tomllib.load(open(path, "rb"))
    except ModuleNotFoundError:  # python < 3.11: minimal fallback
        pkg, section = {}, None
        for line in open(path):
            line = line.strip()
            if line.startswith("["):
                section = line.strip("[]")
            elif section == "package" and "=" in line:
                k, v = (s.strip() for s in line.split("=", 1))
                pkg[k] = json.loads(v) if v.startswith(('"', "[")) else v
        return {"package": pkg, "dependencies": {}}


def validate_crates(root):
    toml_path = os.path.join(root, "rust", "Cargo.toml")
    data = parse_cargo(toml_path)
    p = data.get("package", {})
    name = p.get("name", "")
    check("crates", "name valid", bool(re.fullmatch(
        r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", name or "")), name)
    check("crates", "version semver", bool(re.fullmatch(
        r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?", p.get("version", ""))),
        p.get("version", ""))
    desc = p.get("description", "")
    check("crates", "description present <=1000 chars",
          0 < len(desc) <= 1000, f"{len(desc)} chars")
    check("crates", "license SPDX", p.get("license") in SPDX,
          p.get("license", ""))
    for field in ("repository", "homepage"):
        check("crates", f"{field} https",
              str(p.get(field, "")).startswith("https://"),
              p.get(field, ""))
    kw = p.get("keywords", [])
    check("crates", "keywords <=5, each <=20 chars, word chars",
          len(kw) <= 5 and all(re.fullmatch(r"[A-Za-z0-9_-]{1,20}", k)
                               for k in kw), ",".join(kw))
    cats = p.get("categories", [])
    check("crates", "categories <=5, known slugs",
          len(cats) <= 5 and all(c in CATEGORIES for c in cats),
          ",".join(cats))
    for field in ("readme", "license-file"):
        rel = p.get(field)
        ok = bool(rel) and os.path.exists(
            os.path.normpath(os.path.join(root, "rust", rel)))
        check("crates", f"{field} exists in tarball path", ok, rel or "")
    check("crates", "rust-version declared",
          bool(re.fullmatch(r"\d+\.\d+(\.\d+)?",
                            str(p.get("rust-version", "")))),
          str(p.get("rust-version", "")) +
          " (declared; MSRV build unverified, see CRATES-IO.md)")
    deps = data.get("dependencies", {})
    check("crates", "zero dependencies", not deps, str(list(deps)))
    cargo = shutil.which("cargo") or os.path.expanduser("~/.cargo/bin/cargo")
    if os.path.exists(cargo):
        o = subprocess.run([cargo, "package", "--list", "--offline",
                            "--allow-dirty"],
                           cwd=os.path.join(root, "rust"),
                           capture_output=True, text=True, timeout=120)
        files = o.stdout.splitlines()
        check("crates", "cargo package --list (offline dry-run)",
              o.returncode == 0 and "Cargo.toml" in files,
              f"{len(files)} files" if o.returncode == 0
              else o.stderr.strip()[:200])
        check("crates", "tarball carries test fixtures",
              "tests/fixtures/checkins.jsonl" in files and
              "tests/fixtures/demo.gif" in files,
              "fixtures in package list")
    else:
        check("crates", "cargo package --list", False,
              "cargo not found", skip=True)
    check("crates", "name availability + publish", False,
          "owner: confirm on crates.io, cargo login, publish "
          "(OWNER-ONE-TAP.md)", blocked=True)


def validate_brew(root, version):
    path = os.path.join(root, "packaging", "homebrew", "fleet-gif.rb")
    src = open(path).read()
    check("brew", "formula class FleetGif < Formula",
          "class FleetGif < Formula" in src)
    m = re.search(r'^\s*desc "([^"]+)"', src, re.M)
    desc = m.group(1) if m else ""
    check("brew", "desc <=80 chars, no leading article",
          0 < len(desc) <= 80 and
          not re.match(r"(?i)(a|an|the)\s", desc),
          f"{len(desc)} chars: {desc}")
    check("brew", "homepage https github",
          bool(re.search(r'homepage "https://github\.com/[^"]+"', src)))
    m = re.search(r'^\s*url "([^"]+)"', src, re.M)
    url = m.group(1) if m else ""
    tag = re.search(r"/refs/tags/(v[\d.]+)\.tar\.gz$", url)
    check("brew", "url is a GitHub tag archive", bool(tag), url)
    if version and tag:
        check("brew", "url tag matches release version",
              tag.group(1) == version, f"{tag.group(1)} vs {version}",
              blocked=True)
    m = re.search(r'^\s*sha256 "([0-9a-f]{64})"', src, re.M)
    sha = m.group(1) if m else ""
    check("brew", "sha256 filled (not placeholder)",
          bool(sha) and set(sha) != {"0"},
          "all-zero placeholder: owner fills after tagging "
          "(OWNER-ONE-TAP.md)" if set(sha) == {"0"} else sha[:12],
          blocked=True)
    check("brew", "license SPDX",
          bool(re.search(r'license "([^"]+)"', src)) and
          re.search(r'license "([^"]+)"', src).group(1) in SPDX)
    check("brew", "depends_on python + rust",
          'depends_on "python@' in src and 'depends_on "rust"' in src)
    check("brew", "test block present", "test do" in src)
    # runtime list sync with install.sh (the seeder must ship everything)
    install = open(os.path.join(root, "install.sh")).read()
    runtime = []
    for var in ("RUNTIME_FILES", "RUNTIME_DIRS"):
        m = re.search(var + r'="([^"]+)"', install, re.S)
        runtime += m.group(1).split() if m else []
    missing = [f for f in runtime if f'"{f}"' not in src]
    check("brew", "runtime files in sync with install.sh",
          bool(runtime) and not missing,
          f"{len(runtime)} entries" + (f"; missing {missing}" if missing
                                       else ""))
    ruby = shutil.which("ruby")
    if ruby:
        o = subprocess.run([ruby, "-c", path], capture_output=True,
                           text=True)
        check("brew", "ruby -c syntax", o.returncode == 0,
              o.stdout.strip() or o.stderr.strip()[:200])
    else:
        check("brew", "ruby -c syntax", False,
              "ruby not found on this host; owner runs brew audit/test "
              "on a Mac", skip=True)
    check("brew", "brew audit/test on a Mac", False,
          "owner: tap + audit --strict --online + install + test "
          "(OWNER-ONE-TAP.md)", blocked=True)
    if tag:
        o = subprocess.run(["git", "-C", root, "tag", "-l", tag.group(1)],
                           capture_output=True, text=True)
        check("brew", f"tag {tag.group(1)} exists locally",
              tag.group(1) in o.stdout.split(),
              "owner tags + pushes the release first", blocked=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--version", default=None,
                    help="expected release tag, e.g. v2.0.0")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    validate_crates(a.root)
    validate_brew(a.root, a.version)
    defects = [r for r in results if r["status"] == "DEFECT"]
    blocked = [r for r in results if r["status"] == "BLOCKED-OWNER"]
    verdict = "DEFECTS" if defects else \
        "BLOCKED-OWNER" if blocked else "READY"
    if a.json:
        print(json.dumps({"verdict": verdict, "results": results},
                         indent=2))
    else:
        for r in results:
            print(f"{r['status']:13} {r['channel']:6} {r['check']}"
                  + (f" — {r['detail']}" if r["detail"] else ""))
        print(f"\nverdict: {verdict} "
              f"({sum(r['status'] == 'PASS' for r in results)} pass, "
              f"{len(defects)} defects, {len(blocked)} blocked-owner, "
              f"{sum(r['status'] == 'SKIP' for r in results)} skip)")
        if blocked and not defects:
            print("next: packaging/OWNER-ONE-TAP.md (owner accounts/tag)")
    sys.exit(1 if defects else 2 if blocked else 0)


if __name__ == "__main__":
    main()
