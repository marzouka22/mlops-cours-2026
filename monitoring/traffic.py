# Fichier : monitoring/traffic.py
"""Générateur de trafic pour l'API de scoring : normal, puis dérivé (drift).

Les demandes sont de vraies lignes de data/processed/test.csv (colonnes lues dans
dataset.yaml), tirées au hasard. En mode « drift », des variables sont déformées pour
simuler un changement de population :
  - numérique  : COLONNE=FACTEUR multiplie la colonne (ex. 0.6 = valeurs 40 % plus basses) ;
  - catégorielle : COLONNE=VALEUR remplace toutes les valeurs par VALEUR.
Sans --drift, toutes les variables numériques sont multipliées par --factor.

Exemples (depuis la racine du repo) :
  uv run python monitoring/traffic.py --url http://localhost:8000 --duration 60
  uv run python monitoring/traffic.py --mode drift --duration 300
  uv run python monitoring/traffic.py --mode drift --drift age=0.6 --drift credit_amount=2.5
Par défaut, l'URL et l'en-tête Host viennent de SCORING_URL et ISVC_HOST (Lab 5).

Extension drift-predictions : chaque demande porte un en-tête X-Request-ID. Avec
--labels-out, le générateur note la vérité terrain de chaque demande envoyée (la cible de
test.csv), publiée plus tard par monitoring/drift_predictions/ground_truth.py pour simuler
des défauts de paiement constatés avec retard. --concept-drift P fait passer une part P des
bons payeurs en mauvais payeurs (le monde change, pas seulement les entrées).
"""

import argparse
import os
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
from src.dataset_config import load_config  # noqa: E402


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default=os.getenv("SCORING_URL", "http://localhost:30080"))
    p.add_argument(
        "--host-header",
        default=os.getenv("ISVC_HOST", ""),
        help="en-tête Host (passerelle Kourier) ; vide = aucun",
    )
    p.add_argument("--mode", choices=["normal", "drift"], default="normal")
    p.add_argument(
        "--drift",
        action="append",
        default=[],
        metavar="COLONNE=VALEUR",
        help="déformation d'une colonne (répétable)",
    )
    p.add_argument(
        "--factor",
        type=float,
        default=1.5,
        help="facteur appliqué aux colonnes numériques si --drift est absent",
    )
    p.add_argument("--rps", type=float, default=20.0, help="requêtes par seconde visées")
    p.add_argument("--duration", type=float, default=300.0, help="secondes (0 = sans fin)")
    p.add_argument("--batch", type=int, default=1, help="demandes par requête")
    p.add_argument("--data", default=str(ROOT / "data" / "processed" / "test.csv"))
    p.add_argument("--save", help="écrire les demandes envoyées dans ce CSV")
    p.add_argument(
        "--labels-out",
        help="ajouter à ce CSV la vérité terrain de chaque demande (request_id, label, sent_at)",
    )
    p.add_argument(
        "--concept-drift",
        type=float,
        default=0.0,
        help="part des bons payeurs devenus mauvais payeurs (0 à 1, vérité terrain simulée)",
    )
    p.add_argument("--seed", type=int, default=42)
    return p.parse_args(argv)


def load_requests(cfg, path: str) -> pd.DataFrame:
    """Les features de test.csv, dans l'ordre de dataset.yaml (cible et id ignorés)."""
    df = pd.read_csv(path)
    missing = [c for c in cfg.features if c not in df.columns]
    if missing:
        raise SystemExit(f"Colonnes absentes de {path} : {missing}")
    return df[cfg.features]


def load_labels(cfg, path: str) -> pd.Series | None:
    """Vérité terrain (1 = classe positive) alignée sur load_requests, ou None sans cible."""
    df = pd.read_csv(path)
    return cfg.encode_target(df[cfg.target]) if cfg.target in df.columns else None


def simulate_labels(labels: pd.Series, concept_drift: float, rng) -> pd.Series:
    """Concept drift : une part des négatifs (bons payeurs) devient positive."""
    if concept_drift <= 0:
        return labels
    flip = (labels == 0) & (rng.random(len(labels)) < concept_drift)
    return labels.where(~flip, 1)


