# Rapport — Lab 7 : monitoring du modèle de scoring

Binôme : Salim Marzouka · Repo `marzouka22/mlops-cours-2026` · 28-29 décembre 2026.
Production pendant le lab : InferenceService `scoring-model` (namespace `scoring`), images
`ghcr.io/marzouka22/mlops-cours-2026/scoring-api:2.1.10` puis `2.1.13`, modèle MLflow
`scoring-model` v14 (seuil 0,3182).

## 1. Architecture déployée

```text
                 trafic (traffic.py, 20 req/s)
                          │  Host: scoring-model-predictor.scoring.example.com
                          ▼
   Kourier :30080 ──► KServe / Knative : révisions scoring-model-predictor-000NN
                          │  (API FastAPI instrumentée : /predict, /metrics, journal JSON)
          ┌───────────────┼──────────────────────────────┐
          │ /metrics      │ stdout (1 ligne JSON/prédiction)
          ▼               ▼
   PodMonitor        Alloy ──► Loki (72 h de rétention) ◄── CronJob scoring-drift (15 min)
   (label revision)                                        │  référence = train.csv (DVC, S3)
          │                                                │  Evidently PSI par variable
          ▼                                                ▼
   Prometheus ◄──────────────────────────────── Pushgateway (ml_drift_score, ml_drift_share)
     │   │  recording rules + 6 alertes (scoring.alerts)
     │   └──► Alertmanager ──► AlertmanagerConfig scoring-slack ──► webhook (webhook.site)
     └──► Grafana : dashboard scoring-overview (ConfigMap versionnée dans Git) + source Loki

   Ré-entraînement : calc_drift.py (poste) ──► webhook CT du Lab 6 (:8095) ──► KFP ct-pipeline
                     ──► gate de promotion ──► (si promu) commit Git ──► CI ──► Argo CD
   Canary : canary_analysis.py lit Prometheus par révision ──► commit gitops(prod) ──► Argo CD
```

Composants installés par `make monitoring` (namespace `monitoring`) : kube-prometheus-stack
91.9.0 (Prometheus, Alertmanager, Grafana, operator, kube-state-metrics, node-exporter),
Pushgateway 3.9.0, Loki 18.13.8 (monolithique), Alloy 1.13.0. Le PodMonitor vise les pods de
l'InferenceService (port 8000), car en mode Knative les Services d'une révision n'exposent que
le queue-proxy ; il ajoute les labels `revision` et `isvc` à toutes les séries.

## 2. Instrumentation et dashboard

| Métrique | Type | Labels | Question |
|---|---|---|---|
| `http_requests_total` | Counter | `method`, `handler`, `code` | Combien de requêtes, d'erreurs 5xx, de rejets 422 ? |
| `ml_inference_latency_seconds` | Histogram | — | Latence P95/P99 de `/predict` ? |
| `ml_predictions_total` | Counter | `model`, `version`, `outcome` | Combien de décisions, quelle part de refus (`outcome="1"`) ? |
| `ml_prediction_score` | Histogram | — | Distribution des probabilités servies ? |
| `ml_predictions_by_group_total` | Counter | `attribute`, `group`, `outcome` | Le taux de refus dérive-t-il pour un groupe sensible ? |
| `ml_model_info` | Info | `model`, `model_version`, `api_version`, `threshold` | Quelle version et quel seuil sert chaque pod ? |

Les labels sont bornés (groupes issus des `bins` de `dataset.yaml`, 20 groupes maximum par
attribut) et l'API journalise chaque prédiction en JSON (désactivable par
`LOG_PREDICTIONS=false`). Test local : 20 requêtes × 20 demandes = 400 décisions (220
acceptations, 180 refus), `ml_model_info{model_version="14",threshold="0.3182"}` ;
`tests/test_monitoring.py` : 13 passed.

**Dashboard `scoring-overview`, trafic normal (28 déc., 19 h)** : 20,0 req/s, latence P95 ≈
4,95 ms, taux de succès 100 %, environ 60 % de refus, score médian 39,8 %. Taux de refus par
groupe : moins de 25 ans 68,7 % contre 56,2 % au-delà ; travailleur étranger « oui » 59,3 %
contre 36,3 % pour « non » ; femme div/dep/mar 70,0 % (disparités à approfondir au Lab 8).
Sur 26 562 demandes de trafic normal : 0 erreur, refus stable à 58,6 % (l'énoncé annonce
≈ 63 % ; écart dû au tirage des lignes du jeu de test).

