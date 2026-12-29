# Model Card — `scoring-model` v14 (aide à la décision d'octroi de crédit à la consommation)

Binôme : Salim Marzouka · Dataset : `german-credit` · Date : 30 décembre 2026 ·
Statut : prototype pédagogique (mini-projet MLOps ITBS), servi en environnement de lab, pas en
production réelle.

> Format : Mitchell et al., *Model Cards for Model Reporting* (FAT* 2019), sections 1 à 9,
> complétées par la sécurité de la chaîne (section 10) et le cadre réglementaire (section 11).
> Chiffres issus de `reports/fairness_baseline.json`, `reports/fairness_mitigated.json`,
> `reports/shap_importance.json`, `reports/metrics.json` et du Registry MLflow.

## 1. Détails du modèle

- **Nom / version** : `scoring-model` version 14 dans le Registry MLflow, alias `@champion`
  (tags `promotion: passed`, `previous_champion: 13`, `ct_trigger: evidently-drift`). Produit
  par le pipeline de ré-entraînement continu Kubeflow `ct-pipeline` (run `c1b2c602`, Lab 6).
- **Type** : Pipeline scikit-learn = préprocesseur (standardisation des 7 variables numériques,
  one-hot des 13 variables catégorielles, 61 colonnes) + `LogisticRegression(C=0.1,
  class_weight="balanced")`.
- **Sortie et décision** : probabilité que la demande soit `bad` (mauvais payeur). Décision :
  **refus si P(bad) ≥ 0,3182**. Ce seuil minimise le coût métier sur la validation, avec un faux
  négatif (mauvais payeur accepté) cinq fois plus coûteux qu'un faux positif (bon payeur refusé).
- **Artefacts** : modèle MLflow (sklearn), export ONNX `packaging/model/model.onnx` (11 Ko,
  écart maximal avec sklearn 8,7e-08), images `ghcr.io/marzouka22/mlops-cours-2026/scoring-api`
  (2.1.13 en production de lab) et image durcie `localhost:5001/scoring-api:1.0.0-distroless`.
- **Traçabilité** : données versionnées par DVC (remote `s3://dvc-store/scoring`), runs et
  Registry MLflow, pipelines Kubeflow, code et déploiements dans Git (`marzouka22/mlops-cours-2026`,
  GitOps Argo CD : chaque changement de production est un commit `gitops(prod)`).
- **Auteurs / contact / licence / citation des données** : Salim Marzouka (ITBS Nabeul),
  `selimmarzouka22@gmail.com`. Données : Hofmann, H. (1994). *Statlog (German Credit Data)*. UCI
  Machine Learning Repository, CC BY 4.0, https://doi.org/10.24432/C5NC77.

## 2. Usage prévu

- **Usage primaire** : produire un score de risque et une **recommandation** (accord / refus)
  qu'un conseiller examine avant de décider d'un crédit à la consommation ; servir de support
  pédagogique à une chaîne MLOps complète.
- **Utilisateurs visés** : chargés de clientèle et analystes crédit formés à la lecture du score
  et de ses explications ; équipe ML pour le suivi.
