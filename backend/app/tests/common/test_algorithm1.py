import numpy as np

from src.common.config import load_config
from src.common.linking.algorithm1 import (
    Algorithm1Linker, best_predecessors, reference_best_predecessors, resolve_algorithm1, resolve_reference,
)
from src.common.linking.bloom import BloomLinker
from src.common.similarity.dice import dice_matrix, dice_matrix_packed, dice_pair


def test_empty_ledger_and_zero_similarity_create_clusters():
    labels, comparisons = resolve_algorithm1(np.array([[1, 0], [0, 1]], dtype=np.uint8), 0.1)
    assert labels.tolist() == [0, 1]
    assert comparisons == 1


def test_empty_input_returns_no_clusters():
    bits = np.empty((0, 1024), dtype=np.uint8)
    labels, comparisons = resolve_algorithm1(bits, 0.5)
    assert labels.size == 0
    assert comparisons == 0
    reference, reference_comparisons = resolve_reference(bits, 0.5)
    assert reference.size == 0
    assert reference_comparisons == 0


def test_hand_computed_dice_empty_and_nonempty_cases():
    left = np.array([1, 1, 0, 0], dtype=np.uint8)
    overlap = np.array([1, 0, 1, 0], dtype=np.uint8)
    empty = np.zeros(4, dtype=np.uint8)
    assert dice_pair(left, overlap) == 0.5
    assert dice_pair(left, empty) == 0.0
    assert dice_pair(empty, empty) == 0.0
    matrix = dice_matrix_packed(np.stack([left, overlap, empty]))
    expected = np.array([[1.0, 0.5, 0.0], [0.5, 1.0, 0.0], [0.0, 0.0, 0.0]])
    assert np.array_equal(matrix, expected)


def test_optimized_reference_agree_on_1024_bit_ties():
    bits = np.zeros((5, 1024), dtype=np.uint8)
    bits[0, [2, 10, 20, 30]] = 1
    bits[1, [100, 110, 120, 130]] = 1
    bits[2, [2, 10, 100, 110]] = 1
    bits[3, [2, 10, 20, 30]] = 1
    bits[4, [100, 110, 120, 130]] = 1
    fast_best = best_predecessors(dice_matrix_packed(bits))
    ref_best = reference_best_predecessors(bits)
    assert np.array_equal(fast_best[0], ref_best[0])
    assert np.array_equal(fast_best[1], ref_best[1])
    assert fast_best[1][2] == 0  # equal score: earliest prior record wins
    assert fast_best[1][3] == 0
    assert fast_best[1][4] == 1
    assert np.array_equal(resolve_algorithm1(bits, 0.5)[0], resolve_reference(bits, 0.5)[0])


def test_nonfirst_cluster_member_can_be_best_match():
    bits = np.array([[1, 1, 0, 0], [1, 1, 1, 1], [0, 0, 1, 1]], dtype=np.uint8)
    labels, _ = resolve_algorithm1(bits, 0.6)
    assert dice_pair(bits[0], bits[2]) < 0.6
    assert dice_pair(bits[1], bits[2]) >= 0.6
    assert labels.tolist() == [0, 0, 0]
    fixed_leader_label = 1 if dice_pair(bits[2], bits[0]) < 0.6 else 0
    assert fixed_leader_label != labels[2]


def test_tie_selects_earliest_record_and_cluster():
    bits = np.array([[1, 1, 0, 0], [0, 0, 1, 1], [1, 0, 1, 0]], dtype=np.uint8)
    labels, _ = resolve_algorithm1(bits, 0.49)
    assert dice_pair(bits[2], bits[0]) == dice_pair(bits[2], bits[1])
    assert labels.tolist() == [0, 1, 0]


def test_score_equal_to_tau_links():
    bits = np.array([[1, 1, 0, 0], [1, 0, 1, 0]], dtype=np.uint8)
    score = dice_pair(bits[0], bits[1])
    labels, _ = resolve_algorithm1(bits, score)
    assert labels.tolist() == [0, 0]


def test_bridge_does_not_merge_existing_clusters_and_chains_incrementally():
    # A~B and B~C, while A and C are dissimilar. B's new record can join A's
    # cluster through the stored B-like member; no later cluster merge occurs.
    bits = np.array([[1, 1, 0, 0], [1, 1, 1, 1], [0, 0, 1, 1]], dtype=np.uint8)
    labels, _ = resolve_algorithm1(bits, 0.6)
    assert labels.tolist() == [0, 0, 0]
    separated = np.array([[1, 1, 0, 0], [0, 0, 1, 1], [1, 1, 1, 1]], dtype=np.uint8)
    labels, _ = resolve_algorithm1(separated, 0.6)
    # The third record connects both components under an undirected graph,
    # but Algorithm 1 assigns it to the earliest tied record's cluster.
    assert labels.tolist() == [0, 1, 0]


def test_repeat_order_and_optimized_reference_agree_on_random_fixtures():
    rng = np.random.default_rng(1776)
    for n in (1, 2, 9, 32):
        bits = rng.integers(0, 2, size=(n, 32), dtype=np.uint8)
        packed_best = best_predecessors(dice_matrix_packed(bits))
        reference_best = reference_best_predecessors(bits)
        assert np.array_equal(packed_best[0], reference_best[0])
        assert np.array_equal(packed_best[1], reference_best[1])
        for tau in (0.0, 0.25, 0.5, 0.75, 1.0):
            fast, count = resolve_algorithm1(bits, tau)
            reference, ref_count = resolve_reference(bits, tau)
            replay, replay_count = resolve_algorithm1(bits.copy(), tau)
            assert np.array_equal(fast, reference)
            assert np.array_equal(fast, replay)
            assert count == ref_count == replay_count == n * (n - 1) // 2


