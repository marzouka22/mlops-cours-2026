# Journal de bord du binôme

<!--
Mode d'emploi (à garder en tête du fichier) :
- Une entrée par séance (et par session de travail importante hors séance), la plus récente en bas.
- 3 à 5 lignes : qui a piloté, ce qui a été fait, ce qui a bloqué ou ce qui a été appris,
  la prochaine étape. Pas de roman : c'est un outil de pilotage, pas un rapport.
- Titre d'entrée au format exact « ## S<n> — AAAA-MM-JJ — <sujet> » (date réelle) :
  le pré-contrôle de rendu (make check-m10) compte les entrées datées.
- Liez les PR, issues et ADR (#12, docs/adr/0003-...). Les problèmes non résolus restent
  visibles : c'est précisément ce qui aide l'enseignant à vous débloquer.
- L'entrée d'exemple ci-dessous (date AAAA-MM-JJ) n'est pas comptée ; supprimez-la
  quand vous aurez écrit la vôtre.
-->

**Binôme :** [À compléter : @pseudo-github-1 (Prénom Nom), @pseudo-github-2 (Prénom Nom)]
**Repo :** [À compléter : https://github.com/VOTRE_USER/mlops-cours-2026]
**Dataset :** [À compléter : german-credit (fil rouge) ou nom du dataset validé + lien de l'issue]
**Extensions :** [À compléter à la S8 : @pseudo-1 → ext/<nom> · @pseudo-2 → ext/<nom>]

## S0 — AAAA-MM-JJ — Exemple d'entrée (à supprimer)

- **Pilote / copilote :** @alice / @bob
- **Fait :** Lab 1 étapes 1 à 5 ; `dvc push` OK ; premier run MLflow dans l'expérience `scoring` (#3).
- **Bloqué / appris :** `dvc push` refusé (identifiants absents de `.dvc/config.local`, corrigé).
- **Prochaine étape :** Bob pilote le Lab 1 étapes 6-8 ; ouvrir l'ADR 0001 (métrique de promotion).

<!-- Vos entrées commencent ici. Modèle :

## S1 — AAAA-MM-JJ — Lab 0 : setup

- **Pilote / copilote :**
- **Fait :**
- **Bloqué / appris :**
- **Prochaine étape :**

-->

## Lab 0 — Setup (3 nov. 2026)
- Cluster kind 3 nœuds, SeaweedFS, MLflow et port-forwards en place ; smoke tests MLflow et DVC OK.
- Correctif : `enableServiceLinks: false` dans infra/storage/storage.yaml (SeaweedFS plantait à cause de la variable S3_PORT injectée par le Service `s3`).
- Correctif : `pkill -f "^kubectl.*port-forward..."` dans le Makefile (`make pf` se tuait lui-même).
- Après redémarrage du PC : CoreDNS en 0/1, réparé par rollout restart de coredns, kube-proxy puis mlflow.

## Lab 1 — Versioning (16-17 nov. 2026)
- Dataset versionné (DVC, md5 24b8e38b…), 24 runs MLflow, champion scoring-model v3 (roc_auc 0.8094, coût 108), pipeline DVC 4 stages, Feast.
- Problème : horloge décalée (dual boot) → certificats kind « pas encore valides » ; correctif timedatectl set-local-rtc 1.
- Problème : téléchargement des modèles bloqué (URL pré-signées vers s3.storage:8333) ; correctif /etc/hosts.

## Lab 2 — Pipelines Kubeflow + Airflow (17 nov. 2026)
- KFP 2.17.2 installé (14 pods), image scoring-pipeline:1.0.0, 6 composants, pipeline compilé et exécuté (3 runs SUCCEEDED, cache vérifié), champion v7 (launched_by=kfp).
- DAG Airflow scoring_dag (KubernetesPodOperator, même image) : run réussi en 53 s, champion v8 (launched_by=airflow) ; rapport comparatif reports/rapport-m2.md.
- PC 8 Go : swap 12 Go, KFP mis en pause (scale --replicas=0) pendant Airflow ; make check-m2 avec Airflow arrêté.
- Piège : un nouveau DAG n'est lu qu'après ~5 min → airflow dags reserialize.

## Lab 3 — Validation (24 nov. et 26 déc. 2026) — make check-m3 = 20/20

**Objectif :** ajouter 3 gates bloquants au pipeline KFP : ingest → validate_data → prepare → detect_drift → train → evaluate + validate_model → register.

**Gate 1 : contrat de données (Great Expectations 1.23.2)**
- Suite `scoring_contract` de 67 expectations, générée depuis `dataset.yaml` et versionnée dans `gx/`.
- Données propres : 0 échec. Données avec 20 durées négatives : 1 échec. Corruption simulée : 3 échecs (duration ×100, checking_status « INCONNU », credit_risk vide).
- Sur le cluster : run `bad-data-test-1` FAILED, `validate-data` en rouge et `prepare-features` jamais lancé (fail-fast).

**Gate 2 : drift (KS/χ² + PSI, Evidently 0.7.23)**
- Entraînement contre test : 0/21 colonnes. Evidently seul (p-value) signale 2 faux positifs (purpose, employment) ; le PSI (0,07 < 0,25) les écarte.
- Nouvelle clientèle simulée (montants ×1,4, durées ×1,3, âge −8) : GX passe toujours, mais le drift en détecte 3/21 : duration (PSI 0,889), age (0,781), credit_amount (0,398).
- Leçon : un test statistique doit toujours être accompagné d'une mesure de magnitude.

**Gate 3 : validation du modèle (Evidently + pytest)**
- 8 tests comportementaux (performance minimale, sous-groupes, invariance residence_since, directionnels credit_amount et duration) : 8 passed.
- Evidently : ROC AUC 0,827 ± 0,165 (pas de sur-apprentissage) et ≥ 0,70. Résultat : 0 échec sur 10, modèle validé.

**Sur le cluster (image 1.2.0)**
- `scoring-run-3gates` : les 8 étapes sont vertes. `drift-demo-1` : drift signalé sans bloquer.
- Rapports HTML visibles dans l'UI KFP (clic sur l'artefact orange) et téléchargés depuis le SeaweedFS interne.

**Contrainte 8 Go de RAM :** étapes 1 à 3 et 5 à 6.3 faites en local avec Kubeflow en pause ; Kubeflow réveillé seulement pour les runs, un run à la fois, Airflow arrêté.

## Lab 4 — Packaging (26 déc. 2026) — make check-m4 = 16/16

**Objectif :** transformer `scoring-model@champion` (v12) en image Docker optimisée, scannée et poussée sur `localhost:5001/scoring-api:1.0.0`.

- **ONNX** : export de 11,1 kB (prétraitement inclus dans le graphe), écart maximal avec scikit-learn de 8,7e-08 sur 200 lignes, 100 % de décisions identiques au seuil 0,318.
- **API FastAPI** : schéma généré depuis `dataset.yaml` (20 colonnes), erreur 422 sur requête invalide, `/health`, `/metadata`, `/predict` par lots.
- **Images** (docker image inspect) : naïve 2 211 Mo (root, `.env` embarqué !), BentoML 1 415 Mo, **optimisée 429 Mo** (multi-stage, slim, non-root UID 10001, HEALTHCHECK, labels MLflow).
- **Problème rencontré** : avec le stockage containerd de Docker, la taille compte compressé + décompressé (536 Mo > 500). Correctif : `pip install --no-compile` et suppression des dossiers `tests/` et `__pycache__` dans le stage builder, d'où 429 Mo.
- **Benchmark** (1 000 appels) : scikit-learn P50 3,13 ms, ONNX 0,064 ms (× 48,9), lot de 100 : 0,27 ms.
- **Sécurité** : Trivy HIGH+CRITICAL naïve 423 (7 CRITICAL), BentoML 178 (4), optimisée 53 (0 CRITICAL) ; ModelScan : ONNX sans problème, pickle piégé détecté en CRITICAL (`posix.system`).
- **Registry** : push, suppression, pull, puis `/health` OK, comme sur un autre poste.

## Lab 5 — Serving KServe (26-27 déc. 2026)

- `make kserve` : Knative 1.23 + Kourier (NodePort 30080) + cert-manager + KServe 0.21. **Bug** : échec final sur la config LLM `kserve-config-llm-worker-data-parallel` (webhook) ; fin faite à la main (contrôleurs LLM à 0, metrics-server v0.9.0).
- ISVC `scoring-model` (image 1.0.0) READY en 9 s ; `/predict` identique au Lab 4 ; seuil 0,3182 = MLflow (v12).
- Autoscaling KPA (rps, cible 200, 0 à 5 pods) : scale-to-zero, démarrage à froid 5,46 s contre 0,003 s à chaud.
- Locust : 100 users → 470 RPS, P99 43 ms ; 500 → 1 143 RPS, P99 320 ms ; 1 000 → 1 160 RPS, P99 690 ms (saturation vers 1 150 RPS, 5 pods).
- Canary v2.0.0 (route `/version`) : 178/22 sur 200 requêtes, puis promotion à 100 %.
- 8 Go de RAM : KFP en pause et Airflow arrêté ; au pire 4,5 Gi utilisés pendant le stress test.