**Pendant le drift (29 déc., 18 h 20)** : PSI `age` 4,180 et `credit_amount` 1,424 en rouge,
« Variables en dérive » = 2, score médian 49,9 %, heatmap des scores décalée vers le haut,
refus des hommes div/sep à 81,4 %. Les logs (Loki) montrent les prédictions JSON en continu
(≈ 1 200 prédictions/min pour la révision 00008).

*(Captures : `scoring-overview` en charge normale et pendant le drift, Explore Loki.)*

## 3. Alertes

| Alerte | Condition (PromQL) | Sévérité | Runbook |
|---|---|---|---|
| `ScoringHighLatency` | `scoring:latency_p95:5m{namespace="scoring"} > 0.2` pendant 5 min | warning | `runbooks.md#scoringhighlatency` |
| `ScoringErrorBudgetBurn` | ratio 5xx 1 h **et** 5 min > 14,4 × 0,5 %, ou 6 h **et** 30 min > 6 × 0,5 %, pendant 2 min | critical | `runbooks.md#scoringerrorbudgetburn` |
| `ScoringDataDrift` | `(ml_drift_detected == 1) * on (model) group_left () ml_drift_share` pendant 5 min | warning (`ct_trigger="true"`) | `runbooks.md#scoringdatadrift` |
| `ScoringPositiveRateShift` | `abs(taux refus 5 min − taux refus 6 h) > 0.10` et trafic > 0,1 req/s, pendant 5 min | warning | `runbooks.md#scoringpositiverateshift` |
| `ScoringNoReplicaAvailable` | aucun pod `scoring-model-predictor-*` disponible pendant 2 min | critical | `runbooks.md#scoringnoreplicaavailable` |
| `ScoringDriftJobStale` | `time() - max(push_time_seconds{job="scoring-drift"}) > 2700` pendant 5 min | warning | `runbooks.md#scoringdriftjobstale` |

Les alertes lisent des *recording rules* (`scoring:predict_errors:ratio_rate1h`, …) calculées
toutes les 30 s. Le routage passe par une `AlertmanagerConfig` (équipe `ml-platform`, sous-route
pour `severity=critical`) vers un webhook dont l'URL est un Secret Kubernetes, jamais dans Git.
Test : une alerte envoyée à l'API d'Alertmanager est arrivée sur webhook.site en ≈ 10 s
(`[FIRING] ScoringTestSlack`, `Alertmanager/0.34.1`).

**Pourquoi le burn rate plutôt qu'un seuil brut ?** Un seuil « plus de 1 % d'erreurs » réveille
l'astreinte pour un pic d'une minute et ne dit rien du contrat. Le SLO (99,5 % de requêtes sans
5xx) donne un budget de 0,5 % d'erreurs ; un burn rate de 14,4 consomme 2 % du budget mensuel en
une heure, ce qui justifie une alerte critique. La double fenêtre (longue **et** courte) évite à
la fois les faux positifs sur un pic isolé et une alerte qui resterait active une heure après la
fin de l'incident.

## 4. Démo drift → alerte → ré-entraînement

Scénario : demandeurs plus jeunes (âge × 0,6) empruntant plus (montant × 2,5), 20 req/s.

| Horodatage (29/12/2026) | Événement |
|---|---|
| 18:14:58 | début du trafic dérivé ; le taux de refus passe de 58 % à 67 % |
| 18:18:23 | job de drift `manual-run-3` : 4 175 demandes lues dans Loki ; `age` PSI 4,180 et `credit_amount` PSI 1,424 en dérive, 2/20 variables (part 0,10), rapport `s3://monitoring/drift-reports/drift-20261229T171829Z.html` |
| ≈ 18:20 | `ScoringDataDrift` Pending (une alerte par variable : `age`, `credit_amount`) |
| ≈ 18:24 | `ScoringDataDrift` Firing ; notification `[FIRING:2] ScoringDataDrift` reçue à 18:24:21 avec résumé, description et runbook |
| 18:30:01 | calcul relancé depuis le poste vers le webhook CT : `HTTP 202 {"status":"triggered","reason":"dérive sur 10% des variables (age, credit_amount)"}`, run KFP `3ff409c4-260c-4a28-8de8-cd84a30f56d2` (`ct-evidently-drift-20261229-183009`) |
| ≈ 18:34 | run CT **SUCCEEDED**, mais la gate de promotion a **refusé** le challenger : `@champion` reste v14, aucun canary n'est poussé |

