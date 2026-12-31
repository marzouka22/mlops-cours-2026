"""Extension drift-predictions : surveille ce que le modèle répond et ce qu'il vaut.

Toutes les 5 minutes (CronJob prediction-monitor) :
1. lit dans Loki les prédictions journalisées par l'API (request_id, ts, score, décision) ;
2. les archive sur S3 (s3://monitoring/predictions/dt=AAAA-MM-JJ/…csv) : le journal durable,
   Loki ne gardant que 72 h ;
3. drift des scores et du taux de décision (Evidently, PSI) sur des fenêtres glissantes
   (WINDOWS, en minutes) contre la référence (scores du modèle sur test.csv) ;
4. jointure avec la vérité terrain arrivée sur S3 (LABELS_URI) par request_id, sur les
   LOOKBACK_HOURS dernières heures d'archive : ROC AUC et coût métier réels ;
5. pousse les métriques vers le Pushgateway (job prediction-monitor) ; les alertes sont dans
   monitoring/prediction-alerts.yaml. Si la performance réelle se dégrade et que
   CT_WEBHOOK_URL est renseigné, appelle le ré-entraînement du Lab 6.
"""

import io
import json
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pandas as pd
from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.append(str(ROOT))
sys.path.append(str(HERE))
import predmon  # noqa: E402

from src.dataset_config import load_config  # noqa: E402

env = os.environ.get
MODEL_NAME = env("MODEL_NAME", "scoring-model")
LOKI_URL = env("LOKI_URL", "http://loki.monitoring:3100")
LOKI_QUERY = env(
    "LOKI_QUERY", '{namespace="scoring", container="kserve-container"} |= `"event":"prediction"`'
)
WINDOWS = [int(w) for w in env("WINDOWS", "15,60").split(",")]
MIN_ROWS = int(env("MIN_ROWS", "200"))  # en dessous, le PSI n'est pas fiable : on attend
MAX_ROWS = int(env("MAX_ROWS", "100000"))  # 60 min à 20 req/s = 72 000 lignes
ARCHIVE_MINUTES = float(env("ARCHIVE_MINUTES", "10"))  # > période du CronJob (5 min)
DRIFT_THRESHOLD = float(env("DRIFT_THRESHOLD", "0.25"))
REFERENCE_PATH = env("REFERENCE_PATH", str(HERE / "reference_scores.csv"))
REFERENCE_META = env("REFERENCE_META", str(HERE / "reference_meta.json"))
PREDICTIONS_URI = env("PREDICTIONS_URI", "s3://monitoring/predictions")
LABELS_URI = env("LABELS_URI", "s3://monitoring/ground-truth")
LOOKBACK_HOURS = float(env("LOOKBACK_HOURS", "6"))
MIN_LABELS = int(env("MIN_LABELS", "100"))
PUSHGATEWAY_URL = env("PUSHGATEWAY_URL", "prometheus-pushgateway.monitoring:9091")
PUSH_JOB = env("PUSH_JOB", "prediction-monitor")
CT_WEBHOOK_URL = env("CT_WEBHOOK_URL", "")
CT_WEBHOOK_TOKEN = env("CT_WEBHOOK_TOKEN", "")
PERF_MAX_COST_RATIO = float(env("PERF_MAX_COST_RATIO", "1.3"))  # coût réel / coût de référence
PERF_MIN_AUC = float(env("PERF_MIN_AUC", "0.70"))  # promotion_threshold de dataset.yaml

cfg = load_config(env("DATASET_CONFIG", str(ROOT / "dataset.yaml")))


# --- Lecture / écriture -----------------------------------------------------------------
def fetch_from_loki(minutes: int) -> pd.DataFrame:
    end_ns = time.time_ns()
    start_ns = end_ns - minutes * 60 * 10**9
    lines: list[str] = []
    with httpx.Client(base_url=LOKI_URL, timeout=30.0) as client:
        while len(lines) < MAX_ROWS:
            r = client.get(
                "/loki/api/v1/query_range",
                params={
                    "query": LOKI_QUERY,
                    "start": start_ns,
                    "end": end_ns,
                    "limit": 5000,
                    "direction": "backward",
                },
            )
            r.raise_for_status()
            entries = [v for s in r.json()["data"]["result"] for v in s["values"]]
            if not entries:
                break
            lines += [line for _, line in entries]
            end_ns = min(int(ts) for ts, _ in entries) - 1
            if len(entries) < 5000:
                break
    if len(lines) >= MAX_ROWS:
        print(f"Attention : MAX_ROWS={MAX_ROWS} atteint, la plus longue fenêtre est tronquée")
    return predmon.parse_prediction_lines(lines)


def s3():
    import boto3

    return boto3.client("s3")


