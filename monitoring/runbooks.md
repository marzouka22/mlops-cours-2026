# Runbooks — service de scoring

Une section par alerte de `monitoring/scoring-alerts.yaml`. Chaque section répond à trois
questions : qu'est-ce que ça veut dire, comment confirmer, que faire. Les commandes supposent
les port-forwards du Lab 7 (Prometheus :9090, Grafana :3000) et `make pf`.

## ScoringHighLatency

**Signification** : la latence P95 de `/predict` dépasse 200 ms depuis 5 minutes.

**Confirmer** : dashboard `scoring-overview`, rangée « SLO », panneau P95 ; comparer avec le
RPS et le CPU des pods (rangée « Infra »).

```promql
histogram_quantile(0.95, sum by (revision, le) (rate(ml_inference_latency_seconds_bucket{namespace="scoring"}[5m])))
```

**Agir** :
- Une seule révision lente (canary) : `uv run python monitoring/canary_analysis.py`, puis
  rollback si la décision le demande.
- Toutes les révisions lentes et CPU saturé : vérifier que l'autoscaler a ajouté des pods
  (`kubectl get kpa -n scoring`), augmenter `maxReplicas` ou la limite CPU par un commit.
- Lots très gros (`/predict` avec des centaines d'instances) : voir le client, `MAX_BATCH`.

## ScoringErrorBudgetBurn

**Signification** : le budget d'erreur du SLO de disponibilité (99,5 % de requêtes sans 5xx)
se consomme 14,4 fois (fenêtre 1 h) ou 6 fois (fenêtre 6 h) trop vite. Critique.

**Confirmer** :

```promql
sum by (revision, code) (rate(http_requests_total{namespace="scoring",handler="/predict"}[5m]))
```

Logs dans Grafana (Explore, source Loki) :
`{namespace="scoring", container="kserve-container"} |= "Error"`.

**Agir** :
- Erreurs sur la seule révision canary : rollback immédiat
  (`uv run python -m pipelines.gitops rollback --push`).
- Erreurs partout après un déploiement : revenir à l'image précédente par un commit.
- Pods qui redémarrent (`kubectl get pods -n scoring`) : `kubectl describe pod`, OOMKilled ?

## ScoringDataDrift

**Signification** : le job Evidently (CronJob `scoring-drift`) mesure, sur la dernière heure
de demandes, une distribution d'au moins une variable trop éloignée des données
d'entraînement (PSI > 0,25). La valeur de l'alerte est la part de variables en dérive.

**Confirmer** :
- Dashboard, rangée « Drift » : quelles variables, depuis quand.
- Rapport HTML du dernier run : `aws-lab s3 ls s3://monitoring/drift-reports/`.
- Logs du job : `kubectl logs -n monitoring -l job-name=<dernier job>`.

**Agir** :
- Vérifier d'abord la qualité des données (bug d'un client, changement d'unité) : un drift
  n'est pas toujours un changement de population.
- Changement réel de population : déclencher le ré-entraînement continu (Lab 6), puis
  suivre le canary du nouveau modèle (`monitoring/canary_analysis.py`).
- Faux positif répété : trop peu de demandes (`ml_drift_current_rows`) ou seuil trop bas.

## ScoringPositiveRateShift

**Signification** : le taux de décisions positives (ici : refus de crédit) des 5 dernières
minutes s'écarte de plus de 10 points de celui des 6 dernières heures.

**Confirmer** : dashboard, rangée « Modèle » : taux de refus global et par groupe sensible.
Le score moyen a-t-il bougé aussi ? Si oui : changement des demandes (voir le drift) ; si non :
changement de seuil ou de version (comparer `ml_model_info` par révision).

**Agir** : drift → voir `ScoringDataDrift` ; nouvelle version → analyse du canary ; écart
concentré sur un groupe sensible → prévenir le responsable conformité (Lab 8).

## ScoringNoReplicaAvailable

**Signification** : aucun pod de l'InferenceService `scoring-model` n'est prêt en production.

**Confirmer** : `kubectl get isvc,revisions,pods -n scoring` ; état de l'application Argo CD
`scoring-prod`.

**Agir** : `kubectl describe pod` (image introuvable, sonde en échec, OOMKilled) ; corriger par
un commit (image, ressources) et laisser Argo CD synchroniser.

## ScoringDriftJobStale

**Signification** : le job de drift n'a rien publié dans le Pushgateway depuis 45 minutes :
le drift n'est plus surveillé.

**Confirmer** : `kubectl get cronjob,jobs -n monitoring` ; logs du dernier pod du job.

**Agir** : causes fréquentes : image absente du registry, Secret `s3-credentials` manquant
dans `monitoring`, Loki ou Pushgateway injoignable, ConfigMap `scoring-drift-reference`
absente. Relancer à la main : `kubectl create job --from=cronjob/scoring-drift manual-$(date +%s) -n monitoring`.

## ScoringPredictionDrift

*(Extension drift-predictions.)*

**Signification** : la distribution des scores servis s'écarte de la référence (PSI > 0,25
sur 15 min, confirmé à moitié sur 60 min), ou le taux de refus s'écarte de plus de 15 points
du taux de référence. Signal **précoce et sans label** : il dit que le modèle répond
différemment, pas qu'il se trompe.

