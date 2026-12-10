use crate::ops;
use serde_json::{json, Map, Value};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

pub(crate) const SUMMARY_INTERVAL_MS: u64 = 10_000;
pub(crate) const DETAIL_LINES_PER_SECOND: u64 = 10;
pub(crate) const PROOF_REJECTED_BODY: &str = "X-Bari-Hashcash-Nonce rejected";
const WINDOW_MS: u64 = 1_000;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum RejectReason {
    ContentType,
    NonceMissing,
    NonceMalformed,
    HeaderMalformed,
    BodyTooLong,
    BodyLength,
    ProofRejected,
}

const ALL: [RejectReason; 7] = [
    RejectReason::ContentType,
    RejectReason::NonceMissing,
    RejectReason::NonceMalformed,
    RejectReason::HeaderMalformed,
    RejectReason::BodyTooLong,
    RejectReason::BodyLength,
    RejectReason::ProofRejected,
];

impl RejectReason {
    fn index(self) -> usize {
        self as usize
    }

    pub(crate) fn text(self) -> &'static str {
        match self {
            Self::ContentType => "Content-Type must be application/octet-stream",
            Self::NonceMissing => "X-Bari-Hashcash-Nonce header required",
            Self::NonceMalformed => "X-Bari-Hashcash-Nonce must be an unsigned decimal integer",
            Self::HeaderMalformed => "X-Bari-Hashcash-Header must be 160 lowercase hex digits",
            Self::BodyTooLong | Self::BodyLength => "body must be exactly 32 raw bytes",
            Self::ProofRejected => PROOF_REJECTED_BODY,
        }
    }

    pub(crate) fn status(self) -> u16 {
        match self {
            Self::ContentType => 415,
            Self::ProofRejected => 402,
            _ => 400,
        }
    }

    fn key(self) -> &'static str {
        match self {
            Self::ContentType => "content_type",
            Self::NonceMissing => "nonce_missing",
            Self::NonceMalformed => "nonce_malformed",
            Self::HeaderMalformed => "header_malformed",
            Self::BodyTooLong => "body_too_long",
            Self::BodyLength => "body_length",
            Self::ProofRejected => "proof_rejected",
        }
    }
}

pub(crate) struct RejectLog {
    started: Instant,
    counts: [AtomicU64; 7],
    suppressed: AtomicU64,
    window_start_ms: AtomicU64,
    window_used: AtomicU64,
    next_summary_ms: AtomicU64,
}

impl RejectLog {
    pub(crate) fn new() -> Self {
        Self {
            started: Instant::now(),
            counts: Default::default(),
            suppressed: AtomicU64::new(0),
            window_start_ms: AtomicU64::new(0),
            window_used: AtomicU64::new(0),
            next_summary_ms: AtomicU64::new(SUMMARY_INTERVAL_MS),
        }
    }

    pub(crate) fn record(&self, reason: RejectReason) -> bool {
        let now_ms = self.started.elapsed().as_millis() as u64;
        self.record_at(reason, now_ms)
    }

    pub(crate) fn record_at(&self, reason: RejectReason, now_ms: u64) -> bool {
        self.counts[reason.index()].fetch_add(1, Ordering::Relaxed);
        self.maybe_summarize(now_ms);
        let start = self.window_start_ms.load(Ordering::Relaxed);
        if now_ms >= start.saturating_add(WINDOW_MS)
            && self
                .window_start_ms
                .compare_exchange(start, now_ms, Ordering::Relaxed, Ordering::Relaxed)
                .is_ok()
        {
            self.window_used.store(0, Ordering::Relaxed);
        }
        if self.window_used.fetch_add(1, Ordering::Relaxed) < DETAIL_LINES_PER_SECOND {
            true
        } else {
            self.suppressed.fetch_add(1, Ordering::Relaxed);
            false
        }
    }

    fn maybe_summarize(&self, now_ms: u64) {
        let next = self.next_summary_ms.load(Ordering::Relaxed);
        if now_ms < next {
            return;
        }
        if self
            .next_summary_ms
            .compare_exchange(
                next,
                now_ms + SUMMARY_INTERVAL_MS,
                Ordering::Relaxed,
                Ordering::Relaxed,
            )
            .is_err()
        {
            return;
        }
        if let Some(fields) = self.take_summary() {
            ops::warn(ops::WAYPOINT_REJECT_SUMMARY, fields);
        }
    }

