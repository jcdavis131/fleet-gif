//! Triage: urgency ranking, exact header counts, header tiers.
//!
//! Human-first by default: the header speaks plain words —
//! `NEEDS YOU 1 FAILED 1 BLOCKED 1 WORKING 3 DONE 2` (plus `STALE n`
//! / `ERRORS n` when present) — never the cryptic `!1 F1 B1 W3 D2`
//! codes. The old micro label survives only as an explicit opt-in
//! ([`micro_header_label`], selected by the renderer's
//! `FLEET_GIF_MICRO=1` env var) for agent-to-agent surfaces; it is
//! also the machine signature ([`triage_sig`]), which no human reads.
//! Exceptions are named, not just counted: [`exceptions_summary`]
//! lists the actual lane names that need attention.
//! Tier colors: red = a human is needed, a lane failed, the fleet is
//! empty, the data itself is bad (ingest errors / future stamps), or
//! the whole fleet has been silent >60m — garbage and silence never
//! render as a calm yellow/green; yellow = blocked, stalled, or the
//! fleet silent >15m; green = all clear with trustworthy, fresh data.
//! The fleet-silence rules are grid parity (`main.rs` header_state,
//! flowchart.py/arch_fleet.py agree): a done-only fleet last heard
//! from two hours ago is stale news, not an all-clear.

use crate::model::{Fleet, Lane, Status};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counts {
    pub needs_human: usize,
    pub failed: usize,
    pub blocked: usize,
    pub working: usize,
    pub done: usize,
    pub stale: usize,
    pub expired: usize,
    /// Lanes stamped beyond the future clock-skew allowance.
    pub future: usize,
}

pub fn counts(fleet: &Fleet, now: i64) -> Counts {
    let mut k = Counts::default();
    for lane in &fleet.lanes {
        if lane.is_future(now) {
            k.future += 1;
        }
        match lane.status {
            Status::NeedsHuman => k.needs_human += 1,
            // Unknown fails visible, counted with failed.
            Status::Failed | Status::Unknown => k.failed += 1,
            Status::Blocked => k.blocked += 1,
            Status::Working => {
                k.working += 1;
                if lane.is_stale(now) {
                    k.stale += 1;
                }
            }
            Status::Expired => k.expired += 1,
            Status::Done => k.done += 1,
        }
    }
    k
}

/// Header tier. Ordered so `max` is the most urgent.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Tier {
    Ok,
    Warn,
    Alert,
}

impl Tier {
    pub fn name(self) -> &'static str {
        match self {
            Tier::Ok => "ok",
            Tier::Warn => "warn",
            Tier::Alert => "alert",
        }
    }
}

/// Newest check-in stamp in the fleet, if any lane exists.
pub fn newest_ts(fleet: &Fleet) -> Option<i64> {
    fleet.lanes.iter().map(|l| l.ts).max()
}

pub fn tier(fleet: &Fleet, now: i64) -> Tier {
    let k = counts(fleet, now);
    // Fleet silence (grid parity): newest check-in age drives the
    // tier even when every lane is done — old news is not all-clear.
    let silence = newest_ts(fleet).map(|newest| now.saturating_sub(newest));
    // Empty, garbage, future-dated, and long-silent data are red, not
    // calm: there is no trustworthy "all clear" to report.
    if fleet.is_empty()
        || k.needs_human > 0
        || k.failed > 0
        || k.future > 0
        || fleet.ingest_errors > 0
        || silence.is_some_and(|age| age > crate::model::HARD_STALE_AFTER_SECS)
    {
        Tier::Alert
    } else if k.blocked > 0
        || k.expired > 0
        || k.stale > 0
        || silence.is_some_and(|age| age > crate::model::STALE_AFTER_SECS)
    {
        Tier::Warn
    } else {
        Tier::Ok
    }
}

/// Total header error count: malformed ingest lines plus future-dated
/// lanes (both are "the data is lying", shown as one exact count).
pub fn error_count(fleet: &Fleet, now: i64) -> usize {
    fleet.ingest_errors + counts(fleet, now).future
}

/// Urgency rank: needs-human, failed/unknown/future-dated, blocked,
/// stale working, fresh working, done. Completions never bury
/// exceptions, and a future stamp never masquerades as fresh work.
pub fn rank(lane: &Lane, now: i64) -> u8 {
    if lane.is_future(now) && lane.status != Status::NeedsHuman {
        return 1;
    }
    match lane.status {
        Status::NeedsHuman => 0,
        Status::Failed | Status::Unknown => 1,
        Status::Blocked => 2,
        Status::Working if lane.is_stale(now) => 3,
        Status::Expired => 4,
        Status::Working => 5,
        Status::Done => 6,
    }
}

/// Exception = needs a human, failed/unknown/future, blocked, or
/// stale working (rank <= 3). The watch TUI's j/k focus and the
/// triage-only filter both walk exactly this set.
pub fn is_exception(lane: &Lane, now: i64) -> bool {
    rank(lane, now) <= 4
}