**Confirmer** :

```promql
ml_prediction_psi{job="prediction-monitor"}
ml_prediction_positive_rate{job="prediction-monitor"} - on (model) group_left () ml_prediction_positive_rate_reference
```

Croiser avec le drift des entrées (`ScoringDataDrift`, Lab 7) : quelles variables bougent ?
Logs du job : `kubectl logs -n monitoring job/<dernier prediction-monitor>`.

**Agir** :
- Dérive des entrées expliquée (campagne, nouveau canal) : surveiller la vérité terrain qui
  arrive (`ml_live_*`) avant tout ré-entraînement.
- Changement de modèle récent (canary) : comparer les révisions (`canary_analysis.py`).
- Fausse alerte probable : fenêtre peu remplie (`ml_prediction_window_rows`) ou trafic
  atypique de quelques minutes ; ne pas ré-entraîner sur ce seul signal.

## ScoringPerformanceDegradation

*(Extension drift-predictions.)* Critique, `ct_trigger="true"`.

**Signification** : sur au moins 100 demandes dont l'issue est connue (vérité terrain jointe
par `request_id`), la ROC AUC réelle passe sous 0,70 (seuil de promotion de `dataset.yaml`) ou
le coût métier par décision dépasse 1,3 fois la référence (`reference_meta.json`).

**Confirmer** :

```promql
ml_live_roc_auc{job="prediction-monitor"}
ml_live_cost_per_decision{job="prediction-monitor"} / on (model) ml_reference_cost_per_decision
ml_live_labeled_total{job="prediction-monitor"}
```

**Agir** :
- Lancer le ré-entraînement du Lab 6 (webhook CT : `CT_WEBHOOK_URL` du job, ou
  `trigger_ct.py`), sur des données qui incluent la période récente étiquetée.
- La gate de promotion décide : si le challenger ne bat pas le champion, garder le champion
  et escalader (le problème vient peut-être des données, pas du modèle).
- Mettre à jour la référence (`make_reference.py`) après chaque nouveau champion.

## ScoringGroundTruthStale

*(Extension drift-predictions.)*

**Signification** : aucun label publié depuis plus d'une heure (dans la démo ; en production,
le retard normal se compte en semaines et le seuil doit suivre).

**Confirmer** : `ml_live_label_lag_seconds` ; liste des fichiers
`s3://monitoring/ground-truth/` (filer :8888) ; processus `ground_truth.py --watch` actif ?

**Agir** : relancer la publication de la vérité terrain ; tant qu'elle manque, seule
l'alerte `ScoringPredictionDrift` protège le service.
