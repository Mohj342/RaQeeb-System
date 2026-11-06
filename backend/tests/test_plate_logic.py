"""Unit tests for the pure decision logic (no DB)."""
from app.domains.plate_reads.logic import Candidate, decide, valid_splits
from app.models.enums import CrossVerifyResult, DecisionPath, ReadStatus

AP, GL = 0.90, 0.70


def test_valid_splits_unique_and_ambiguous():
    assert valid_splits("5123") == [Candidate(5, "123")]            # 51 > 22 -> only 1-digit gov
    assert valid_splits("1234") == [Candidate(1, "234"), Candidate(12, "34")]  # ambiguous
    assert valid_splits("0123") == []                                  # gov cannot start with 0
    assert valid_splits("9") == []                                     # no plate digits
    assert valid_splits("31234567") == []                              # 7-digit plate impossible
    assert valid_splits("231") == [Candidate(2, "31")]                 # 23 out of range


def test_agree_unique_split_above_threshold_auto_passes():
    d = decide("5123", 0.97, "٥١٢٣", 0.95, AP, GL)
    assert d.cross_verify_result == CrossVerifyResult.AGREE
    assert d.decision_path == DecisionPath.AUTO_PASS
    assert d.read_status == ReadStatus.FULL
    assert (d.governorate_code, d.plate_number) == (5, "123")
    assert d.final_confidence == 0.95 and not d.needs_panel


def test_agree_but_below_threshold_goes_to_panel():
    d = decide("5123", 0.80, "٥١٢٣", 0.95, AP, GL)
    assert d.decision_path is None and d.needs_panel
    assert "gray zone" in d.reason
    d = decide("5123", 0.40, "٥١٢٣", 0.95, AP, GL)
    assert d.needs_panel and "low confidence" in d.reason


def test_disagreement_is_escalated_never_won_by_a_head():
    d = decide("5123", 0.99, "٥١٢٨", 0.99, AP, GL)
    assert d.cross_verify_result == CrossVerifyResult.DISAGREE_ESCALATED
    assert d.decision_path == DecisionPath.PARTIAL_SUSPECTED and d.needs_panel
    assert d.governorate_code is None and d.plate_number is None
    assert set(d.candidates) == {Candidate(5, "123"), Candidate(5, "128")}


def test_ambiguous_split_is_partial_with_both_candidates():
    d = decide("1234", 0.99, "١٢٣٤", 0.99, AP, GL)
    assert d.read_status == ReadStatus.PARTIAL_PLATE_ONLY
    assert d.decision_path == DecisionPath.PARTIAL_SUSPECTED
    assert d.candidates == [Candidate(1, "234"), Candidate(12, "34")]


def test_plate_only_partial_and_failed():
    d = decide("0123", 0.9, "٠١٢٣", 0.9, AP, GL)
    assert d.read_status == ReadStatus.PARTIAL_PLATE_ONLY and d.plate_number == "0123"
    assert d.candidates == [Candidate(None, "0123")]
    d = decide("", 0.0, "", 0.0, AP, GL)
    assert d.read_status == ReadStatus.FAILED and not d.needs_panel


def test_one_head_empty_is_disagreement():
    d = decide("5123", 0.99, "", 0.0, AP, GL)
    assert d.cross_verify_result == CrossVerifyResult.DISAGREE_ESCALATED
    assert d.needs_panel and d.candidates == [Candidate(5, "123")]