def append_labels(path: str, ids: list[str], labels: pd.Series) -> None:
    sent_at = datetime.now(UTC).isoformat(timespec="milliseconds")
    out = pd.DataFrame({"request_id": ids, "label": labels.to_numpy(), "sent_at": sent_at})
    out.to_csv(path, mode="a", index=False, header=not Path(path).exists())


def drift_spec(cfg, args) -> dict[str, str]:
    if args.mode == "normal":
        return {}
    if not args.drift:
        return {c: str(args.factor) for c in cfg.numeric}
    spec = dict(item.split("=", 1) for item in args.drift)
    unknown = [c for c in spec if c not in cfg.features]
    if unknown:
        raise SystemExit(f"--drift : colonnes inconnues dans dataset.yaml : {unknown}")
    return spec


def apply_drift(cfg, df: pd.DataFrame, spec: dict[str, str]) -> pd.DataFrame:
    out = df.copy()
    for col, value in spec.items():
        if col in cfg.numeric:
            shifted = out[col] * float(value)
            # Une colonne entière (âge, durée...) reste entière : la dérive reste plausible
            integer = bool((df[col].dropna() % 1 == 0).all())
            out[col] = shifted.round() if integer else shifted
        else:
            out[col] = value
    return out


def to_instances(df: pd.DataFrame) -> list[dict]:
    """NaN -> null (valeur manquante acceptée par l'API) ; types JSON natifs."""
    clean = df.astype(object).where(df.notna(), None)
    return clean.to_dict("records")


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config(ROOT / "dataset.yaml")
    pool = load_requests(cfg, args.data)
    truth = load_labels(cfg, args.data) if args.labels_out else None
    if args.labels_out and truth is None:
        raise SystemExit(f"--labels-out : colonne cible {cfg.target} absente de {args.data}")
    spec = drift_spec(cfg, args)
    rng = np.random.default_rng(args.seed)
    url = args.url.rstrip("/") + "/predict"
    headers = {"Host": args.host_header} if args.host_header else {}
    print(
        f"Trafic {args.mode} -> {url} ({args.rps:g} req/s, lot de {args.batch})"
        + (f" · dérive : {spec}" if spec else "")
    )

    sent = errors = positives = 0
    scores: list[float] = []
    saved: list[pd.DataFrame] = []
    start = last_report = time.monotonic()
    period = 1.0 / args.rps
    with httpx.Client(headers=headers, timeout=5.0) as client:
        try:
            while args.duration <= 0 or time.monotonic() - start < args.duration:
                tick = time.monotonic()
                idx = rng.integers(0, len(pool), size=args.batch)
                batch = apply_drift(cfg, pool.iloc[idx], spec)
                base = uuid.uuid4().hex
                try:
                    r = client.post(
                        url,
                        json={"instances": to_instances(batch)},
                        headers={"X-Request-ID": base},
                    )
                    r.raise_for_status()
                    if truth is not None:
                        ids = (
                            [base]
                            if args.batch == 1
                            else [f"{base}-{i}" for i in range(args.batch)]
                        )
                        labels = simulate_labels(truth.iloc[idx], args.concept_drift, rng)
                        append_labels(args.labels_out, ids, labels)
                    preds = r.json()["predictions"]
                    sent += len(preds)
                    positives += sum(p["prediction"] for p in preds)
                    scores += [p["probability"] for p in preds]
                    if args.save:
                        saved.append(batch)
                except (httpx.HTTPError, KeyError, ValueError) as e:
                    errors += 1
                    if errors <= 3:
                        print(f"  erreur : {e}")
                if time.monotonic() - last_report >= 10:
                    last_report = time.monotonic()
                    print(
                        f"  {time.monotonic() - start:5.0f} s · {sent} demandes · {errors} erreurs"
                        f" · « {cfg.positive_class} » {positives / max(sent, 1):.1%}"
                    )
                time.sleep(max(0.0, period - (time.monotonic() - tick)))
        except KeyboardInterrupt:
            pass

    print(
        f"Terminé : {sent} demandes, {errors} requêtes en erreur, "
        f"taux de décision « {cfg.positive_class} » {positives / max(sent, 1):.1%}, "
        f"score moyen {np.mean(scores) if scores else float('nan'):.3f}"
    )
    if args.save and saved:
        pd.concat(saved).to_csv(args.save, index=False)
        print(f"Demandes enregistrées dans {args.save}")
    return 0 if sent else 1


if __name__ == "__main__":
    raise SystemExit(main())
