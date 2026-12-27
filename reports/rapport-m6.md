# Rapport — Lab 6 : CI/CD/CT de bout en bout

Binôme : Salim Marzouka · Fork : `marzouka22/mlops-cours-2026` · Dataset : `german-credit` ·
Image en prod à la fin du lab : `ghcr.io/marzouka22/mlops-cours-2026/scoring-api:2.1.8` · `@champion` : v14

## 1. Architecture

```text
 Développeur ──git push / PR──► GitHub (fork public)
                                   │ (GitHub tire le code)
                                   ▼
                          GitHub Actions (ci.yml) : ruff, pytest (37 tests), build,
                          test de fumée ──pousse──► GHCR (image 2.1.N, package public)
                                   │
                                   └─pousse un commit─► Git : k8s/overlays/staging (newTag)
 Argo CD (cluster kind) ──tire Git toutes les 60 s──► applique les overlays Kustomize
        ├─► scoring-staging : InferenceService KServe (scale-to-zero, 0 à 1 pod)
        └─► scoring (prod)  : InferenceService du Lab 5, canary KServe (canary.yaml)
 Nœuds kind ──tirent l'image──► GHCR

 Evidently (trigger_ct detect) ──pousse l'événement + jeton──► webhook CT (127.0.0.1:8095)
        webhook ──soumet──► KFP ct-pipeline : ingest → validate (GX) → prepare → train
                            → evaluate → register-challenger → promotion-gate
        KFP ◄──lit le lot / écrit les versions──► MLflow (Registry, alias @champion)
        webhook (bot gitops.release) ──pousse les commits──► Git :
            packaging/model/ (ct: …) → CI → staging → canary.yaml 10 % → 100 %
```