def list_keys(uri: str, prefix_extra: str = "") -> list[str]:
    u = urlparse(uri)
    prefix = f"{u.path.strip('/')}/{prefix_extra}".lstrip("/")
    keys, token = [], None
    client = s3()
    while True:
        kwargs = {"Bucket": u.netloc, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        try:
            page = client.list_objects_v2(**kwargs)
        except client.exceptions.NoSuchBucket:
            return []
        keys += [o["Key"] for o in page.get("Contents", [])]
        if not page.get("IsTruncated"):
            return keys
        token = page["NextContinuationToken"]


def read_csvs(uri: str, keys: list[str]) -> pd.DataFrame:
    bucket = urlparse(uri).netloc
    client = s3()
    frames = [
        pd.read_csv(io.BytesIO(client.get_object(Bucket=bucket, Key=k)["Body"].read()))
        for k in keys
    ]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def archive(predictions: pd.DataFrame, stamp: datetime) -> str | None:
    """Archive incrémentale : seulement les ARCHIVE_MINUTES dernières minutes (le chevauchement
    entre deux passages est dédupliqué par request_id à la relecture)."""
    predictions = predmon.window(predictions, ARCHIVE_MINUTES, stamp)
    if predictions.empty or not PREDICTIONS_URI:
        return None
    u = urlparse(PREDICTIONS_URI)
    client = s3()
    try:
        client.head_bucket(Bucket=u.netloc)
    except client.exceptions.ClientError:
        client.create_bucket(Bucket=u.netloc)
    key = f"{u.path.strip('/')}/dt={stamp:%Y-%m-%d}/predictions-{stamp:%H%M%S}.csv".lstrip("/")
    buf = io.StringIO()
    predictions.assign(ts=predictions["ts"].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")).to_csv(
        buf, index=False
    )
    client.put_object(
        Bucket=u.netloc, Key=key, Body=buf.getvalue().encode(), ContentType="text/csv"
    )
    return f"s3://{u.netloc}/{key}"


def archived_predictions(now: datetime) -> pd.DataFrame:
    """Archive S3 des LOOKBACK_HOURS dernières heures, dédupliquée. Seuls les objets écrits
    dans cette période (plus une marge) sont lus, pas toute la journée."""
    since = now - timedelta(hours=LOOKBACK_HOURS)
    days = sorted({d.strftime("%Y-%m-%d") for d in (since, now)})
    keys = [k for d in days for k in list_keys(PREDICTIONS_URI, f"dt={d}/")]
    keys = predmon.recent_archive_keys(keys, since - timedelta(minutes=ARCHIVE_MINUTES))
    df = read_csvs(PREDICTIONS_URI, keys)
    if df.empty:
        return df
    df = predmon.normalize_predictions(df)
    return df[df["ts"] >= since]


# --- Métriques --------------------------------------------------------------------------
def push(
    drift: dict[int, dict],
    rates: dict[int, float],
    counts: dict[int, int],
    ref_meta: dict,
    perf: dict,
    lag: float | None,
):
    registry = CollectorRegistry()
    m = {"model": MODEL_NAME}
    psi = Gauge(
        "ml_prediction_psi",
        "PSI des scores servis vs référence",
        ["model", "window", "signal"],
        registry=registry,
    )
    detected = Gauge(
        "ml_prediction_drift_detected",
        "1 si le test Evidently échoue",
        ["model", "window", "signal"],
        registry=registry,
    )
    rate = Gauge(
        "ml_prediction_positive_rate",
        "Taux de décision positive (refus) sur la fenêtre",
        ["model", "window"],
        registry=registry,
    )
    rows = Gauge(
        "ml_prediction_window_rows",
        "Prédictions dans la fenêtre",
        ["model", "window"],
        registry=registry,
    )
    for w, n in counts.items():
        rows.labels(window=f"{w}m", **m).set(n)
    for w, r in rates.items():
        rate.labels(window=f"{w}m", **m).set(r)
    for w, res in drift.items():
        for signal, col in (("score", "probability"), ("decision", "prediction")):
            psi.labels(window=f"{w}m", signal=signal, **m).set(res[col]["score"])
            detected.labels(window=f"{w}m", signal=signal, **m).set(int(res[col]["drift"]))
    Gauge(
        "ml_prediction_positive_rate_reference",
        "Taux de refus de référence (test.csv)",
        ["model"],
        registry=registry,
    ).labels(**m).set(ref_meta["positive_rate"])
    Gauge("ml_prediction_drift_threshold", "Seuil de PSI", ["model"], registry=registry).labels(
        **m
    ).set(DRIFT_THRESHOLD)
    Gauge(
        "ml_live_labeled_total",
        "Prédictions étiquetées (vérité terrain jointe)",
        ["model"],
        registry=registry,
    ).labels(**m).set(perf.get("labeled", 0))
    if perf.get("labeled", 0):
        Gauge(
            "ml_live_roc_auc",
            "ROC AUC réelle sur les demandes étiquetées",
            ["model"],
            registry=registry,
        ).labels(**m).set(perf["roc_auc"])
        Gauge(
            "ml_live_cost_per_decision",
            "Coût métier réel par décision",
            ["model"],
            registry=registry,
        ).labels(**m).set(perf["cost_per_decision"])
        Gauge("ml_live_bad_rate", "Taux de défaut constaté", ["model"], registry=registry).labels(
            **m
        ).set(perf["bad_rate"])
    Gauge(
        "ml_reference_roc_auc", "ROC AUC de référence (test.csv)", ["model"], registry=registry
    ).labels(**m).set(ref_meta["roc_auc"])
    Gauge(
        "ml_reference_cost_per_decision",
        "Coût par décision de référence",
        ["model"],
        registry=registry,
    ).labels(**m).set(ref_meta["cost_per_decision"])
    if lag is not None:
        Gauge(
            "ml_live_label_lag_seconds", "Âge du label le plus récent", ["model"], registry=registry
        ).labels(**m).set(lag)
    push_to_gateway(PUSHGATEWAY_URL, job=PUSH_JOB, registry=registry)
    print(f"Métriques poussées vers {PUSHGATEWAY_URL} (job={PUSH_JOB})")


def degraded(perf: dict, ref_meta: dict) -> list[str]:
    if perf.get("labeled", 0) < MIN_LABELS:
        return []
    reasons = []
    if perf["roc_auc"] == perf["roc_auc"] and perf["roc_auc"] < PERF_MIN_AUC:
        reasons.append(f"ROC AUC réelle {perf['roc_auc']:.3f} < {PERF_MIN_AUC}")
    if perf["cost_per_decision"] > PERF_MAX_COST_RATIO * ref_meta["cost_per_decision"]:
        reasons.append(
            f"coût réel {perf['cost_per_decision']:.3f}"
            f" > {PERF_MAX_COST_RATIO} x {ref_meta['cost_per_decision']:.3f}"
        )
    return reasons


def trigger_ct(reasons: list[str], perf: dict) -> None:
    body = {
        "source": "prediction-monitor",
        "model": MODEL_NAME,
        "dataset": cfg.name,
        "reason": "; ".join(reasons),
        "live_performance": perf,
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    headers = {"Authorization": f"Bearer {CT_WEBHOOK_TOKEN}"} if CT_WEBHOOK_TOKEN else {}
    r = httpx.post(CT_WEBHOOK_URL, json=body, headers=headers, timeout=30.0)
    print(f"Webhook CT {CT_WEBHOOK_URL} -> HTTP {r.status_code} {r.text[:300]}")


def main() -> int:
    now = datetime.now(UTC)
    reference = pd.read_csv(REFERENCE_PATH)
    ref_meta = json.loads(Path(REFERENCE_META).read_text())
    current = fetch_from_loki(max(WINDOWS))
    print(f"Prédictions lues dans Loki ({max(WINDOWS)} min) : {len(current)}")
    uri = archive(current, now)
    if uri:
        print(f"Archive : {uri}")

    drift, rates, counts = {}, {}, {}
    print(
        f"\n{'fenêtre':>8} {'n':>6} {'PSI score':>10} {'PSI décision':>13} {'refus':>7}"
        f"  (réf. {ref_meta['positive_rate']:.1%})"
    )
    for w in WINDOWS:
        sub = predmon.window(current, w, now)
        counts[w] = len(sub)
        if len(sub) < MIN_ROWS:
            print(f"{w:>6} m {len(sub):>6}  moins de {MIN_ROWS} prédictions : pas de verdict")
            continue
        rates[w] = float(sub["prediction"].astype(int).mean())
        drift[w] = predmon.evidently_drift(reference, sub, DRIFT_THRESHOLD)
        flag = (
            " DÉRIVE" if drift[w]["probability"]["drift"] or drift[w]["prediction"]["drift"] else ""
        )
        print(
            f"{w:>6} m {len(sub):>6} {drift[w]['probability']['score']:>10.3f}"
            f" {drift[w]['prediction']['score']:>13.3f} {rates[w]:>7.1%}{flag}"
        )

    perf, lag = {"labeled": 0}, None
    if LABELS_URI:
        labels = read_csvs(LABELS_URI, list_keys(LABELS_URI))
        if not labels.empty:
            sent = pd.to_datetime(labels["sent_at"], utc=True, errors="coerce")
            lag = (now - sent.max()).total_seconds()
            history = archived_predictions(now)
            joined = predmon.join_ground_truth(history, labels) if not history.empty else history
            perf = predmon.live_performance(
                joined, cfg.cost_false_negative, cfg.cost_false_positive
            )
    if perf.get("labeled", 0):
        print(
            f"\nVérité terrain : {perf['labeled']} demandes étiquetées"
            f" · ROC AUC {perf['roc_auc']:.3f}"
            f" (réf. {ref_meta['roc_auc']:.3f}) · coût/décision {perf['cost_per_decision']:.3f}"
            f" (réf. {ref_meta['cost_per_decision']:.3f}) · défauts {perf['bad_rate']:.1%}"
        )
    else:
        print("\nVérité terrain : aucune demande étiquetée pour l'instant")

    if PUSHGATEWAY_URL:
        push(drift, rates, counts, ref_meta, perf, lag)
    reasons = degraded(perf, ref_meta)
    if reasons:
        print("DÉGRADATION DE PERFORMANCE : " + "; ".join(reasons))
        if CT_WEBHOOK_URL:
            trigger_ct(reasons, perf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