Entre le début de la dérive et la notification : **≈ 9 min 20 s**, dont 5 min imposées par le
`for: 5m` de l'alerte. Le refus de la gate est un résultat attendu : le modèle ré-entraîné n'était
pas meilleur que le champion sur le coût métier, mesuré sur les mêmes données récentes. Un
ré-entraînement automatique ne signifie pas un déploiement automatique.
`ScoringPositiveRateShift` ne s'est pas déclenchée : sa référence de 6 h ne contenait que du
trafic dérivé (le trafic normal datait de la veille), et l'écart restait sous 10 points.

## 5. Analyse du canary

La gate ayant refusé le nouveau modèle, et staging comme prod servant la même image 2.1.10, une
nouvelle image a été produite par une petite PR (`lab/m7-canary-image`) : CI, puis commit du
robot `46b9156` qui met le staging en 2.1.13. Canary en production :

| Palier | Révisions | Requêtes stable / canary | P95 | PSI des scores | Refus canary / stable | Décision |
|---|---|---|---|---|---|---|
| 10 % (1er essai) | 00008 / 00009 | 222 / 0 | — | — | — | WAIT |
| 10 % | 00008 / 00009 | 2 189 / 244 | 4,8 / 4,8 ms | 0,058 | 57,3 % / 59,0 % | CONTINUE |
| 10 % (`--apply`) | 00008 / 00009 | 3 041 / 343 | 4,8 / 4,8 ms | 0,062 | 59,7 % / 58,9 % | CONTINUE → `gitops canary 50` |
| 50 % (`--apply`) | 00008 / 00009 | 3 589 / 2 408 | 4,8 / 4,8 ms | 0,015 | 57,9 % / 57,7 % | PROMOTE → `gitops promote` |

Commits : `5027e16` canary 10 %, `83048d9` canary 50 %, `f7aeb56` promote 100 % 2.1.13 ; état
final `LATEST 100`, révision 00009, prod servie `{'version': '2.1.13', 'model_version': '14'}`.

**Canary défectueux (10.3)** : déploiement volontaire de l'image du Lab 5
`localhost:5001/scoring-api:2.0.0` (sans `/metrics`), commit `807fa11`. Analyse (stable 00009,
canary 00010) : `[FAIL] observabilité canary non scrapé (up=0)`, les autres garde-fous en `WAIT`
(stable 5 506 requêtes, canary 0) → **ROLLBACK**, commit `0160ade` `gitops(prod): rollback 0%`,
code retour 1 ; `@champion` inchangé (le canary servait le modèle v12). Remise en état :
`1ba6422` canary 100 % 2.1.13 → révision 00011, `LATEST 100`, prod servie en 2.1.13.
Le détail des garde-fous et des requêtes PromQL est dans `reports/m7/canary-analysis.md`.

## 6. Améliorations à prévoir

- **Ré-entraînement déclenché par Alertmanager** : héberger le webhook CT dans le cluster et le
  déclarer en récepteur `webhookConfigs` pour `ct_trigger="true"`, au lieu d'une relance
  manuelle depuis le poste ; une mise en silence suspendrait alors aussi le ré-entraînement.
- **Labels réels retardés** : rapprocher les décisions des remboursements observés plus tard
  pour suivre la performance réelle (ROC AUC, coût métier), pas seulement le drift.
- **Fenêtres et paliers réalistes** : garder chaque palier du canary des heures sur le vrai
  trafic, comparer le taux de refus à la veille (`offset 1d`) plutôt qu'à 6 h glissantes, et
  ajuster le `for:` des alertes de drift (30 min ou plus) pour limiter les faux positifs.
- **Robustesse de la plateforme** : persistance de Prometheus et de Loki, limites mémoire
  revues (Grafana passé de 384 à 768 Mi), et deux réglages d'infrastructure découverts pendant
  le lab : limites inotify du noyau (`fs.inotify.max_user_instances=512`, sinon kube-proxy plante
  avec « too many open files ») et `-volume.max=100` pour SeaweedFS (35/35 volumes occupés,
  écriture du rapport Evidently refusée).
- **Dashboards par équipe** : une vue produit (taux de refus, équité par groupe) séparée de la
  vue plateforme (SLO, saturation), avec des alertes d'équité par groupe sensible.
