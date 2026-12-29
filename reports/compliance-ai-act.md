# Rapport de conformité — AI Act et RGPD — `scoring-model` v14

Binôme : Salim Marzouka · Date : 30 décembre 2026 · Système : API de scoring FastAPI
(modèle ONNX), InferenceService KServe `scoring-model`, namespace `scoring`, cluster kind du
cours, déployé par Argo CD depuis `marzouka22/mlops-cours-2026`.

## 1. Classification du risque

- **Usage pédagogique (situation actuelle)** : prototype de lab, aucune mise sur le marché ni
  mise en service auprès de vrais demandeurs : pas d'obligation AI Act à ce titre.
- **Usage réel visé (décider de crédits à la consommation)** : système d'IA à **haut risque**.
  L'annexe III, point 5 b), du règlement (UE) 2024/1689 vise les systèmes destinés à évaluer la
  solvabilité des personnes physiques ou à établir leur note de crédit (hors détection de
  fraude).
- **Échéances applicables à la date du rapport (30/12/2026)** :
  - interdictions (art. 5) : depuis le 2 février 2025 ; modèles d'IA à usage général : depuis le
    2 août 2025 ; transparence (art. 50) : depuis le 2 août 2026 ;
  - obligations des systèmes à haut risque de l'annexe III : **2 décembre 2027**, au lieu du
    2 août 2026, depuis le règlement « Digital Omnibus » (UE) 2026/1744, publié au Journal
    officiel le 24 juillet 2026 et entré en vigueur le 27 juillet 2026 (2 août 2028 pour
    l'annexe I).
- **Textes déjà applicables, sans report** : RGPD (art. 22 sur les décisions automatisées, art.
  35 sur l'AIPD) depuis 2018 ; directive (UE) 2023/2225 sur le crédit aux consommateurs à partir
  du 20 novembre 2026 (droit à une intervention humaine en cas d'évaluation automatisée de la
  solvabilité).

## 2. Checklist AI Act

| Obligation (système à haut risque) | Comment le projet y répond | Preuve |
|---|---|---|
| Gestion des risques (art. 9) | Risques identifiés et mesurés : disparités d'équité, dérive des données, image vulnérable, modèle piégé ; garde-fous automatiques (portes de validation GX, gate de promotion, canary analysé avec rollback) | `reports/fairness_baseline.txt`, `reports/rapport-m7.md`, `reports/m7/canary-analysis.md`, `reports/rapport-m6.md` |
| Données et gouvernance des données (art. 10) | Données versionnées (DVC, empreinte MD5), contrat de données Great Expectations (67 attentes), attributs sensibles déclarés dans `dataset.yaml`, biais mesurés par groupe, limites documentées (groupes < 30, codage douteux de `personal_status`) | `dvc.lock`, `gx/`, `dataset.yaml`, `reports/fairness_baseline.json`, Model Card §5-6 |
| Documentation technique (art. 11) | Model Card en 11 sections, rapports de chaque lab, traçabilité Git / MLflow / DVC | `model-card/model-card.md`, `reports/rapport-m*.md` |
| Journalisation (art. 12) | Chaque prédiction journalisée en JSON (variables, score, décision, version du modèle), centralisée dans Loki (72 h), métriques Prometheus par révision, historique Git de chaque mise en production | `packaging/app/serve.py`, `monitoring/`, commits `gitops(prod)` |
| Transparence (art. 13) | Explications SHAP globales et locales, motifs rédigés en clair pour une demande donnée, usages prévus et interdits documentés | `reports/shap_*.png`, `reports/explanations_local.md`, Model Card §2 et §9 |
| Contrôle humain (art. 14) | Le score est une recommandation (usage interdit : refus automatique) ; promotions de modèles et mises en production relues par pull request ; ré-entraînement automatique stoppé par une gate (refus démontré le 29/12/2026) | Model Card §2, PR GitHub, `reports/rapport-m7.md` §4 |
| Exactitude, robustesse, cybersécurité (art. 15) | ROC AUC 0,8094, coût métier suivi, tests comportementaux, monitoring de dérive et alertes ; image distroless (CVE HIGH 51 → 20), modèle ONNX sans code (ModelScan), RBAC minimal, secrets gérés par External Secrets | `reports/metrics.json`, `reports/trivy_*.txt`, `reports/modelscan_*.txt`, `k8s/rbac-scoring.yaml`, `k8s/mlflow-creds-source.yaml` |

## 3. Preuves produites

| Fichier | Ce qu'il prouve |
|---|---|
| `reports/trivy_full.txt`, `reports/trivy_critical.txt` | Inventaire des vulnérabilités de l'image du Lab 4 (237 CVE Debian, 53 HIGH, 0 CRITICAL) |
| `reports/trivy_distroless.txt`, `packaging/Dockerfile.distroless` | Image durcie : 51 → 20 CVE HIGH, sans shell, non-root, même comportement |
| `reports/modelscan_pickle.txt`, `reports/modelscan_onnx.txt` | Un pickle piégé est détecté (CRITICAL `posix.system`) ; le modèle servi (ONNX) est sain |
| `reports/fairness_baseline.{txt,json}` | Disparités mesurées au seuil réel 0,3182 (ratio 4/5 : âge 0,698, statut 0,611, nationalité 0,611) |
| `reports/fairness_mitigated.{txt,json}` | Cinq stratégies comparées (coût, parité, equalized odds), effet des proxies (AUC 0,71 à 0,78) |
| `reports/shap_summary_bar.png`, `reports/shap_beeswarm.png`, `reports/shap_importance.json` | Variables les plus influentes, rang des attributs sensibles (`personal_status` 6e sur 20) |
| `reports/shap_waterfall_*.png`, `reports/explanations_local.md` | Explications individuelles ; cas limite qui bascule en changeant un seul attribut protégé |
| `model-card/model-card.md` | Documentation complète du modèle, usages interdits, limites, décision sur l'atténuation |
| `k8s/rbac-scoring.yaml` | Identité minimale de l'API (aucun droit Kubernetes, aucun jeton monté) |
| `k8s/mlflow-creds-source.yaml` | Secrets S3 synchronisés depuis une source de vérité, aucune valeur dans Git |

## 4. Écarts identifiés

- **Contrôle humain réel** : aucune interface de revue par un conseiller ni procédure de
  contestation pour le demandeur ; seul le processus d'ingénierie (PR, gate) est contrôlé.
- **Organisation** : pas de comité d'éthique, pas de responsable conformité désigné, pas de
  validation formelle du compromis équité / coût.
- **Conservation** : documentation technique à conserver 10 ans (art. 18) non organisée ;
  journaux de prédictions conservés 72 h seulement, Prometheus sans persistance.
- **Analyses d'impact** : ni AIPD (RGPD art. 35), ni analyse d'impact sur les droits
  fondamentaux (AI Act art. 27).
- **Équité** : ratio 4/5 non respecté pour les trois attributs ; traitement différencié direct
  démontré sur un cas limite (âge, situation personnelle, nationalité) ; aucune atténuation
  déployée.
- **Données** : jeu ancien (1973-1975), allemand, petit (1 000 lignes), groupes de moins de 30
  personnes non mesurables, attribut `personal_status` mal codé ; aucune donnée tunisienne.

## 5. Recommandations

- Réaliser une **AIPD** (RGPD art. 35) et une **analyse d'impact sur les droits fondamentaux**
  (AI Act art. 27, obligatoire pour un déployeur de scoring de crédit).
- Mettre en place un **système de gestion des risques et de la qualité** documenté, avec un
  responsable désigné, et **enregistrer** le système dans la base de données de l'UE.
- Ré-entraîner sur des **données récentes et représentatives** de la population servie,
  retirer ou neutraliser les attributs protégés et leurs proxies, puis valider une atténuation
  in-processing (ExponentiatedGradient : ratio 0,83 pour +10,5 % de coût) sur des groupes
  suffisants.
- Construire le **contrôle humain** : revue de chaque refus par un conseiller, explication
  compréhensible remise au demandeur, procédure de contestation.
- Étendre la **conservation** (documentation 10 ans, journaux et métriques persistants) et
  ajouter des alertes d'équité par groupe en production.
- Signer les images (Cosign), bloquer la CI sur toute CVE CRITICAL corrigeable, et conduire un
  **audit annuel** de la Model Card et de ce rapport.

## Sources

- Règlement (UE) 2024/1689 (AI Act), annexe III point 5 b), art. 9 à 15, 18, 27 :
  https://eur-lex.europa.eu/eli/reg/2024/1689/oj
- Règlement (UE) 2026/1744 « Digital Omnibus on AI », JO du 24 juillet 2026 (report des
  obligations de l'annexe III au 2 décembre 2027) :
  https://www.whitecase.com/insight-alert/eu-ai-omnibus-enters-force-amending-ai-act
- Règlement (UE) 2016/679 (RGPD), art. 22 et 35 : https://eur-lex.europa.eu/eli/reg/2016/679/oj
- Directive (UE) 2023/2225 relative aux contrats de crédit aux consommateurs :
  https://eur-lex.europa.eu/eli/dir/2023/2225/oj
- CJUE, C-634/21, *SCHUFA Holding (Scoring)*, 7 décembre 2023 :
  https://curia.europa.eu/juris/liste.jsf?num=C-634/21
- CJUE, C-203/22, *Dun & Bradstreet Austria*, 27 février 2025 :
  https://curia.europa.eu/juris/liste.jsf?num=C-203/22
- Hofmann, H. (1994). *Statlog (German Credit Data)*, UCI : https://doi.org/10.24432/C5NC77 ;
  Grömping, U. (2019). *South German Credit Data* (UCI 522).
