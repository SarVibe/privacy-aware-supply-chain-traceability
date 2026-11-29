"""Strictly incremental all-prior-record resolver (Supervisor Algorithm 1)."""

from time import perf_counter

import numpy as np
from numpy.typing import NDArray

from src.common.similarity.dice import dice_matrix_packed, dice_pair


def _validate(bits: NDArray[np.uint8], tau: float) -> None:
    if bits.ndim != 2:
        raise ValueError("bits must be a two-dimensional matrix")
    if not 0 <= tau <= 1:
        raise ValueError("tau must be in [0, 1]")


def resolve_reference(bits: NDArray[np.uint8], tau: float) -> tuple[NDArray[np.intp], int]:
    """Literal reference loop; returns labels and number of Dice comparisons."""
    _validate(bits, tau)
    labels = np.empty(len(bits), dtype=np.intp)
    stored: list[int] = []
    comparisons = 0
    next_cluster = 0
    for position, current in enumerate(bits):
        best_score = 0.0
        best_record: int | None = None
        for previous in stored:
            score = dice_pair(current, bits[previous])
            comparisons += 1
            if score > best_score:
                best_score, best_record = score, previous
        if best_record is not None and best_score >= tau:
            labels[position] = labels[best_record]
        else:
            labels[position] = next_cluster
            next_cluster += 1
        stored.append(position)
    return labels, comparisons


def resolve_algorithm1(bits: NDArray[np.uint8], tau: float) -> tuple[NDArray[np.intp], int]:
    """Resolve incrementally using a precomputed Dice matrix, preserving reference semantics."""
    _validate(bits, tau)
    scores = dice_matrix_packed(bits)
    best_scores, best_records = best_predecessors(scores)
    return labels_at_tau(best_scores, best_records, tau), len(bits) * (len(bits) - 1) // 2


def best_predecessors(scores: NDArray[np.floating]) -> tuple[NDArray[np.float64], NDArray[np.intp]]:
    """Precompute each record's strict-maximum predecessor; first stored tie wins."""
    if scores.ndim != 2 or scores.shape[0] != scores.shape[1]:
        raise ValueError("scores must be a square matrix")
    best_scores = np.zeros(len(scores), dtype=np.float64)
    best_records = np.full(len(scores), -1, dtype=np.intp)
    for current in range(1, len(scores)):
        previous_scores = scores[current, :current]
        best = int(np.argmax(previous_scores))
        value = float(previous_scores[best])
        if value > 0.0:
            best_scores[current], best_records[current] = value, best
    return best_scores, best_records


def reference_best_predecessors(bits: NDArray[np.uint8]) -> tuple[NDArray[np.float64], NDArray[np.intp]]:
    """Literal pairwise predecessor selection used to audit the packed path."""
    if bits.ndim != 2:
        raise ValueError("bits must be a two-dimensional matrix")
    best_scores = np.zeros(len(bits), dtype=np.float64)
    best_records = np.full(len(bits), -1, dtype=np.intp)
    for current in range(len(bits)):
        best_score = 0.0
        best_record = -1
        for previous in range(current):
            score = dice_pair(bits[current], bits[previous])
            if score > best_score:
                best_score, best_record = score, previous
        best_scores[current], best_records[current] = best_score, best_record
    return best_scores, best_records


def labels_at_tau(
    best_scores: NDArray[np.floating], best_records: NDArray[np.integer], tau: float
) -> NDArray[np.intp]:
    """Assign clusters from threshold-independent best predecessors."""
    if best_scores.ndim != 1 or best_records.shape != best_scores.shape:
        raise ValueError("best_scores and best_records must be matching vectors")
    if not 0 <= tau <= 1:
        raise ValueError("tau must be in [0, 1]")
    labels = np.empty(len(best_scores), dtype=np.intp)
    next_cluster = 0
    for current, (score, best) in enumerate(zip(best_scores, best_records, strict=True)):
        if best >= 0 and score >= tau:
            labels[current] = labels[int(best)]
        else:
            labels[current] = next_cluster
            next_cluster += 1
    return labels


class Algorithm1Linker:
    """Shared keyed Bloom encoder and Algorithm 1 assignment policy."""

    def __init__(self, name: str, field_set: str, tau: float, cfg) -> None:
        from src.common.linking.bloom import BloomLinker

        self.name = name
        self.tau = tau
        self._encoder_linker = BloomLinker(name, field_set, tau, cfg)
        self.last_comparisons = 0
        self.last_runtime_sec = 0.0

    def encode_records(self, df):
        return self._encoder_linker.encode_records(df)

    def link(self, df):
        import pandas as pd

        record_ids, bits = self.encode_records(df)
        start = perf_counter()
        labels, self.last_comparisons = resolve_algorithm1(bits, self.tau)
        self.last_runtime_sec = perf_counter() - start
        return pd.Series(labels, index=record_ids)