    pub(crate) fn take_summary(&self) -> Option<Value> {
        let mut reasons = Map::new();
        let mut total = 0u64;
        for reason in ALL {
            let count = self.counts[reason.index()].swap(0, Ordering::Relaxed);
            if count > 0 {
                total += count;
                reasons.insert(reason.key().to_owned(), json!(count));
            }
        }
        let suppressed = self.suppressed.swap(0, Ordering::Relaxed);
        if total == 0 {
            return None;
        }
        Some(json!({
            "interval_ms": SUMMARY_INTERVAL_MS,
            "total": total,
            "reasons": Value::Object(reasons),
            "detail_lines_suppressed": suppressed,
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_every_reject_and_limits_detail_lines_per_second() {
        let log = RejectLog::new();
        let mut detail = 0;
        for _ in 0..1000 {
            if log.record_at(RejectReason::ProofRejected, 5) {
                detail += 1;
            }
        }
        assert_eq!(detail, DETAIL_LINES_PER_SECOND);
        let summary = log.take_summary().expect("summary");
        assert_eq!(summary["total"], 1000);
        assert_eq!(summary["reasons"]["proof_rejected"], 1000);
        assert_eq!(
            summary["detail_lines_suppressed"],
            1000 - DETAIL_LINES_PER_SECOND
        );
    }

    #[test]
    fn detail_budget_refills_each_second() {
        let log = RejectLog::new();
        for _ in 0..DETAIL_LINES_PER_SECOND {
            assert!(log.record_at(RejectReason::ContentType, 100));
        }
        assert!(!log.record_at(RejectReason::ContentType, 900));
        assert!(log.record_at(RejectReason::ContentType, 1_100));
    }

    #[test]
    fn a_quiet_service_keeps_one_detail_line_per_reject() {
        let log = RejectLog::new();
        for second in 0..30u64 {
            assert!(log.record_at(RejectReason::NonceMissing, second * 1_000 + 7));
        }
    }

    #[test]
    fn summary_counts_by_reason_and_resets() {
        let log = RejectLog::new();
        log.record_at(RejectReason::ContentType, 1);
        log.record_at(RejectReason::ContentType, 2);
        log.record_at(RejectReason::NonceMissing, 3);
        log.record_at(RejectReason::ProofRejected, 4);
        let summary = log.take_summary().expect("summary");
        assert_eq!(summary["total"], 4);
        assert_eq!(summary["reasons"]["content_type"], 2);
        assert_eq!(summary["reasons"]["nonce_missing"], 1);
        assert_eq!(summary["reasons"]["proof_rejected"], 1);
        assert!(summary["reasons"].get("body_length").is_none());
        assert!(log.take_summary().is_none());
    }

    #[test]
    fn summary_line_is_emitted_once_per_interval() {
        let log = RejectLog::new();
        let before = ops::lines_containing(ops::WAYPOINT_REJECT_SUMMARY).len();
        log.record_at(RejectReason::HeaderMalformed, 1);
        log.record_at(RejectReason::HeaderMalformed, SUMMARY_INTERVAL_MS - 1);
        assert_eq!(
            ops::lines_containing(ops::WAYPOINT_REJECT_SUMMARY).len(),
            before
        );
        log.record_at(RejectReason::BodyLength, SUMMARY_INTERVAL_MS);
        log.record_at(RejectReason::BodyLength, SUMMARY_INTERVAL_MS + 1);
        let lines = ops::lines_containing(ops::WAYPOINT_REJECT_SUMMARY);
        assert_eq!(lines.len(), before + 1);
        let value: Value = serde_json::from_str(lines.last().unwrap()).unwrap();
        assert_eq!(value["level"], "warn");
        assert_eq!(value["total"], 3);
        assert_eq!(value["reasons"]["header_malformed"], 2);
        assert_eq!(value["reasons"]["body_length"], 1);
        assert_eq!(value["interval_ms"], SUMMARY_INTERVAL_MS);
    }

    #[test]
    fn reason_text_and_status_match_the_wire() {
        assert_eq!(RejectReason::ContentType.status(), 415);
        assert_eq!(RejectReason::ProofRejected.status(), 402);
        for reason in [
            RejectReason::NonceMissing,
            RejectReason::NonceMalformed,
            RejectReason::HeaderMalformed,
            RejectReason::BodyTooLong,
            RejectReason::BodyLength,
        ] {
            assert_eq!(reason.status(), 400);
        }
        assert_eq!(
            RejectReason::BodyTooLong.text(),
            RejectReason::BodyLength.text()
        );
    }
}