- **Usages interdits (hors périmètre)** :
  1. décider **automatiquement** d'un refus sans examen humain (RGPD art. 22) ;
  2. fixer un taux d'intérêt, un plafond ou des conditions de crédit à partir du score ;
  3. appliquer le modèle à une autre population (autre pays, en particulier la Tunisie, autre
     époque que l'Allemagne des années 1970, autre type de crédit) sans ré-entraînement et
     ré-audit ;
  4. utiliser les attributs sensibles (âge, situation personnelle, nationalité) pour cibler,
     exclure ou tarifer un groupe ;
  5. réutiliser le modèle pour l'assurance, le logement, l'emploi ou tout autre domaine.

## 3. Facteurs

- **Attributs sensibles** (section `sensitive` de dataset.yaml) : `age` (découpé en `<25` /
  `>=25`), `personal_status` (situation familiale et sexe déclarés), `foreign_worker`
  (travailleur étranger).
- **Le modèle les utilise-t-il directement ?** Oui : les trois sont des variables d'entrée.
  `personal_status` est la 6e variable la plus influente sur 20 (SHAP), `foreign_worker` la 16e,
  `age` la 17e.
- **Proxies** (test de proxy, AUC pour retrouver le groupe sans la colonne) : `age` 0,77
  (housing 0,69, personal_status 0,67, employment 0,63) ; `personal_status` 0,71 (age 0,64,
  housing 0,61, employment 0,61) ; `foreign_worker` 0,78 (duration 0,77, property_magnitude 0,67,
  purpose 0,67). Retirer une colonne ne suffit donc pas à supprimer l'information.
- **Facteurs d'environnement** : contexte économique et réglementaire de l'Allemagne de
  1973-1975 (monnaie : Deutsche Mark), politique d'octroi de la banque d'origine, dérive possible
  de la population servie (démontrée au Lab 7 : PSI de `age` 4,18 lors d'un afflux de jeunes
  demandeurs).

## 4. Métriques

### Performance globale (jeu de test, seuil 0,3182)

| Mesure | Valeur |
|---|---|
| ROC AUC | 0,8094 |
| Rappel (mauvais payeurs refusés, TPR) | 0,883 (MLflow) · 87 % (audit) |
| Précision | 0,42 |
| F1 | 0,570 |
| Accuracy | 0,60 |
| FPR (bons payeurs refusés à tort) | 46 % |
| Taux de refus | 58 % |
| Coût métier (FP × 1 + FN × 5, 200 demandes) | 105 (audit v14) · 108 (évaluation MLflow) |
| Référence « tout refuser » | coût 140 (140 bons payeurs refusés) |
| Référence « tout accepter » | coût 300 (60 mauvais payeurs × 5) |

Le modèle divise le coût par environ 1,3 par rapport à « tout refuser » et par environ 2,9 par
rapport à « tout accepter », au prix d'un taux de refus élevé (58 %), imposé par l'asymétrie des
coûts.

### Performance par groupe

Généré par la commande de l'étape 6.2 depuis `reports/fairness_baseline.json`.

#### age

| Groupe | n | Défaut réel | Refus [IC 95 %] | TPR | FPR | Coût/demande |
|---|---|---|---|---|---|---|
| <25 | 39 | 49% | 69% [55% ; 83%] | 89% | 50% | 0.51 |
| >=25 | 161 | 25% | 56% [47% ; 63%] | 85% | 46% | 0.53 |

#### personal_status

| Groupe | n | Défaut réel | Refus [IC 95 %] | TPR | FPR | Coût/demande |
|---|---|---|---|---|---|---|
| female div/dep/mar | 61 | 33% | 70% [57% ; 80%] | 95% | 59% | 0.48 |
| male div/sep | 9 | 33% | 67% [33% ; 100%] | 100% | 50% | 0.33 |
| male mar/wid | 12 | 25% | 58% [25% ; 88%] | 67% | 56% | 0.83 |
| male single | 118 | 29% | 52% [42% ; 60%] | 82% | 39% | 0.53 |

#### foreign_worker

| Groupe | n | Défaut réel | Refus [IC 95 %] | TPR | FPR | Coût/demande |
|---|---|---|---|---|---|---|
| no | 6 | 17% | 33% [0% ; 84%] | 100% | 20% | 0.17 |
| yes | 194 | 30% | 59% [51% ; 66%] | 86% | 47% | 0.54 |

### Indicateurs d'équité

| Attribut | Écart de parité (refus) | Ratio de parité (refus) | Ratio d'acceptation (4/5) | Écart equalized odds | Groupe le plus refusé |
|---|---|---|---|---|---|
| age | 0,133 | 0,807 | **0,698** (< 0,8) | 0,042 | <25 |
| personal_status | 0,188 | 0,733 | **0,611** (< 0,8) | 0,333 | female div/dep/mar |
| foreign_worker | 0,259 | 0,562 | **0,611** (< 0,8) | 0,274 | yes |

## 5. Données d'évaluation

200 demandes (20 % du jeu), tirage stratifié sur la cible (30 % de `bad`), graine fixe, jamais
vues à l'entraînement. Effectifs par groupe : `<25` 39 / `>=25` 161 ; `female div/dep/mar` 61,
`male single` 118, `male mar/wid` 12, `male div/sep` 9 ; `foreign_worker=no` 6 / `yes` 194.
Limites : trois groupes comptent moins de 30 personnes ; leurs intervalles de confiance (jusqu'à
[0 % ; 84 %]) interdisent toute conclusion. L'absence de disparité mesurée pour ces groupes n'est
pas une preuve d'absence de disparité.

## 6. Données d'entraînement

Statlog German Credit (UCI, 1994, CC BY 4.0) : 1 000 demandes de crédit d'une banque allemande,
1973-1975, 20 variables, 30 % de mauvais payeurs ; 800 lignes d'entraînement (`train.csv`,
version DVC `md5 77f6be61…`). Représentativité faible : un seul pays, une seule banque, il y a
cinquante ans, une population très majoritairement de travailleurs étrangers (97 %). Qualité des
attributs sensibles : la documentation du jeu corrigé *South German Credit* (UCI 522, Grömping
2019) signale des erreurs de codage ; le sexe ne peut pas être déduit de `personal_status`, dont
les libellés `male` / `female` sont peut-être faux.

