//! Lane model: one agent lane, its status, and staleness derivation.

/// Seconds of silence after which a `working` lane renders stale (yellow S).
pub const STALE_AFTER_SECS: i64 = 900;
/// Seconds of silence after which a `working` lane renders hard-stale.
pub const HARD_STALE_AFTER_SECS: i64 = 3600;
/// Clock-skew allowance: a check-in stamped this far ahead of `now` is
/// still treated as fresh. Beyond it the timestamp is corrupt (wrong
/// clock or wrong unit) and the lane fails visible instead of staying
/// "fresh" until the future arrives.
pub const FUTURE_SKEW_SECS: i64 = 300;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Status {
    Working,
    Done,
    Blocked,
    NeedsHuman,
    Failed,
    /// Heartbeat ended past expiry threshold (expire.py). Not done.
    Expired,
    /// Unrecognised status string. Fail-visible: triage counts it as failed
    /// and the renderer draws `?`, never silently as progress.
    Unknown,
}

impl Status {
    pub fn parse(s: &str) -> Status {
        match s {
            "working" => Status::Working,
            "done" => Status::Done,
            "blocked" => Status::Blocked,
            "needs_human" | "needs-human" => Status::NeedsHuman,
            "failed" => Status::Failed,
            "expired" => Status::Expired,
            _ => Status::Unknown,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Status::Working => "working",
            Status::Done => "done",
            Status::Blocked => "blocked",
            Status::NeedsHuman => "needs_human",
            Status::Failed => "failed",
            Status::Expired => "expired",
            Status::Unknown => "unknown",
        }
    }

    /// Single-letter glyph shown in cells (stale working overrides to `S`
    /// in the renderer, see [`Lane::glyph`]).
    pub fn glyph(self) -> char {
        match self {
            Status::Working => 'W',
            Status::Done => 'D',
            Status::Blocked => 'B',
            Status::NeedsHuman => '!',
            Status::Failed => 'F',
            Status::Expired => 'X',
            Status::Unknown => '?',
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lane {
    pub agent: String,
    pub lane: String,
    pub status: Status,
    pub note: String,
    /// Check-in time, epoch seconds.
    pub ts: i64,
    /// File `seq` when the row carried one (checkin.sh / `checkin`
    /// subcommand assign a monotonic seq under lock); 0 = legacy row
    /// with no seq. When either row for a lane has `seq > 0`, seq is
    /// the latest-wins authority (grid parity): a replayed older row
    /// never resurrects a lane, whatever its `ts` claims.
    pub seq: u64,
    /// Ingest order (line number); breaks `ts` ties for legacy rows.
    pub ord: u64,
}

impl Lane {
    pub fn new(agent: &str, lane: &str, status: Status, note: &str, ts: i64) -> Lane {
        Lane {
            agent: agent.to_string(),
            lane: lane.to_string(),
            status,
            note: note.to_string(),
            ts,
            seq: 0,
            ord: 0,
        }
    }

    pub fn age_secs(&self, now: i64) -> i64 {
        now.saturating_sub(self.ts)
    }

    /// Timestamped beyond the clock-skew allowance: corrupt data, not
    /// freshness. Triage ranks it with failures, counts it in header
    /// `En`, and the renderer paints it failed with a `?` glyph.
    pub fn is_future(&self, now: i64) -> bool {
        self.ts > now.saturating_add(FUTURE_SKEW_SECS)
    }

    /// Working but silent too long. Silence is a stall, never progress.
    pub fn is_stale(&self, now: i64) -> bool {
        self.status == Status::Working && self.age_secs(now) > STALE_AFTER_SECS
    }

    pub fn is_hard_stale(&self, now: i64) -> bool {
        self.status == Status::Working && self.age_secs(now) > HARD_STALE_AFTER_SECS
    }

    pub fn glyph(&self, now: i64) -> char {
        if self.is_future(now) {
            '?'
        } else if self.is_stale(now) {
            'S'
        } else {
            self.status.glyph()
        }
    }
}

/// The current fleet: latest check-in per (agent, lane).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Fleet {
    pub lanes: Vec<Lane>,
    /// Malformed ingest lines skipped (surfaced in the header as `En`).
    pub ingest_errors: usize,
}

impl Fleet {
    pub fn new(lanes: Vec<Lane>) -> Fleet {
        Fleet {
            lanes,
            ingest_errors: 0,
        }
    }

    pub fn len(&self) -> usize {
        self.lanes.len()
    }

    pub fn is_empty(&self) -> bool {
        self.lanes.is_empty()
    }
}
