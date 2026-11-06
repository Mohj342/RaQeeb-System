"""Plate-read decision logic - pure functions, no DB, fully unit-tested.

Input: the two INDEPENDENT head readings (AD-3.2) for one tracked plate,
already voted across frames on the edge node. Output: everything that must
be frozen on the PLATE_READ row at decision time (AD-2.6) plus the list of
(governorate, plate) candidates the blacklist matcher must check.

Rules, each traceable to a decision record:
  - Cross-verification (AD-3.2): the Arabic-Indic reading is converted to
    Western digits and compared character-for-character. ANY disagreement
    is escalated - no head "wins" until the disagreement policy has been
    measured on a clean test set (session decision 02-11-2026), so
    DISAGREE_ENGLISH_WON is deliberately never produced here.
  - Field validity (AD-2.2): governorate 1..22, plate number 1..6 digits.
    The model emits governorate+plate as ONE string with no separator, so
    the split is derived from the valid ranges. When more than one split is
    valid (e.g. "1234" = 1/234 or 12/34) the read is NOT silently resolved:
    it becomes a partial read with both candidates (AD-2.4) and goes to the
    human panel. How to separate the two fields reliably is an OPEN item
    and must be settled by measurement - this code does not guess.
  - Partial reads are never dropped (AD-2.4).
  - Auto-pass only when: both heads agree, exactly one valid split, and the
    confidence is >= the threshold in effect (AD-2.6 / AD-2.7).
  - Gray zone (AD-3.4) would consult PaddleX; that consultant is NOT wired
    yet, so gray-zone reads go to the panel and the reason says so.
"""
from dataclasses import dataclass, field

from app.models.enums import CrossVerifyResult, DecisionPath, ReadStatus

GOV_MIN, GOV_MAX = 1, 22
PLATE_MIN_LEN, PLATE_MAX_LEN = 1, 6

_ARABIC_INDIC_TO_WESTERN = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


@dataclass(frozen=True)
class Candidate:
    governorate_code: int | None  # None = governorate not read (plate-only partial)
    plate_number: str


@dataclass
class Decision:
    read_status: ReadStatus
    cross_verify_result: CrossVerifyResult | None
    governorate_code: int | None
    plate_number: str | None
    final_confidence: float
    decision_path: DecisionPath | None
    needs_panel: bool
    candidates: list[Candidate] = field(default_factory=list)
    reason: str = ""


def only_digits(text: str | None) -> str:
    if not text:
        return ""
    t = text.translate(_ARABIC_INDIC_TO_WESTERN)
    return "".join(ch for ch in t if ch.isdigit())


def valid_splits(digits: str) -> list[Candidate]:
    """Every way to read `digits` as governorate(1..22) + plate(1..6 digits)."""
    out: list[Candidate] = []
    for k in (1, 2):
        if len(digits) <= k:
            continue
        gov_txt, plate = digits[:k], digits[k:]
        if gov_txt.startswith("0"):
            continue
        gov = int(gov_txt)
        if GOV_MIN <= gov <= GOV_MAX and PLATE_MIN_LEN <= len(plate) <= PLATE_MAX_LEN:
            out.append(Candidate(gov, plate))
    return out


def decide(
    western_read: str | None,
    western_conf: float | None,
    arabic_read: str | None,
    arabic_conf: float | None,
    auto_pass_threshold: float,
    gray_zone_low: float,
) -> Decision:
    w = only_digits(western_read)
    a = only_digits(arabic_read)
    wc = float(western_conf or 0.0)
    ac = float(arabic_conf or 0.0)

    if not w and not a:
        return Decision(ReadStatus.FAILED, None, None, None, 0.0, None, False, [],
                        "no digits read by either head")

    if w and a and w == a:
        cross = CrossVerifyResult.AGREE
        texts = [w]
        conf = min(wc, ac)
    else:
        cross = CrossVerifyResult.DISAGREE_ESCALATED
        texts = [t for t in dict.fromkeys([w, a]) if t]
        conf = min(wc if w else 0.0, ac if a else 0.0)

    # gather candidates from every text the heads produced
    full_cands: list[Candidate] = []
    for t in texts:
        for c in valid_splits(t):
            if c not in full_cands:
                full_cands.append(c)

    if cross == CrossVerifyResult.AGREE and len(full_cands) == 1:
        c = full_cands[0]
        if conf >= auto_pass_threshold:
            return Decision(ReadStatus.FULL, cross, c.governorate_code, c.plate_number, conf,
                            DecisionPath.AUTO_PASS, False, [c], "heads agree, single valid split, above threshold")
        zone = "gray zone (PaddleX consultant not wired yet)" if conf >= gray_zone_low else "low confidence"
        return Decision(ReadStatus.FULL, cross, c.governorate_code, c.plate_number, conf,
                        None, True, [c], f"heads agree but {zone} - sent to panel")

    if full_cands:
        # ambiguous split and/or head disagreement: the governorate field is
        # not determined, every candidate is matched as SUSPECTED (AD-2.4)
        reason = "heads disagree" if cross != CrossVerifyResult.AGREE else "ambiguous governorate/plate split"
        if cross != CrossVerifyResult.AGREE and len(full_cands) > 1:
            reason += " + ambiguous split"
        return Decision(ReadStatus.PARTIAL_PLATE_ONLY, cross, None, None, conf,
                        DecisionPath.PARTIAL_SUSPECTED, True, full_cands, reason)

    # no valid governorate prefix at all: plate-only partial if the digits
    # can be a plate number by themselves
    plate_only = [Candidate(None, t) for t in texts if PLATE_MIN_LEN <= len(t) <= PLATE_MAX_LEN]
    if plate_only:
        single = plate_only[0].plate_number if len(plate_only) == 1 else None
        return Decision(ReadStatus.PARTIAL_PLATE_ONLY, cross, None, single, conf,
                        DecisionPath.PARTIAL_SUSPECTED, True, plate_only,
                        "governorate not readable - plate-only partial")

    return Decision(ReadStatus.FAILED, cross, None, None, conf, None, False, [],
                    "digits read but no valid governorate/plate structure")
