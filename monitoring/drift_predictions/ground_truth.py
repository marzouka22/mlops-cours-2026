"""Vérité terrain différée (simulée) : publie sur S3 les issues des demandes « mûres ».

Pour un crédit, on ne sait qu'après des mois si l'emprunteur rembourse. Ici, le générateur de
trafic (monitoring/traffic.py --labels-out) note l'issue de chaque demande ; ce script ne la
publie qu'une fois le retard écoulé (--delay-minutes), comme un système métier qui remonterait
les défauts constatés. Chaque publication est un nouveau fichier :
  s3://monitoring/ground-truth/labels-<horodatage>.csv  (request_id, label, sent_at)

  uv run python monitoring/drift_predictions/ground_truth.py --labels /tmp/labels.csv \
      --delay-minutes 10 --watch 60
"""

import argparse
import io
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))
from predmon import due_labels  # noqa: E402


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--labels", required=True, help="CSV écrit par traffic.py --labels-out")
    p.add_argument("--delay-minutes", type=float, default=10.0, help="retard simulé")
    p.add_argument("--uri", default=os.getenv("LABELS_URI", "s3://monitoring/ground-truth"))
    p.add_argument("--watch", type=float, default=0, help="republier toutes les N s (0 = une fois)")
    return p.parse_args(argv)


def publish(df: pd.DataFrame, uri: str, stamp: str) -> str:
    name = f"labels-{stamp}.csv"
    if uri.startswith("s3://"):
        import boto3

        u = urlparse(uri)
        s3 = boto3.client("s3")
        try:
            s3.head_bucket(Bucket=u.netloc)
        except s3.exceptions.ClientError:
            s3.create_bucket(Bucket=u.netloc)
        key = f"{u.path.strip('/')}/{name}".lstrip("/")
        buf = io.StringIO()
        df.to_csv(buf, index=False)
        s3.put_object(
            Bucket=u.netloc, Key=key, Body=buf.getvalue().encode(), ContentType="text/csv"
        )
        return f"s3://{u.netloc}/{key}"
    Path(uri).mkdir(parents=True, exist_ok=True)
    df.to_csv(Path(uri) / name, index=False)
    return str(Path(uri) / name)


def run_once(args, published: set[str]) -> int:
    if not Path(args.labels).exists():
        print(f"{args.labels} absent : rien à publier pour l'instant")
        return 0
    labels = pd.read_csv(args.labels)
    ready = due_labels(labels, args.delay_minutes)
    ready = ready[~ready["request_id"].isin(published)]
    if ready.empty:
        print(
            f"Aucun nouveau label mûr ({len(labels)} en attente, retard {args.delay_minutes:g} min)"
        )
        return 0
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    uri = publish(ready[["request_id", "label", "sent_at"]], args.uri, stamp)
    published.update(ready["request_id"])
    print(f"{len(ready)} labels publiés -> {uri} (taux de défaut {ready['label'].mean():.1%})")
    return len(ready)


def main(argv=None) -> int:
    args = parse_args(argv)
    published: set[str] = set()
    while True:
        run_once(args, published)
        if not args.watch:
            return 0
        time.sleep(args.watch)


if __name__ == "__main__":
    raise SystemExit(main())