## 7. Analyse quantitative

**Disparités observées** : les moins de 25 ans sont refusés à 69 % contre 56 % (ratio
d'acceptation 0,698, sous la règle des 4/5). Une partie de l'écart reflète un risque réel plus
élevé (49 % de défaut contre 25 %), mais à risque égal, un bon payeur jeune est un peu plus
souvent refusé à tort (FPR 50 % contre 46 %). Le groupe `female div/dep/mar` est le plus refusé
(70 %, FPR 59 %). Les écarts sur `male mar/wid`, `male div/sep` et `foreign_worker=no` reposent
sur 6 à 12 personnes : non concluants.

**Atténuation** (`reports/fairness_mitigated.txt`, attribut `age`) :

| Stratégie | Coût | Δ coût | Écart de parité | Ratio d'acceptation | Écart EO | Attribut en production |
|---|---|---|---|---|---|---|
| Champion | 105 | — | 0,133 | 0,70 | 0,042 | oui |
| Sans la colonne `age` | 111 | +5,7 % | 0,154 | 0,60 | 0,094 | non |
| ThresholdOptimizer, objectif accuracy | 248 | +136,2 % | 0,040 | 0,96 | 0,037 | oui |
| ThresholdOptimizer, objectif coût | 120 | +14,3 % | 0,013 | 0,97 | 0,117 | oui |
| ExponentiatedGradient, objectif coût | 116 | +10,5 % | 0,065 | 0,83 | 0,118 | non |

- Retirer la colonne aggrave la situation (ratio 0,60) : l'âge se devine à 0,77 d'AUC.
- ThresholdOptimizer optimisé pour l'accuracy ne refuse plus que 7 % des demandes et fait plus
  que doubler le coût : à proscrire.
- ThresholdOptimizer optimisé pour le coût atteint la parité (0,97) mais applique un seuil
  différent selon l'âge : traitement explicitement différencié, difficilement défendable pour
  un crédit en Europe.
- ExponentiatedGradient franchit la règle des 4/5 (0,83) sans utiliser l'âge en production,
  pour +10,5 % de coût, mais ses décisions sont tirées au sort entre plusieurs modèles.
- **Décision** : pas de mitigation déployée dans ce prototype. Recommandation : ré-entraînement
  sous contrainte (in-processing) validé sur un jeu plus grand et plus récent, avec validation
  par un responsable conformité ; en attendant, surveillance du taux de refus par groupe en
  production (panneau Grafana du Lab 7).

**SHAP** (`LinearExplainer`, log-odds) : variables les plus influentes `checking_status` (0,534),
`savings_status` (0,278), `installment_commitment` (0,253), `credit_history` (0,247), `purpose`
(0,230). Attributs sensibles : `personal_status` **6e sur 20** (0,229), `foreign_worker` 16e
(0,042), `age` 17e (0,037). Cas locaux (`reports/explanations_local.md`) :
- refus le plus net (demande 230, P(bad) 0,884) : compte courant négatif (+0,63), autres crédits
  bancaires (+0,52), aucun bien (+0,37) ;
- acceptation la plus nette (demande 160, P(bad) 0,032) : pas de compte courant (−0,68),
  mensualité faible (−0,54), épargne inconnue (−0,53) ;
- **cas limite** (demande 807, P(bad) 0,318, accordée de justesse) : le principal motif d'accord
  est `foreign_worker = no` (−0,52) ; la décision **bascule vers le refus** si l'on change
  seulement l'âge (`<25`), la situation personnelle (`female div/dep/mar` ou `male div/sep`) ou
  la nationalité (`foreign_worker = yes`). C'est un traitement différencié direct sur trois
  attributs protégés.

## 8. Considérations éthiques

- **Biais historiques** : le modèle reproduit les décisions et défauts d'une banque des années
  1970, période de pratiques de crédit différentes ; il apprend des corrélations entre statut
  personnel, âge, nationalité et risque qui ne sont pas des causes.
- **Discrimination directe et indirecte** : les trois attributs protégés sont des entrées du
  modèle (discrimination directe, démontrée sur le cas limite), et leurs proxies (logement,
  emploi, durée) rendent leur simple retrait insuffisant (discrimination indirecte).
- **Coût social des erreurs** : un faux positif prive un bon payeur d'un crédit (46 % des bons
  payeurs refusés à tort, 50 % chez les moins de 25 ans) ; un faux négatif expose l'emprunteur au
  surendettement. Le seuil, choisi pour le coût de la banque, privilégie fortement le refus.
