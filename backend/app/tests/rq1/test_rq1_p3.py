import re

import pandas as pd
import pytest

from experiments.rq1.run_p3 import LEVEL, generate_noise, run_p3
from src.common.config import load_config
from src.common.paths import app_dir


def test_p3_noise_count_and_edit_scope():
    cfg = load_config("rq1")
    desc = cfg.columns.description
    clean = pd.DataFrame({
        cfg.columns.record_id: range(1855),
        cfg.columns.entity_id: ["truth"] * 1855,
        desc: ["Example 250/125mg, 30 capsules"] * 1855,
        cfg.columns.dosage: ["250/125mg"] * 1855,
    })
    noisy, edits = generate_noise(clean, cfg, 0, LEVEL)
    expected = round(0.40 * len(clean))
    assert edits.record_id.nunique() == noisy[desc].ne(clean[desc]).sum() == expected == 742
    assert edits.n_typos.isin([1, 2]).all()
    pd.testing.assert_frame_equal(clean.drop(columns=desc), noisy.drop(columns=desc))


def test_p3_noise_preserves_numeric_sequences():
    cfg = load_config("rq1")
    desc = cfg.columns.description
    clean = pd.DataFrame({
        cfg.columns.record_id: range(101),
        desc: ["Example 250/125mg + 0.75%, 30 tabs"] * 101,
    })
    noisy, _ = generate_noise(clean, cfg, 4, LEVEL)
    assert noisy[desc].ne(clean[desc]).sum() == round(0.40 * len(clean))
    assert all(re.findall(r"\d+(?:[/.]\d+)*", text) == ["250/125", "0.75", "30"] for text in noisy[desc])


@pytest.mark.parametrize(("argument", "path"), [
    ("out_dir", "results/rq1"),
    ("out_dir", "results/rq1_posthoc/p1_blocked_split3070"),
    ("out_dir", "results/rq1_posthoc/p2_split5050"),
    ("out_dir", "results/rq1_audit"),
    ("out_dir", "results/rq1_posthoc/p3_noise40/../../rq1"),
    ("noise_out_dir", "data/generated/noisy"),
    ("noise_out_dir", "data/generated/splits"),
    ("noise_out_dir", "data/generated/prepared"),
])
def test_p3_rejects_protected_outputs(argument, path):
    with pytest.raises(ValueError, match="P3 outputs must stay inside"):
        run_p3(load_config("rq1"), seeds=(0,), **{argument: app_dir() / path})
