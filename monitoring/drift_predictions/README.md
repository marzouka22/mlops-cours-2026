# Extension `drift-predictions` — drift sur les prédictions ★★★

Surveiller ce que le modèle **répond** et ce qu'il **vaut réellement**, pas seulement ce qu'il
reçoit (Lab 7). Décision et compromis : [ADR-0002](../../docs/adr/0002-drift-predictions.md).

```text
traffic.py ──X-Request-ID──► API (KServe) ──journal JSON (request_id, ts, score, décision)──► Loki
    │                                                                                          │
    └─ labels.csv (issue réelle) ─► ground_truth.py (retard simulé) ─► s3://monitoring/ground-truth
                                                                                               │
CronJob prediction-monitor (5 min) ◄── Loki (fenêtres 15 / 60 min) + S3 (archive, labels) ◄────┘
   ├─ archive  s3://monitoring/predictions/dt=AAAA-MM-JJ/…
   ├─ PSI Evidently des scores et des décisions vs reference_scores.csv
   ├─ jointure par request_id -> ROC AUC et coût métier réels
   └─ Pushgateway -> Prometheus -> ScoringPredictionDrift / ScoringPerformanceDegradation
                                    (prediction-alerts.yaml)       └─► webhook CT du Lab 6
```

| Fichier | Rôle |
|---|---|
| `predmon.py` | Fonctions pures : lecture du journal, fenêtres, PSI, Evidently, jointure, ROC AUC, coût |
| `make_reference.py` | Scores du champion sur `test.csv` -> `reference_scores.csv`, `reference_meta.json` |
| `ground_truth.py` | Publie sur S3 les labels « mûrs » (retard simulé) |
| `monitor.py` | Le job : archive, drift des prédictions, performance réelle, métriques, webhook CT |
| `Dockerfile`, `../prediction-monitor-cronjob.yaml` | Image et CronJob (toutes les 5 min) |
| `../prediction-alerts.yaml`, `../runbooks.md` | Alertes distinctes et leurs runbooks |
| `../../tests/test_drift_predictions.py` | Tests (sans cluster) |

Métriques poussées (job `prediction-monitor`) : `ml_prediction_psi{window,signal}`,
`ml_prediction_drift_detected`, `ml_prediction_positive_rate{window}`,
`ml_prediction_positive_rate_reference`, `ml_live_labeled_total`, `ml_live_roc_auc`,
`ml_live_cost_per_decision`, `ml_live_bad_rate`, `ml_reference_roc_auc`,
`ml_reference_cost_per_decision`, `ml_live_label_lag_seconds`.

## Démo (résumé)

1. Trafic normal avec vérité terrain : `traffic.py --labels-out /tmp/labels.csv` +
   `ground_truth.py --labels /tmp/labels.csv --delay-minutes 10 --watch 60`.
2. Dérive injectée : `traffic.py --mode drift --drift age=0.6 --drift credit_amount=2.5
   --concept-drift 0.4 --labels-out /tmp/labels.csv`.
3. Quelques minutes plus tard : `ScoringPredictionDrift` (scores et refus) se déclenche, alors
   que la performance réelle est encore celle d'avant (labels en retard).
4. Dix minutes plus tard, les labels de la période dérivée arrivent : ROC AUC et coût réels se
   dégradent, `ScoringPerformanceDegradation` confirme et peut lancer le ré-entraînement.

Résultats mesurés (31/12/2026) : `ScoringPredictionDrift` notifiée 19 min après le début de la
dérive, `ScoringPerformanceDegradation` 24 min après (coût 0,52 → 0,97, ROC AUC 0,81 → 0,66).
Détails : [rapport de l'extension](../../reports/rapport-extension.md).