- **Qualité des données sensibles** : le codage douteux de `personal_status` rend toute
  conclusion sur le sexe fragile.

## 9. Mises en garde et recommandations

- Ne **pas** utiliser ce modèle pour décider réellement d'un crédit, ni hors de son contexte
  d'origine (population allemande 1973-1975).
- Ne pas interpréter les valeurs SHAP comme des causes : elles décrivent le modèle, pas le
  comportement des emprunteurs.
- Avant tout usage réel : données récentes et représentatives de la population servie, retrait
  ou contrôle des attributs protégés et de leurs proxies, ré-audit d'équité sur des groupes
  d'au moins 30 personnes, intervention humaine documentée sur chaque refus, explication
  compréhensible remise au demandeur, surveillance continue (drift, taux de refus par groupe)
  et réévaluation périodique de la Model Card à chaque nouveau champion.

## 10. Sécurité de la chaîne

- **Image durcie** : base Docker Hardened Images `dhi.io/python:3.12-debian13` (distroless :
  ni shell, ni gestionnaire de paquets, utilisateur non-root 65532). Trivy 0.75.0, CVE HIGH :
  **51 → 20** (`reports/trivy_critical.txt` → `reports/trivy_distroless.txt`), 87 → 41 paquets
  Debian, 0 CRITICAL ; l'image durcie répond à l'identique (même probabilité, `healthy`).
- **ModelScan** : le modèle servi est au format ONNX, sans code exécutable (« No issues found ») ;
  un pickle piégé de démonstration est détecté en CRITICAL (`posix.system`). Les pickles ne sont
  jamais chargés ni commités.
- **RBAC** : l'API tourne sous un ServiceAccount dédié `scoring-sa`, sans droit sur l'API
  Kubernetes ni jeton monté (`k8s/rbac-scoring.yaml`), appliqué par GitOps.
- **Secrets** : aucun secret dans Git ; identifiants S3 et MLflow fournis par External Secrets
  Operator (`ExternalSecret`) ; `.env`, `.dvc/config.local` et URL de webhook hors du dépôt.

## 11. Cadre réglementaire

- **AI Act (règlement UE 2024/1689)** : l'évaluation de la solvabilité et l'établissement d'une
  note de crédit des personnes physiques relèvent de l'annexe III, point 5 b) : système d'IA à
  **haut risque**. Le règlement « Digital Omnibus » (UE) 2026/1744 (JO du 24 juillet 2026, en
  vigueur le 27 juillet 2026) a reporté les obligations des systèmes de l'annexe III au
  **2 décembre 2027** (au lieu du 2 août 2026) : gestion des risques, gouvernance des données,
  documentation technique, journalisation, transparence, contrôle humain, exactitude,
  robustesse et cybersécurité. La directive (UE) 2023/2225 sur le crédit aux consommateurs
  s'applique dès le 20 novembre 2026 (droit à une intervention humaine).
- **RGPD art. 22** : un refus de crédit fondé sur ce score est une décision automatisée produisant
  des effets juridiques (CJUE, C-634/21 *SCHUFA*, 7 décembre 2023) : intervention humaine,
  droit de contester et explication compréhensible de la logique (CJUE, C-203/22, 27 février
  2025) ; `reports/explanations_local.md` en est le brouillon.
- Détail et plan de mise en conformité : `reports/compliance-ai-act.md`.