Règle : **personne ne pousse vers le cluster**. GitHub ne voit pas le cluster ; la CI et le bot
écrivent dans Git, Argo CD tire Git et applique (GitOps). Le modèle voyage dans Git
(`packaging/model/`, 11 kB d'ONNX) : chaque modèle servi correspond à un commit.

## 2. Temps du cycle

Démo de l'étape 9, deuxième cycle (dérive × 1,5), sans aucune commande humaine entre la
détection et la prod. Horodatages : événement Evidently, run KFP, `git log --format='%ci %s'`.

| Étape | Début | Fin | Durée |
|---|---|---|---|
| Dérive détectée → run KFP lancé | 23:18:36 | 23:18:38 | 0 min 02 s |
| Pipeline CT (ingest → gate) | 23:18:38 | 23:22:00 | 3 min 22 s |
| Gate → commit du modèle par le bot (export ONNX) | 23:22:00 | 23:22:12 | 0 min 12 s |
| Commit du modèle → image publiée + commit staging (CI) | 23:22:12 | 23:24:30 | 2 min 18 s |
| Commit staging → staging servi (Argo CD) → canary 10 % | 23:24:30 | 23:25:11 | 0 min 41 s |
| Canary 10 % → promotion 100 % | 23:25:11 | 23:26:51 | 1 min 40 s |
| **Cycle complet** | 23:18:36 | 23:26:51 | **8 min 15 s** |

Étape dominante : « Pipeline CT (ingest → gate) » (3 min 22 s). Sur ce poste de 8 Go, le
pipeline KFP lance un pod pilote puis un pod d'exécution par composant (7 composants), avec
téléchargement des artefacts entre chaque étape. Pour raccourcir : cache KFP sur les étapes
de données inchangées, regroupement des petits composants, nœuds plus puissants ; côté CI,
cache des couches Docker (déjà 59 % de cache) et runner plus proche du registry.

Premier essai (dérive × 2, 23:12:55) : le run KFP a **échoué à `validate-data`** et aucune
étape suivante n'a été lancée. La porte Great Expectations du Lab 3 a refusé des valeurs hors
contrat (âges jusqu'à 150 ans > 131, montants > 31 614). Aucun modèle n'a été créé et la
prod n'a pas bougé : les gates protègent aussi la chaîne automatique.

## 3. Gates et décisions

- **Gate de données (GX, `validate-data`)** : contrat de 67 règles ; dérive × 2 → REFUSÉE
  (pipeline arrêté) ; dérive × 1,5 → acceptée (valeurs dans les bornes, distribution déplacée).
- **Gate de promotion (KFP, `promotion-gate`)** : règles `roc_auc ≥ 0,70` et coût métier du
  challenger ≤ coût du champion sur les données récentes. Challenger v14 : ROC AUC 0,8094,
  coût 108, F1 0,570, rappel 0,883 → **PROMUE** (tags MLflow `promotion=passed`,
  `validation_status=passed`, `previous_champion=13`, `ct_trigger=evidently-drift`,
  `ct_drift_share=0.15`).
- **Canary** : 10 % du trafic vers la révision 2.1.8 (commit `gitops(prod): canary 10%`),
  analyse naïve du bot (50 prédictions sur la nouvelle révision, aucune erreur tolérée), puis
  **promotion à 100 %** (commit `gitops(prod): promote 100% 2.1.8`). À l'étape 8, le canary
  manuel de la 2.1.7 a donné 179 réponses 2.1.6 / 21 réponses 2.1.7 sur 200 (≈ 10 %).
- Leçon de l'étape 8 : un premier `deploy --env prod` lancé avant la fin de la CI a mis en prod
  l'image de staging encore précédente (2.1.6, modèle v12). Il faut vérifier staging avant de
  promouvoir : c'est ce que fait le bot (attente de la CI, `/version` et prédiction en staging).

## 4. Points d'attention

- **Sécurité du webhook** : jeton `CT_WEBHOOK_TOKEN` exigé (401 sans jeton, testé), rangé dans
  `.env` et jamais commité ; écoute sur 127.0.0.1 seulement ; un seul ré-entraînement à la fois
  et 10 min minimum entre deux (une alerte qui boucle ne lance pas dix pipelines).
- **Gate humaine ou automatique** : ici tout est automatique (gate métrique + canary naïf). Pour
  un modèle de crédit (système à haut risque au sens de l'AI Act), il faudrait une validation
  humaine : le bot ouvre une PR au lieu de pousser sur `main`.
- **Retour arrière** : trois niveaux, tous par commit : `canary 0` (trafic instantanément rendu
  à la révision précédente, encore chaude), `rollback` (canary 0 + restauration de
  l'ancien `@champion` dans MLflow), `git revert` d'un commit de prod. Un `kubectl patch` à la
  main est annulé par Argo CD en quelques secondes (selfHeal testé).
- **Secrets** : `.env` (S3, jeton du webhook) sur le poste uniquement ; la CI n'utilise que le
  `GITHUB_TOKEN` éphémère (`packages: write`, `contents: write`) ; le package GHCR est public
  (code et modèle déjà publics), donc aucun secret de pull dans le cluster.
- **Piège rencontré** : `kubectl get applications` répond « No resources found » parce que le
  CRD `applications.app.k8s.io` de Kubeflow masque celui d'Argo CD ; il faut écrire
  `applications.argoproj.io`.

## 5. Différences avec la prod

- Secrets managés (Vault, External Secrets, Sealed Secrets) au lieu d'un `.env` local.
- Webhook et bot **dans le cluster**, avec un jeton Git limité (GitHub App) au lieu des droits
  personnels du développeur ; webhook GitHub → Argo CD pour une synchronisation immédiate.
- PR automatiques et revue humaine pour les commits du bot ; protection de `main`.
- Environnements séparés (clusters ou comptes différents pour staging et prod), plan de reprise.
- Canary piloté par de vraies métriques (taux d'erreur, latence, distribution des scores) et
  par des métriques métier (coût des erreurs), avec rollback automatique : objectif du Lab 7.
- Données récentes **réellement collectées et étiquetées** (ici, un lot simulé à partir des
  données de test) ; modèles plus lourds stockés hors de Git (Git LFS ou `storageUri`).
- Audit et traçabilité centralisés (signature des images, SBOM, journal des déploiements).

## 6. Captures d'écran

- Onglet Actions : CI de la PR #7 (lint, image, staging sauté) et runs de `main` verts.
- Argo CD : `scoring-prod` et `scoring-staging` en Synced / Healthy.
- KFP : run CT réussi et rapport `promotion-gate` (PROMUE).
- `kubectl get isvc -n scoring` pendant le canary (PREV 90 / LATEST 10) et comptage 179/21.
- Terminal du webhook : cycle complet jusqu'à « 2.1.8 promue à 100 % ».
