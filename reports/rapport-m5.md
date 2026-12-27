# Rapport — Lab 5 : serving avec KServe

Binôme : Salim Marzouka · Dataset : `german-credit` · Modèle : `scoring-model` v12 ·
Seuil de décision servi : 0,3182 (= `decision_threshold` du run MLflow du champion)

## 1. Résumé

L'image du Lab 4 (FastAPI + ONNX Runtime, 429 Mo) est servie par l'InferenceService `scoring-model` (namespace `scoring`) en mode **Knative** de KServe 0.21, derrière la passerelle **Kourier** exposée sur `localhost:30080` (routage par l'en-tête `Host`). L'autoscaler Knative (KPA) pilote le nombre de pods sur le débit (`scaleMetric: rps`, cible 200 requêtes/s par pod), de 0 pod (scale-to-zero) à 5 pods. Une v2.0.0 (même modèle v12, route `/version` en plus) a été déployée en canary 90/10 puis promue : **la v2.0.0 sert 100 % du trafic** à la fin du lab. Le seuil servi (0,3182) est identique à celui du run MLflow du champion : `/metadata` et le Registry donnent tous deux la version 12.

## 2. Benchmark de latence

Locust 2.46.6, requêtes `/predict` à partir de vraies lignes de `data/processed/test.csv` (attente de 0,1 à 0,3 s par utilisateur), sur un PC portable 12 CPU / 8 Go de RAM qui fait tourner en même temps le cluster kind et Locust.

| Run | Requêtes | RPS | P50 (ms) | P95 (ms) | P99 (ms) | Erreurs (%) |
|---|---|---|---|---|---|---|
| run_100 | 55560 | 470.1 | 6 | 18 | 43 | 0.00 |
| run_500 | 205227 | 1143.4 | 170 | 270 | 320 | 0.00 |
| run_1000 | 210189 | 1160.5 | 510 | 630 | 690 | 0.01 |

Point de saturation : entre 500 et 1 000 utilisateurs, le débit ne progresse presque plus (1 143 puis 1 160 requêtes/s) alors que la latence médiane triple (170 puis 510 ms) : le **RPS max est d'environ 1 150 requêtes/s** avec 5 pods sur cette machine. Les 12 erreurs (502 Bad Gateway, 0,01 %) du run 1000 apparaissent au-delà de ce plafond. Locust a signalé un CPU trop chargé dès le run 500 : le générateur de charge, qui partage les 12 CPU avec le cluster, fait lui aussi partie du goulot.

## 3. Scale-up observé

Observé avec `serving/monitor.sh` (KPA, pods, `kubectl top`). Chaque pod consomme environ 90 à 110 Mi de mémoire (conteneur du modèle) plus environ 20 Mi (`queue-proxy`).

| Run | Pods (max observé) | CPU moyen par pod | Temps pour atteindre ce nombre de pods |
|---|---|---|---|
| run_100 | 3 | non relevé | quelques secondes (mode panique du KPA) |
| run_500 | 5 | non relevé (proche de la limite d'1 CPU) | quelques secondes |
| run_1000 | 5 (maxReplicas atteint) | non relevé (limite d'1 CPU) | quelques secondes |

Le run 100 (≈ 470 requêtes/s) donne bien 3 à 4 pods pour une cible effective de 140 requêtes/s par pod (70 % de 200). Aux runs 500 et 1000, l'autoscaler plafonne à `maxReplicas: 5`.

Scale-to-zero : le pod passe en `Terminating` environ 1 min 30 après le dernier appel (fenêtre de 60 s + délai de réduction de 30 s) · démarrage à froid (`curl -w`) : **5,46 s** (planification du pod, démarrage d'uvicorn, chargement du modèle ONNX, sondes), contre 0,003 s pour un pod déjà chaud.

## 4. Analyse canary

- Répartition observée sur 200 requêtes `/metadata` : **178 × 1.0.0 / 22 × 2.0.0**.
- Le split est cohérent avec 90/10 : 11 % au lieu de 10 %, soit 2 requêtes d'écart. Pour 200 tirages à 10 %, l'écart-type attendu est d'environ 4 requêtes (√(200 × 0,1 × 0,9) ≈ 4,2) : 22 est dans l'intervalle normal (12 à 28). Les adresses dédiées (`latest-…` → 2.0.0, `prev-…` → 1.0.0) permettent en plus de tester chaque version isolément.
- Décision : **promotion** (`canaryTrafficPercent: 100`). La v2 répond correctement (`/version` = 2.0.0), utilise le même modèle v12 avec le même seuil, donc des prédictions identiques, et aucune erreur n'a été observée. La révision `00002` reste disponible : un rollback se fait en une commande (`canaryTrafficPercent: 0`).

## 5. Points d'amélioration

- Plusieurs workers uvicorn par pod (ou `--processes` côté Locust) : un seul worker Python sature avant la limite d'un CPU, et c'est lui qui fixe le RPS par pod.
- Augmenter `maxReplicas` (ou la cible) si le trafic réel dépasse 1 000 requêtes/s ; mesurer la charge depuis une autre machine pour que Locust ne concurrence pas le cluster.
- Garder `minReplicas: 1` aux heures ouvrées : 5,5 s de démarrage à froid est trop long pour un parcours de demande de crédit.
- Batching (jusqu'à 1 000 demandes par requête) pour le scoring de masse.
- Automatiser le canary (Labs 6 et 7) : progression par commits GitOps et rollback automatique sur le taux d'erreur et la latence, au lieu d'un `kubectl patch` manuel.
- Signaler le bug d'installation : `make kserve` échoue sur `kserve-config-llm-worker-data-parallel` (webhook LLM de KServe 0.21) ; la fin du script a été faite à la main (contrôleurs LLM à 0, metrics-server).

## 6. (Optionnel) Comparatif des serveurs et bonus batch

Non réalisé : l'étape 8 (Triton et BentoML servis en parallèle) dépasse la mémoire disponible sur un poste de 8 Go, déjà occupé par le cluster, KServe et les 5 pods du test de charge.
