"""Resolver tests added for the rq2-algorithm1-v1 re-evaluation (new file; no existing file changed).

Covers: reference vs optimized Algorithm 1 equivalence for every l and k used by the RQ2 grids (including
lengths used only in the extended grid and a non-power-of-two length), tie handling, score equal to tau,
a non-first-member best match, a later better candidate, and an encoder golden test for the RQ2 cell encoder.
"""
import hashlib
import hmac

import numpy as np
import pytest

from src.common.config import load_config
from src.common.linking.algorithm1 import (
    best_predecessors, labels_at_tau, reference_best_predecessors, resolve_algorithm1, resolve_reference,
)
from src.common.similarity.dice import dice_matrix_packed, dice_pair
from src.rq2.collision_cohorts import encoder_for_cell

LENGTHS = (128, 256, 512, 1000, 1024, 2048, 4096)
HASHES = (1, 2, 4, 8, 10, 15, 30, 50)


@pytest.mark.parametrize("length", LENGTHS)
@pytest.mark.parametrize("hashes", HASHES)
def test_reference_and_optimized_agree_on_encoded_rq2_cells(length, hashes):
    cfg = load_config("rq1")
    encoder = encoder_for_cell(cfg, (length, hashes), b"rq2-a1-test-key-not-secret-32byte")
    rng = np.random.default_rng(length * 100 + hashes)
    words = ["amoxicillin500mg", "amoxicilin500mg", "paracetamol", "paracetamo1", "zidovudine300", "zidovudine150"]
    texts = [words[i] + ("|tab" if rng.random() < 0.5 else "|cap") for i in rng.integers(0, len(words), 18)]
    bits = encoder.encode_gram_sets([encoder.grams(t) for t in texts])
    fast = best_predecessors(dice_matrix_packed(bits))
    slow = reference_best_predecessors(bits)
    assert np.array_equal(fast[0], slow[0]) and np.array_equal(fast[1], slow[1])
    for tau in (0.0, 0.5, 0.8, 0.9, 1.0, float(fast[0].max())):
        assert np.array_equal(resolve_algorithm1(bits, tau)[0], resolve_reference(bits, tau)[0])
        assert np.array_equal(labels_at_tau(*fast, tau), resolve_reference(bits, tau)[0])


def test_permuted_matrix_path_equals_reencoding_in_that_order():
    rng = np.random.default_rng(7)
    bits = rng.integers(0, 2, size=(25, 256), dtype=np.uint8)
    bits[5] = bits[2]
    perm = rng.permutation(25)
    via_matrix = labels_at_tau(*best_predecessors(dice_matrix_packed(bits)[np.ix_(perm, perm)]), 0.55)
    direct = resolve_reference(bits[perm], 0.55)[0]
    assert np.array_equal(via_matrix, direct)


def _bits(*rows, width=16):
    out = np.zeros((len(rows), width), dtype=np.uint8)
    for i, positions in enumerate(rows):
        out[i, list(positions)] = 1
    return out


def test_tie_goes_to_earliest_stored_record_across_clusters():
    bits = _bits((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 4, 5))
    assert resolve_reference(bits, 0.5)[0].tolist() == [0, 1, 0]
    assert resolve_algorithm1(bits, 0.5)[0].tolist() == [0, 1, 0]


def test_score_equal_to_tau_links_and_slightly_above_does_not():
    bits = _bits((0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (0, 1, 2, 3, 4, 5, 6, 7, 8, 10))
    score = dice_pair(bits[0], bits[1])
    assert score == 0.9
    assert resolve_algorithm1(bits, 0.9)[0].tolist() == [0, 0]
    assert resolve_algorithm1(bits, 0.905)[0].tolist() == [0, 1]


def test_non_first_member_is_best_match():
    bits = _bits((0, 1, 2, 3), tuple(range(6)), tuple(range(1, 7)))
    assert dice_pair(bits[2], bits[0]) < 0.7 <= dice_pair(bits[2], bits[1])
    assert resolve_algorithm1(bits, 0.7)[0].tolist() == [0, 0, 0]


def test_later_better_candidate_beats_first_above_threshold():
    bits = _bits((0, 1, 2, 3), (10, 11, 12, 13), (0, 1, 2, 10, 11, 12, 13))
    assert resolve_algorithm1(bits, 0.5)[0].tolist() == [0, 1, 1]


def test_rq2_cell_encoder_golden_positions():
    cfg = load_config("rq1")
    key = b"rq2-a1-golden-key-not-a-secret!!"
    for length, hashes in ((256, 2), (1024, 4), (2048, 50), (128, 15)):
        encoder = encoder_for_cell(cfg, (length, hashes), key)
        grams = encoder.grams("sampleproduct|10mg|tablet|20")
        expected = np.zeros(length, dtype=np.uint8)
        for gram in grams:
            for i in range(hashes):
                digest = hmac.new(key, f"{i}:{gram}".encode(), hashlib.sha256).digest()
                expected[int.from_bytes(digest[:4], "big") % length] = 1
        assert np.array_equal(encoder.encode_gram_sets([grams])[0], expected)
