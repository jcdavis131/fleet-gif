#!/bin/sh
# All tests. Grid test builds main.rs (rustc) unless FLEET_GIF_BIN set.
# Python tests need Pillow (flowchart/grid) only; micro/codec are stdlib.
set -e; cd "$(dirname "$0")/.."
export FLEET_LANES="$PWD/examples/micro-lanes.json"  # synthetic example registry
python3 tests/test_micro.py
python3 tests/test_codec.py
python3 tests/test_flowchart.py
python3 tests/test_grid.py
python3 tests/test_human_legibility.py
python3 tests/test_theme.py
python3 tests/test_panel.py
python3 tests/test_gate.py
python3 tests/test_command.py
python3 tests/test_mobile_a11y.py
python3 tests/test_scale_3sec.py
python3 tests/test_install.py
python3 tests/test_sync.py
python3 tests/test_integrations.py
python3 tests/test_stress.py
python3 tests/test_dogfood.py
python3 tests/test_cron_checkin.py
python3 tests/test_proxy_hardening.py
python3 tests/test_study_kit.py
python3 tests/test_packaging_validate.py
python3 tests/test_windows_parity.py
python3 tests/test_decision.py
python3 tests/test_decision_banner.py
python3 tests/test_bench_decision.py
python3 tests/test_hotspots.py
python3 tests/test_bench_formats.py
python3 tests/test_shine.py
python3 tests/test_v12.py
python3 tests/test_v2_decision.py
python3 tests/test_v2_hotspots.py
python3 tests/test_v2_visual.py
python3 tests/test_false_green.py
python3 tests/test_stale_boundaries.py
echo "ALL PASS"