/// Lanes in display order: urgency band, then identity (agent, lane)
/// inside the band so a check-in never moves its own cell.
pub fn sorted_lanes(fleet: &Fleet, now: i64) -> Vec<&Lane> {
    let mut v: Vec<&Lane> = fleet.lanes.iter().collect();
    v.sort_by(|a, b| {
        rank(a, now)
            .cmp(&rank(b, now))
            .then_with(|| a.agent.cmp(&b.agent))
            .then_with(|| a.lane.cmp(&b.lane))
    });
    v
}

/// The plain-word status a human reads on a cell / in a list.
/// Future-dated and unknown lanes read FAILED (fail visible, counted
/// with failed); stale working reads STALE, never WORKING.
pub fn status_word(lane: &Lane, now: i64) -> &'static str {
    if lane.is_future(now) {
        return "FAILED";
    }
    match lane.status {
        Status::NeedsHuman => "NEEDS YOU",
        Status::Failed | Status::Unknown => "FAILED",
        Status::Blocked => "BLOCKED",
        Status::Working if lane.is_stale(now) => "STALE",
        Status::Expired => "EXPIRED",
        Status::Working => "WORKING",
        Status::Done => "DONE",
    }
}

/// Human display counts: each lane counted exactly once, in the
/// category its status word names — stale working counts as STALE
/// (not also WORKING), future-dated/unknown as FAILED. `future`
/// still reports how many of the FAILED are future stamps, and
/// ingest errors are reported separately by callers, so the legend
/// partitions the fleet and a human can add it up. (Micro counts
/// keep the old overlapping W/S semantics; see [`counts`].)
pub fn display_counts(fleet: &Fleet, now: i64) -> Counts {
    let mut k = Counts::default();
    for lane in &fleet.lanes {
        if lane.is_future(now) {
            k.future += 1;
        }
        match status_word(lane, now) {
            "NEEDS YOU" => k.needs_human += 1,
            "FAILED" => k.failed += 1,
            "BLOCKED" => k.blocked += 1,
            "STALE" => k.stale += 1,
            "EXPIRED" => k.expired += 1,
            "WORKING" => k.working += 1,
            _ => k.done += 1,
        }
    }
    k
}

/// Exact-count header label in plain words, e.g.
/// `NEEDS YOU 1 FAILED 1 BLOCKED 1 WORKING 3 DONE 2`. Counts are
/// never abbreviated (`DONE 1234`, never `DONE 1K`) and never
/// clipped — geometry widens to fit. Needs-you/blocked/working/done
/// always show (including zeros, so "nothing needs you" is stated,
/// not implied by absence); `FAILED`/`STALE`/`ERRORS` appear when
/// present.
pub fn header_label(fleet: &Fleet, now: i64) -> String {
    header_label_for(fleet, now, false)
}

/// Header label in the requested dialect: human words by default,
/// micro codes only when `micro` is explicitly opted into.
pub fn header_label_for(fleet: &Fleet, now: i64, micro: bool) -> String {
    if micro {
        return micro_header_label(fleet, now);
    }
    let k = display_counts(fleet, now);
    let mut parts: Vec<String> = vec![format!("NEEDS YOU {}", k.needs_human)];
    if k.failed > 0 {
        parts.push(format!("FAILED {}", k.failed));
    }
    parts.push(format!("BLOCKED {}", k.blocked));
    parts.push(format!("WORKING {}", k.working));
    parts.push(format!("DONE {}", k.done));
    if k.stale > 0 {
        parts.push(format!("STALE {}", k.stale));
    }
    if k.expired > 0 {
        parts.push(format!("EXPIRED {}", k.expired));
    }
    // Ingest errors only: future stamps already counted as FAILED.
    if fleet.ingest_errors > 0 {
        parts.push(format!("ERRORS {}", fleet.ingest_errors));
    }
    parts.join(" ")
}

/// The old cryptic label (`!1 F1 B1 W3 D2`), kept only for explicit
/// micro opt-in (`FLEET_GIF_MICRO=1`) and the machine triage
/// signature. Never the human default.
pub fn micro_header_label(fleet: &Fleet, now: i64) -> String {
    let k = counts(fleet, now);
    let mut parts: Vec<String> = vec![format!("!{}", k.needs_human)];
    if k.failed > 0 {
        parts.push(format!("F{}", k.failed));
    }
    parts.push(format!("B{}", k.blocked));
    parts.push(format!("W{}", k.working));
    parts.push(format!("D{}", k.done));
    if k.stale > 0 {
        parts.push(format!("S{}", k.stale));
    }
    if k.expired > 0 {
        parts.push(format!("X{}", k.expired));
    }
    let errors = error_count(fleet, now);
    if errors > 0 {
        parts.push(format!("E{}", errors));
    }
    parts.join(" ")
}

