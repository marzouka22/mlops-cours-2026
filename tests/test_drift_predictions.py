"""Tests de l'extension drift-predictions : journal avec identifiant, drift des scores et des
décisions, vérité terrain différée, performance réelle. Aucun cluster, ni S3, ni Loki.
"""

import importlib
import importlib.util
import json
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.dataset_config import load_config

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "monitoring" / "drift_predictions"
sys.path.insert(0, str(HERE))
cfg = load_config(ROOT / "dataset.yaml")


def load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


predmon = load_script("predmon", HERE / "predmon.py")
ground_truth = load_script("ground_truth", HERE / "ground_truth.py")
monitor = load_script("monitor", HERE / "monitor.py")
traffic = load_script("traffic_dp", ROOT / "monitoring" / "traffic.py")


def scored(n: int, shift: float = 0.0, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    p = np.clip(rng.beta(2, 3, n) + shift, 0, 1)
    return pd.DataFrame({"probability": p, "prediction": (p >= 0.3182).astype(int)})


# --- API : identifiant de demande ----------------------------------------------------------
@pytest.fixture(scope="module")
def api():
    if "app.serve" in sys.modules:
        serve = sys.modules["app.serve"]
    else:
        if not (ROOT / "packaging" / "model" / "model.onnx").exists():
            pytest.skip("packaging/model/model.onnx absent (Lab 4, étape 1)")
        sys.path.insert(0, str(ROOT / "packaging"))
        serve = importlib.import_module("app.serve")
    from fastapi.testclient import TestClient

    return serve, TestClient(serve.app)


def a_request() -> dict:
    row = {c: 1.0 for c in cfg.numeric} | {c: "inconnu" for c in cfg.categorical}
    for s in cfg.sensitive:
        if s.bins and s.column in cfg.numeric:
            row[s.column] = float(s.bins[0])
    return row


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def test_request_id_is_echoed_and_logged(api):
    serve, client = api
    if not serve.LOG_PREDICTIONS:
        pytest.skip("LOG_PREDICTIONS désactivé")
    handler = ListHandler()
    serve.prediction_log.addHandler(handler)
    try:
        r = client.post(
            "/predict",
            json={"instances": [a_request(), a_request()]},
            headers={"X-Request-ID": "demande-42"},
        )
    finally:
        serve.prediction_log.removeHandler(handler)
    assert r.status_code == 200
    assert r.headers["X-Request-ID"] == "demande-42"
    events = [json.loads(x) for x in handler.lines]
    assert [e["request_id"] for e in events[-2:]] == ["demande-42-0", "demande-42-1"]
    assert all(datetime.fromisoformat(e["ts"]).tzinfo for e in events[-2:])


def test_request_id_generated_when_absent(api):
    _, client = api
    r = client.post("/predict", json={"instances": [a_request()]})
    assert r.status_code == 200 and len(r.headers["X-Request-ID"]) == 32


def test_request_ids_for_batches():
    serve = sys.modules.get("app.serve")
    if serve is None:
        pytest.skip("API non importée")
    assert serve.request_ids("abc", 1) == ["abc"]
    assert serve.request_ids("abc", 3) == ["abc-0", "abc-1", "abc-2"]


# --- Journal ---------------------------------------------------------------------------------
def test_parse_prediction_lines_keeps_only_identified_predictions():
    lines = [
        json.dumps(
            {
                "event": "prediction",
                "request_id": "a",
                "ts": "2026-12-31T10:00:00+00:00",
                "model_version": "14",
                "probability": 0.2,
                "prediction": 0,
            }
        ),
        json.dumps(
            {
                "event": "prediction",
                "request_id": "a",
                "ts": "2026-12-31T10:00:05+00:00",
                "model_version": "14",
                "probability": 0.9,
                "prediction": 1,
            }
        ),
        json.dumps({"event": "prediction", "probability": 0.5, "prediction": 1}),  # sans id
        "INFO: 10.0.0.1 - POST /predict 200",
    ]
    df = predmon.parse_prediction_lines(lines)
    assert list(df["request_id"]) == ["a"] and df["probability"].iloc[0] == 0.9


def test_window_selects_recent_predictions():
    now = datetime(2026, 12, 31, 12, tzinfo=UTC)
    df = pd.DataFrame({"ts": [now - timedelta(minutes=m) for m in (5, 20, 70)]})
    assert len(predmon.window(df, 15, now)) == 1 and len(predmon.window(df, 60, now)) == 2


# --- Drift des prédictions ------------------------------------------------------------------
def test_psi_is_small_for_same_distribution_and_large_after_shift():
    ref = scored(2000, seed=1)["probability"]
    assert predmon.psi(ref, scored(2000, seed=2)["probability"]) < 0.1
    assert predmon.psi(ref, scored(2000, shift=0.25, seed=2)["probability"]) > 0.25


def test_evidently_flags_score_and_decision_drift():
    ref = scored(1000, seed=1)
    same = predmon.evidently_drift(ref, scored(1000, seed=2))
    shifted = predmon.evidently_drift(ref, scored(1000, shift=0.3, seed=2))
    assert not same["probability"]["drift"] and not same["prediction"]["drift"]
    assert shifted["probability"]["drift"] and shifted["probability"]["score"] > 0.25


# --- Vérité terrain différée et performance réelle -------------------------------------------
def test_due_labels_respects_the_delay():
    now = datetime(2026, 12, 31, 12, tzinfo=UTC)
    labels = pd.DataFrame(
        {
            "request_id": ["vieux", "recent"],
            "label": [1, 0],
            "sent_at": [
                (now - timedelta(minutes=30)).isoformat(),
                (now - timedelta(minutes=2)).isoformat(),
            ],
        }
    )
    assert list(predmon.due_labels(labels, 10, now)["request_id"]) == ["vieux"]


def test_join_and_live_performance():
    preds = pd.DataFrame(
        {
            "request_id": ["a", "b", "c", "d", "e"],
            "probability": [0.9, 0.8, 0.2, 0.1, 0.6],
            "prediction": [1, 1, 0, 0, 1],
        }
    )
    labels = pd.DataFrame({"request_id": ["a", "b", "c", "d", "z"], "label": [1, 0, 1, 0, 1]})
    joined = predmon.join_ground_truth(preds, labels)
    assert sorted(joined["request_id"]) == ["a", "b", "c", "d"]  # e sans label, z sans prédiction
    perf = predmon.live_performance(joined, cost_fn=5, cost_fp=1)
    assert perf["labeled"] == 4
    assert perf["cost_per_decision"] == pytest.approx((5 * 1 + 1 * 1) / 4)  # c = FN, b = FP
    assert perf["recall"] == 0.5


def test_roc_auc_matches_scikit_learn():
    from sklearn.metrics import roc_auc_score

    rng = np.random.default_rng(3)
    y = rng.integers(0, 2, 300)
    s = np.round(rng.random(300) * 0.5 + y * 0.3, 2)  # avec des ex aequo
    assert predmon.roc_auc(y, s) == pytest.approx(roc_auc_score(y, s))
    assert np.isnan(predmon.roc_auc([1, 1], [0.2, 0.3]))


def test_concept_drift_only_turns_good_payers_into_bad_ones():
    labels = pd.Series([0] * 500 + [1] * 500)
    rng = np.random.default_rng(0)
    assert traffic.simulate_labels(labels, 0.0, rng).equals(labels)
    flipped = traffic.simulate_labels(labels, 0.5, rng)
    assert (flipped[labels == 1] == 1).all()
    assert 0.4 < flipped[labels == 0].mean() < 0.6


def test_ground_truth_publishes_each_label_once(tmp_path):
    old = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    new = datetime.now(UTC).isoformat()
    pending = tmp_path / "labels.csv"
    pd.DataFrame({"request_id": ["a", "b"], "label": [1, 0], "sent_at": [old, new]}).to_csv(
        pending, index=False
    )
    args = ground_truth.parse_args(
        ["--labels", str(pending), "--delay-minutes", "10", "--uri", str(tmp_path / "gt")]
    )
    published: set[str] = set()
    assert ground_truth.run_once(args, published) == 1
    assert ground_truth.run_once(args, published) == 0  # déjà publié
    files = list((tmp_path / "gt").glob("labels-*.csv"))
    assert len(files) == 1 and list(pd.read_csv(files[0])["request_id"]) == ["a"]


def test_degradation_needs_enough_labels():
    ref = {"roc_auc": 0.80, "cost_per_decision": 0.52}
    bad = {"labeled": 500, "roc_auc": 0.62, "cost_per_decision": 0.90}
    assert monitor.degraded({**bad, "labeled": 10}, ref) == []  # trop peu de labels
    reasons = monitor.degraded(bad, ref)
    assert len(reasons) == 2
    assert monitor.degraded({"labeled": 500, "roc_auc": 0.79, "cost_per_decision": 0.55}, ref) == []


def test_archive_keys_are_filtered_by_their_timestamp():
    keys = [
        "predictions/dt=2026-12-31/predictions-150003.csv",
        "predictions/dt=2026-12-31/predictions-153003.csv",
        "predictions/dt=2026-12-31/notes.txt",
    ]
    assert predmon.archive_stamp(keys[1]) == datetime(2026, 12, 31, 15, 30, 3, tzinfo=UTC)
    assert predmon.archive_stamp(keys[2]) is None
    since = datetime(2026, 12, 31, 15, 20, tzinfo=UTC)
    assert predmon.recent_archive_keys(keys, since) == [keys[1]]
