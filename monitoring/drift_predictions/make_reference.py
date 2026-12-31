"""Référence des prédictions : scores, décisions et performance du modèle servi sur test.csv.

À relancer à chaque nouveau champion (le fichier produit est versionné avec le code) :
  uv run python monitoring/drift_predictions/make_reference.py
Sortie : monitoring/drift_predictions/reference_scores.csv (probability, prediction, label)
et reference_meta.json (version du modèle, seuil, ROC AUC et coût de référence).
"""

import json
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.append(str(ROOT))
sys.path.append(str(HERE))
from predmon import live_performance  # noqa: E402

from src.dataset_config import load_config  # noqa: E402


def main(argv=None) -> int:
    cfg = load_config(ROOT / "dataset.yaml")
    model_dir = ROOT / "packaging" / "model"
    meta = json.loads((model_dir / "metadata.json").read_text())
    threshold = float(meta["threshold"])
    df = pd.read_csv(ROOT / "data" / "processed" / "test.csv")
    session = ort.InferenceSession(str(model_dir / "model.onnx"))
    feed = {c: df[[c]].to_numpy(dtype=np.float64) for c in cfg.numeric}
    feed |= {c: df[[c]].fillna("").astype(str).to_numpy(dtype=object) for c in cfg.categorical}
    (proba,) = session.run(["probabilities"], feed)
    ref = pd.DataFrame(
        {
            "probability": proba[:, 1].round(6),
            "prediction": (proba[:, 1] >= threshold).astype(int),
            "label": cfg.encode_target(df[cfg.target]).to_numpy(),
        }
    )
    ref.to_csv(HERE / "reference_scores.csv", index=False)
    perf = live_performance(ref, cfg.cost_false_negative, cfg.cost_false_positive)
    out = {
        "model_version": str(meta.get("model_version")),
        "threshold": threshold,
        "rows": len(ref),
        "positive_rate": float(ref["prediction"].mean()),
        "roc_auc": round(perf["roc_auc"], 4),
        "cost_per_decision": round(perf["cost_per_decision"], 4),
    }
    (HERE / "reference_meta.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