/// One-line plain-word verdict for the big header type: the single
/// most urgent fact, e.g. `1 NEEDS YOU`, `2 BLOCKED`, `ALL CLEAR`.
/// Silence is named too — old news never reads as an all-clear.
pub fn verdict(fleet: &Fleet, now: i64) -> String {
    if fleet.is_empty() {
        return "NO LANES YET".to_string();
    }
    let k = display_counts(fleet, now);
    let errors = fleet.ingest_errors;
    if k.needs_human > 0 {
        format!("{} NEEDS YOU", k.needs_human)
    } else if k.failed > 0 {
        format!("{} FAILED", k.failed)
    } else if errors > 0 {
        format!("{} DATA ERRORS", errors)
    } else if k.blocked > 0 {
        format!("{} BLOCKED", k.blocked)
    } else if k.stale > 0 {
        format!("{} STALE", k.stale)
    } else if k.expired > 0 {
        format!("{} EXPIRED", k.expired)
    } else if newest_ts(fleet)
        .is_some_and(|newest| now.saturating_sub(newest) > crate::model::STALE_AFTER_SECS)
    {
        "STALE NEWS".to_string()
    } else {
        "ALL CLEAR".to_string()
    }
}

/// Exception lanes (rank <= 3) in display order: the lanes a human
/// may need to act on, named rather than merely counted.
pub fn exceptions(fleet: &Fleet, now: i64) -> Vec<&Lane> {
    sorted_lanes(fleet, now)
        .into_iter()
        .filter(|l| is_exception(l, now))
        .collect()
}

/// Names per exception group shown before `+N more` takes over.
/// Header counts stay exact regardless; this only bounds the
/// named list so one huge fleet cannot widen the canvas without
/// limit (the exception cells themselves still show individually
/// up to the display cap).
pub const MAX_NAMED_PER_GROUP: usize = 6;

/// `NEEDS YOU: publish  FAILED: predict  BLOCKED: fanout` — every
/// exception group with its lane names, in urgency order. Empty
/// string when there are no exceptions (callers state the clear
/// case in their own words).
pub fn exceptions_summary(fleet: &Fleet, now: i64) -> String {
    let mut groups: Vec<(&'static str, Vec<&str>)> = Vec::new();
    for lane in exceptions(fleet, now) {
        let word = status_word(lane, now);
        match groups.iter_mut().find(|g| g.0 == word) {
            Some(g) => g.1.push(lane.lane.as_str()),
            None => groups.push((word, vec![lane.lane.as_str()])),
        }
    }
    groups
        .iter()
        .map(|(word, names)| {
            let shown = &names[..names.len().min(MAX_NAMED_PER_GROUP)];
            let mut s = format!("{}: {}", word, shown.join(", "));
            if names.len() > shown.len() {
                s.push_str(&format!(", +{} more", names.len() - shown.len()));
            }
            s
        })
        .collect::<Vec<_>>()
        .join("  ")
}

/// Legend entries for the on-canvas color key: every status word
/// with its exact count, in urgency order, zeros included so the
/// key explains every color a cell can wear. `ERRORS` joins only
/// when present (it shares the failed color). The renderer pairs
/// each word with its color chip; the words here are the same
/// plain words [`header_label`] uses, so legend and counts agree
/// by construction.
pub fn legend_entries(fleet: &Fleet, now: i64) -> Vec<(&'static str, usize)> {
    let k = display_counts(fleet, now);
    let mut entries = vec![
        ("NEEDS YOU", k.needs_human),
        ("FAILED", k.failed),
        ("BLOCKED", k.blocked),
        ("WORKING", k.working),
        ("DONE", k.done),
        ("STALE", k.stale),
        ("EXPIRED", k.expired),
    ];
    if fleet.ingest_errors > 0 {
        entries.push(("ERRORS", fleet.ingest_errors));
    }
    entries
}

/// `HHMMZ` UTC freshness stamp from epoch seconds (micro dialect).
pub fn stamp_hhmmz(now: i64) -> String {
    let day = now.rem_euclid(86_400);
    format!("{:02}{:02}Z", day / 3600, (day % 3600) / 60)
}

/// Plain freshness stamp for humans: `14:32 UTC`.
pub fn stamp_hhmm_utc(now: i64) -> String {
    let day = now.rem_euclid(86_400);
    format!("{:02}:{:02} UTC", day / 3600, (day % 3600) / 60)
}

/// Triage signature: counts + tier. When this changes, frame 0 must be
/// re-rendered (compaction); when it does not, delta frames suffice.
/// Machine-read only, so it keeps the compact micro form — the
/// human label is for eyes, this is for change detection.
pub fn triage_sig(fleet: &Fleet, now: i64) -> String {
    format!(
        "{}|{}",
        micro_header_label(fleet, now),
        tier(fleet, now).name()
    )
}