def test_packed_popcount_scores_equal_reference_dice_matrix():
    rng = np.random.default_rng(991)
    for width in (1, 7, 8, 65, 1024):
        bits = rng.integers(0, 2, size=(11, width), dtype=np.uint8)
        bits[0] = 0
        assert np.array_equal(dice_matrix_packed(bits, block_size=3), dice_matrix(bits, bits))


def test_evaluation_encoder_is_shared_bloom_encoder_bit_for_bit():
    import pandas as pd

    cfg = load_config("rq1")
    frame = pd.DataFrame({
        cfg.columns.record_id: ["r1", "r2"],
        cfg.columns.description: ["sample product", "sample product typo"],
        cfg.columns.molecule: ["m", "m"],
        cfg.columns.dosage: ["10 mg", "10 mg"],
        cfg.columns.dosage_form: ["tablet", "tablet"],
        cfg.columns.pack_size: ["20", "20"],
    })
    evaluation = Algorithm1Linker("algorithm1", "composite", 0.5, cfg)
    shared = BloomLinker("bloom_fuzzy", "composite", 0.5, cfg)
    _, actual = evaluation.encode_records(frame)
    _, expected = shared.encode_records(frame)
    assert np.array_equal(actual, expected)


def test_independent_golden_encoder_positions_and_compatible_entry_points():
    from dataclasses import replace

    import pandas as pd

    from src.common.encoding.bloom_filter import BloomFilterEncoder
    from src.common.encoding.versioned_bloom import CompositeBloomEncoder

    cfg = load_config("rq1")
    fixed_key = b"rq1-golden-test-key-not-secret"
    test_cfg = replace(cfg, bloom=replace(cfg.bloom, hmac_key=fixed_key.hex()))
    frame = pd.DataFrame({
        cfg.columns.record_id: ["golden-1"],
        cfg.columns.description: ["sample product"],
        cfg.columns.molecule: ["sample product"],
        cfg.columns.dosage: ["10 mg"],
        cfg.columns.dosage_form: ["tablet"],
        cfg.columns.pack_size: ["20"],
    })
    expected_positions = [
        4, 15, 21, 22, 55, 64, 65, 72, 73, 77, 100, 104, 109, 114, 119, 137, 160,
        169, 177, 181, 182, 184, 188, 206, 211, 216, 233, 246, 256, 271, 279, 283,
        301, 320, 337, 356, 364, 382, 384, 391, 399, 402, 405, 414, 421, 435, 502,
        538, 544, 549, 557, 559, 566, 596, 615, 620, 623, 628, 634, 687, 689, 695,
        700, 706, 720, 730, 741, 742, 748, 753, 762, 773, 789, 796, 806, 813, 821,
        822, 824, 849, 850, 856, 861, 881, 888, 889, 918, 928, 931, 932, 944, 947,
        969, 970, 977, 978, 980, 984, 986, 994, 1003, 1004, 1007, 1020,
    ]
    expected = np.zeros(1024, dtype=np.uint8)
    expected[expected_positions] = 1

    # Expected positions above were independently derived from the normalized
    # composite "sampleproduct|10mg|tablet|20", whole-string '_' bigrams, and
    # the documented indexed HMAC-SHA256 formula.
    encoder = BloomFilterEncoder(1024, 4, 2, fixed_key, "_")
    assert np.array_equal(encoder.encode("sampleproduct|10mg|tablet|20"), expected)
    shared = BloomLinker("golden", "composite", 0.5, test_cfg)
    algorithm1 = Algorithm1Linker("golden", "composite", 0.5, test_cfg)
    ids1, actual1 = shared.encode_records(frame)
    ids2, actual2 = algorithm1.encode_records(frame)
    assert ids1.tolist() == ids2.tolist() == ["golden-1"]
    assert np.array_equal(actual1[0], expected)
    assert np.array_equal(actual2[0], expected)
    versioned = CompositeBloomEncoder(test_cfg.bloom, fixed_key)
    versioned_bits = versioned.encode_record("sample product", "10 mg", "tablet", "20").bits
    assert np.array_equal(versioned_bits, expected)


def test_link_preserves_input_order_and_record_id_mapping():
    import pandas as pd

    cfg = load_config("rq1")
    frame = pd.DataFrame({
        cfg.columns.record_id: ["record-z", "record-a", "record-m"],
        cfg.columns.description: ["shared sample", "shared sample", "unrelated"],
        cfg.columns.molecule: ["m", "m", "n"],
        cfg.columns.dosage: ["10 mg"] * 3,
        cfg.columns.dosage_form: ["tablet"] * 3,
        cfg.columns.pack_size: ["20"] * 3,
    })
    linker = Algorithm1Linker("algorithm1", "composite", 0.5, cfg)
    encoded_ids, bits = linker.encode_records(frame)
    assert encoded_ids.tolist() == frame[cfg.columns.record_id].tolist()
    assert np.array_equal(bits[0], bits[1])
    forward = linker.link(frame)
    reversed_frame = frame.iloc[::-1].reset_index(drop=True)
    reversed_ids, reversed_bits = linker.encode_records(reversed_frame)
    reversed_labels = linker.link(reversed_frame)
    assert reversed_ids.tolist() == reversed_frame[cfg.columns.record_id].tolist()
    assert np.array_equal(reversed_bits, bits[::-1])
    assert reversed_labels.index.tolist() == reversed_frame[cfg.columns.record_id].tolist()
    assert forward.loc["record-z"] == forward.loc["record-a"]
    assert reversed_labels.loc["record-a"] == reversed_labels.loc["record-z"]
