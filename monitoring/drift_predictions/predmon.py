"""Extension drift-predictions : fonctions pures (testées sans cluster).

Trois familles de signaux, du plus rapide au plus sûr :
1. distribution des scores servis (PSI, Evidently) : disponible tout de suite, sans label ;
2. taux de décision « positive » (refus) : idem, lisible par le métier ;
3. performance réelle (ROC AUC, coût métier) : seulement quand la vérité terrain arrive,
   des semaines ou des mois plus tard pour un crédit (ici : simulée avec retard).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

PREDICTION_COLUMNS = ["request_id", "ts", "model_version", "probability", "prediction"]


# --- Journal des prédictions -----------------------------------------------------------
def parse_prediction_lines(lines: list[str]) -> pd.DataFrame:
    """Lignes JSON de l'API (event=prediction) -> une ligne par demande, sans les features.

    Les lignes sans request_id (API antérieure à l'extension) ou illisibles sont ignorées.
    """
    rows = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") != "prediction" or not event.get("request_id"):
            continue
        rows.append({c: event.get(c) for c in PREDICTION_COLUMNS})
    df = pd.DataFrame(rows, columns=PREDICTION_COLUMNS)
    return normalize_predictions(df)


def normalize_predictions(df: pd.DataFrame) -> pd.DataFrame:
    """Types stables + une seule ligne par request_id (la plus récente)."""
    out = df.copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True, errors="coerce")
    out["probability"] = pd.to_numeric(out["probability"], errors="coerce")
    out["prediction"] = pd.to_numeric(out["prediction"], errors="coerce").astype("Int64")
    out["model_version"] = out["model_version"].astype("string")
    out = out.dropna(subset=["request_id", "ts", "probability"])
    return out.sort_values("ts").drop_duplicates("request_id", keep="last").reset_index(drop=True)


def window(df: pd.DataFrame, minutes: int, now: datetime | None = None) -> pd.DataFrame:
    """Les prédictions des `minutes` dernières minutes (fenêtre glissante)."""
    now = now or datetime.now(UTC)
    return df[df["ts"] >= now - timedelta(minutes=minutes)]


def archive_stamp(key: str) -> datetime | None:
    """Horodatage d'un objet d'archive `.../dt=AAAA-MM-JJ/predictions-HHMMSS.csv` (UTC)."""
    try:
        day = key.split("dt=", 1)[1].split("/", 1)[0]
        hms = key.rsplit("predictions-", 1)[1].removesuffix(".csv")
        return datetime.strptime(f"{day} {hms}", "%Y-%m-%d %H%M%S").replace(tzinfo=UTC)
    except (IndexError, ValueError):
        return None


def recent_archive_keys(keys: list[str], since: datetime) -> list[str]:
    """Les archives écrites depuis `since` : on ne relit pas toute la journée à chaque passage."""
    return [k for k in keys if (stamp := archive_stamp(k)) is not None and stamp >= since]


# --- Drift des scores et des décisions --------------------------------------------------
def psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Population Stability Index sur des déciles de la référence (même convention que
    l'analyse du canary du Lab 7). < 0,1 stable · 0,1-0,25 à surveiller · > 0,25 dérive."""
    reference = np.asarray(reference, dtype=float)
    current = np.asarray(current, dtype=float)
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    ref = np.histogram(reference, edges)[0] / len(reference)
    cur = np.histogram(current, edges)[0] / len(current)
    ref, cur = np.clip(ref, 1e-4, None), np.clip(cur, 1e-4, None)
    return float(np.sum((cur - ref) * np.log(cur / ref)))


def evidently_drift(
    reference: pd.DataFrame, current: pd.DataFrame, threshold: float = 0.25
) -> dict[str, dict]:
    """Drift Evidently (PSI) sur la colonne `probability` et la décision `prediction`.

    Renvoie {colonne: {"score": psi, "drift": bool}}. Le verdict est celui du test Evidently.
    """
    from evidently import DataDefinition, Dataset, Report
    from evidently.presets import DataDriftPreset

    cols = ["probability", "prediction"]
    ref = reference[cols].assign(prediction=reference["prediction"].astype(int).astype(str))
    cur = current[cols].assign(prediction=current["prediction"].astype(int).astype(str))
    definition = DataDefinition(
        numerical_columns=["probability"], categorical_columns=["prediction"]
    )
    report = Report(
        [DataDriftPreset(columns=cols, method="psi", threshold=threshold)], include_tests=True
    )
    snapshot = report.run(
        Dataset.from_pandas(cur, data_definition=definition),
        Dataset.from_pandas(ref, data_definition=definition),
    )
    result = snapshot.dict()
    scores = {
        m["config"]["column"]: float(m["value"])
        for m in result["metrics"]
        if m["config"]["type"].endswith(":ValueDrift")
    }
    failed = {
        t["metric_config"]["params"]["column"]
        for t in result["tests"]
        if t["metric_config"]["params"]["type"].endswith(":ValueDrift") and t["status"] == "FAIL"
    }
    return {c: {"score": scores.get(c, float("nan")), "drift": c in failed} for c in cols}


# --- Vérité terrain différée --------------------------------------------------------------
def due_labels(labels: pd.DataFrame, delay_minutes: float, now: datetime | None = None):
    """Labels « constatés » : envoyés il y a plus de `delay_minutes` (retard simulé)."""
    now = now or datetime.now(UTC)
    sent = pd.to_datetime(labels["sent_at"], utc=True, errors="coerce")
    return labels[sent <= now - timedelta(minutes=delay_minutes)]


def join_ground_truth(predictions: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    """Jointure par identifiant : seules les demandes dont l'issue est connue."""
    lab = labels[["request_id", "label"]].drop_duplicates("request_id", keep="last")
    joined = predictions.merge(lab, on="request_id", how="inner")
    joined["label"] = pd.to_numeric(joined["label"], errors="coerce").astype(int)
    return joined


def roc_auc(y_true, scores) -> float:
    """ROC AUC par les rangs (Mann-Whitney), sans scikit-learn : NaN si une seule classe."""
    y = np.asarray(y_true, dtype=int)
    s = np.asarray(scores, dtype=float)
    pos, neg = int(y.sum()), int(len(y) - y.sum())
    if pos == 0 or neg == 0:
        return float("nan")
    ranks = pd.Series(s).rank(method="average").to_numpy()
    return float((ranks[y == 1].sum() - pos * (pos + 1) / 2) / (pos * neg))


def live_performance(joined: pd.DataFrame, cost_fn: float, cost_fp: float) -> dict[str, float]:
    """Performance réelle sur les demandes étiquetées (métrique primaire + coût métier)."""
    n = len(joined)
    if n == 0:
        return {"labeled": 0}
    y = joined["label"].to_numpy(dtype=int)
    d = joined["prediction"].to_numpy(dtype=int)
    fn = int(((y == 1) & (d == 0)).sum())
    fp = int(((y == 0) & (d == 1)).sum())
    tp = int(((y == 1) & (d == 1)).sum())
    return {
        "labeled": n,
        "roc_auc": roc_auc(y, joined["probability"]),
        "cost_per_decision": (fn * cost_fn + fp * cost_fp) / n,
        "recall": tp / max(int(y.sum()), 1),
        "bad_rate": float(y.mean()),
    }
