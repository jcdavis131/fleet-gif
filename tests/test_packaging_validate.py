#!/usr/bin/env python3
"""packaging/validate.py tests: dry-run brew/crates validation.

The real repo must be BLOCKED-OWNER (exit 2, 0 defects) until the owner
tags/publishes — never READY while sha256 is a placeholder. Mutated
copies must produce DEFECT (exit 1): the validator has to be able to
fail, or its PASS means nothing. Nothing here publishes or networks.
"""
import json, os, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
metrics = []


def validate(root, *extra):
    o = subprocess.run([PY, os.path.join(ROOT, "packaging", "validate.py"),
                        "--root", root, "--json", *extra],
                       capture_output=True, text=True)
    return o.returncode, json.loads(o.stdout)


code, rep = validate(ROOT, "--version", "v0.5.0")
statuses = {(r["channel"], r["check"]): r["status"] for r in rep["results"]}
assert rep["verdict"] in ("BLOCKED-OWNER", "READY"), rep["verdict"]
assert not [r for r in rep["results"] if r["status"] == "DEFECT"], rep
if rep["verdict"] == "BLOCKED-OWNER":
    assert code == 2, code
    # placeholder sha must be the blocker, never a pass
    assert statuses[("brew", "sha256 filled (not placeholder)")] == \
        "BLOCKED-OWNER"
metrics.append(f"real repo: {rep['verdict']} exit={code}, 0 defects, "
               f"{sum(r['status'] == 'PASS' for r in rep['results'])} pass")

d = tempfile.mkdtemp(prefix="fleet-packaging-validate-", dir=ROOT)
try:
    def mutated(name, relpath, old, new):
        dst = os.path.join(d, name)
        for sub in ("rust", "packaging/homebrew"):
            os.makedirs(os.path.join(dst, sub), exist_ok=True)
        for rel in ("rust/Cargo.toml", "packaging/homebrew/fleet-gif.rb",
                    "install.sh", "README.md", "LICENSE"):
            shutil.copy(os.path.join(ROOT, rel), os.path.join(dst, rel))
        p = os.path.join(dst, relpath)
        s = open(p).read()
        assert old in s, (name, old)
        open(p, "w").write(s.replace(old, new, 1))
        return dst

    cases = [
        ("bad-keywords", "keywords", "rust/Cargo.toml",
         'keywords = ["agent", "fleet", "gif", "triage", "monitoring"]',
         'keywords = ["a", "b", "c", "d", "e", "f"]'),
        ("bad-category", "categories", "rust/Cargo.toml",
         '"command-line-utilities"', '"not-a-real-category"'),
        ("bad-license", "license SPDX", "rust/Cargo.toml",
         'license = "Apache-2.0"', 'license = "Proprietary"'),
        ("long-desc", "desc", "packaging/homebrew/fleet-gif.rb",
         'desc "Whole agent fleet in one GIF, in plain words; '
         'silence is a stall"',
         'desc "The whole agent fleet in one animated GIF in plain '
         'words that renders silence as a stall for everyone"'),
        ("runtime-drift", "runtime files", "packaging/homebrew/fleet-gif.rb",
         '"sync.py", ', ''),
    ]
    for name, expect, rel, old, new in cases:
        code, rep = validate(mutated(name, rel, old, new))
        defects = [r for r in rep["results"] if r["status"] == "DEFECT"]
        hit = [r for r in defects if expect in r["check"]]
        assert code == 1 and hit, (name, code, [r["check"] for r in defects])
        metrics.append(f"mutation {name}: DEFECT caught ({hit[0]['check']})")

    # owner doc carries the exact commands + irreversibility warning
    doc = open(os.path.join(ROOT, "packaging", "OWNER-ONE-TAP.md")).read()
    for needle in ("brew audit --strict --online", "cargo publish --dry-run",
                   "cargo login", "irreversible", "not published",
                   "validate.py"):
        assert needle in doc, needle
    metrics.append("owner doc: exact brew/crates commands + gates present")

    print("test_packaging_validate PASS (dry-run only; nothing published)")
    for m in metrics:
        print(" ", m)
finally:
    shutil.rmtree(d, ignore_errors=True)
