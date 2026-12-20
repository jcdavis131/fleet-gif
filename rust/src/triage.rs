//! Triage: urgency ranking, exact header counts, header tiers.
//!
//! The header answers, in order: who needs me (`!n`), what's failed or
//! blocked (`Fn Bn`), what's moving (`Wn`), what's done (`Dn`), what's
//! stale (`Sn`), plus errors (`En`: malformed ingest lines *and*
//! future-dated lanes) and a `HHMMZ` freshness stamp.
//! Tier colors: red = a human is needed, a lane failed, the fleet is
//! empty, or the data itself is bad (ingest errors / future stamps) —
//! garbage never renders as a calm yellow/green; yellow = blocked or
//! stalled; green = all clear with trustworthy data.

use crate::model::{Fleet, Lane, Status};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counts {
    pub needs_human: usize,
    pub failed: usize,
    pub blocked: usize,
    pub working: usize,
    pub done: usize,
    pub stale: usize,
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

pub fn tier(fleet: &Fleet, now: i64) -> Tier {
    let k = counts(fleet, now);
    // Empty, garbage, and future-dated data are red, not calm: there
    // is no trustworthy "all clear" to report.
    if fleet.is_empty()
        || k.needs_human > 0
        || k.failed > 0
        || k.future > 0
        || fleet.ingest_errors > 0
    {
        Tier::Alert
    } else if k.blocked > 0 || k.stale > 0 {
        Tier::Warn
    } else {
        Tier::Ok
    }
}

/// Total header error count: malformed ingest lines plus future-dated
/// lanes (both are "the data is lying", shown as one exact `En`).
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
        Status::Working => 4,
        Status::Done => 5,
    }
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

/// Exact-count header label, e.g. `!1 F1 B1 W3 D2`. Counts are never
/// abbreviated (`D1234`, never `D1K`) and never clipped — geometry
/// widens to fit this string. Main four always show (including zeros);
/// `F`/`S`/`E` appear when present.
pub fn header_label(fleet: &Fleet, now: i64) -> String {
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
    let errors = error_count(fleet, now);
    if errors > 0 {
        parts.push(format!("E{}", errors));
    }
    parts.join(" ")
}

/// `HHMMZ` UTC freshness stamp from epoch seconds.
pub fn stamp_hhmmz(now: i64) -> String {
    let day = now.rem_euclid(86_400);
    format!("{:02}{:02}Z", day / 3600, (day % 3600) / 60)
}

/// Triage signature: counts + tier. When this changes, frame 0 must be
/// re-rendered (compaction); when it does not, delta frames suffice.
pub fn triage_sig(fleet: &Fleet, now: i64) -> String {
    format!("{}|{}", header_label(fleet, now), tier(fleet, now).name())
}
