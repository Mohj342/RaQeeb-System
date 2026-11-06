"""Plate tracking + multi-frame voting.

Reading one frame is unreliable; the same plate seen in several frames is
read several times and the most frequent reading wins (Ammar et al. 2023,
Sensors 23(4):2120: voting raised plate accuracy from 29% to 69%). Each
head votes separately - the two heads stay independent (AD-3.2) and are
only compared afterwards, on the server.

A track is reported ONCE: when it disappears for `lost_after` seconds, or
as soon as it has `max_votes` readings (so a parked car is not re-reported
every second). Tracks seen fewer than `min_hits` times are dropped as
probable false detections (live demo 27-10: low-confidence single-frame
boxes were usually not plates).

Matching is greedy IoU per camera - a deliberately simple tracker for the
single-camera prototype; DeepSORT (AD-4.2) replaces it later.
"""
from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import dataclass, field

import cv2
import numpy as np

_ids = itertools.count(1)


def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter == 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua


def sharpness(img: np.ndarray) -> float:
    return float(cv2.Laplacian(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


@dataclass
class Vote:
    count: int = 0
    conf_sum: float = 0.0
    steps: list = field(default_factory=list)


@dataclass
class Track:
    camera_id: int
    bbox: tuple
    first_ts: float
    last_ts: float
    track_id: int = field(default_factory=lambda: next(_ids))
    hits: int = 0
    reported: bool = False
    votes_en: dict = field(default_factory=lambda: defaultdict(Vote))
    votes_ar: dict = field(default_factory=lambda: defaultdict(Vote))
    best_score: float = -1.0
    best_crop: np.ndarray | None = None
    best_frame: np.ndarray | None = None
    best_bbox: tuple | None = None
    best_det_conf: float = 0.0
    last_frame_ts: float = 0.0
    server_result: dict | None = None   # filled when the server answers (for the overlay)

    def add(self, bbox, det_conf, en, ar, crop, frame, ts):
        self.bbox, self.last_ts, self.last_frame_ts = bbox, ts, ts
        self.hits += 1
        for votes, h in ((self.votes_en, en), (self.votes_ar, ar)):
            v = votes[h.text]
            v.count += 1
            v.conf_sum += h.confidence
            if not v.steps:
                v.steps = list(h.char_steps)
        # keep the most useful evidence frame: sharp, large, confident
        area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
        score = sharpness(crop) * np.sqrt(area) * det_conf
        if score > self.best_score:
            self.best_score, self.best_crop, self.best_frame = score, crop.copy(), frame
            self.best_bbox, self.best_det_conf = bbox, det_conf

    @staticmethod
    def _winner(votes: dict) -> tuple[str, float, list, float]:
        if not votes:
            return "", 0.0, [], 0.0
        total = sum(v.count for v in votes.values())
        non_empty = {t: v for t, v in votes.items() if t}
        pool = non_empty or votes
        text, v = max(pool.items(), key=lambda kv: (kv[1].count, kv[1].conf_sum))
        return text, round(v.conf_sum / v.count, 4), v.steps, round(v.count / total, 3)

    def result(self) -> dict:
        en, en_c, en_s, en_share = self._winner(self.votes_en)
        ar, ar_c, ar_s, ar_share = self._winner(self.votes_ar)
        return {
            "western": {"text": en, "confidence": en_c, "char_steps": en_s, "vote_share": en_share},
            "arabic": {"text": ar, "confidence": ar_c, "char_steps": ar_s, "vote_share": ar_share},
            "frames_voted": self.hits,
        }


class PlateTracker:
    def __init__(self, iou_threshold: float = 0.3, lost_after: float = 1.0,
                 max_votes: int = 12, min_hits: int = 2):
        self.iou_threshold, self.lost_after = iou_threshold, lost_after
        self.max_votes, self.min_hits = max_votes, min_hits
        self.tracks: dict[int, list[Track]] = defaultdict(list)

    def update(self, camera_id: int, ts: float, frame: np.ndarray, items: list) -> list[Track]:
        """items: [(bbox, det_conf, en HeadOut, ar HeadOut, crop)]. Returns tracks
        that are ready to report NOW."""
        live = self.tracks[camera_id]
        unmatched = list(range(len(items)))
        for t in sorted(live, key=lambda t: -t.last_ts):
            best_j, best_iou = None, self.iou_threshold
            for j in unmatched:
                v = iou(t.bbox, items[j][0])
                if v >= best_iou:
                    best_j, best_iou = j, v
            if best_j is not None:
                unmatched.remove(best_j)
                b, c, en, ar, crop = items[best_j]
                if not t.reported:
                    t.add(b, c, en, ar, crop, frame, ts)
                else:
                    t.bbox, t.last_ts = b, ts
        for j in unmatched:
            b, c, en, ar, crop = items[j]
            t = Track(camera_id, b, ts, ts)
            t.add(b, c, en, ar, crop, frame, ts)
            live.append(t)

        ready, keep = [], []
        for t in live:
            gone = ts - t.last_ts > self.lost_after
            if not t.reported and (t.hits >= self.max_votes or (gone and t.hits >= self.min_hits)):
                t.reported = True
                ready.append(t)
            if not gone:
                keep.append(t)
        self.tracks[camera_id] = keep
        return ready

    def flush(self) -> list[Track]:
        """At shutdown: report every unreported track that has enough votes."""
        out = []
        for cam, live in self.tracks.items():
            for t in live:
                if not t.reported and t.hits >= self.min_hits:
                    t.reported = True
                    out.append(t)
        return out

    def active(self, camera_id: int) -> list[Track]:
        return self.tracks.get(camera_id, [])
