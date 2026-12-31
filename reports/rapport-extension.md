# Extension ★★★ — Drift sur les prédictions et performance réelle différée

**Branche :** `ext/drift-predictions` (puis `fix/prediction-monitor-evidently`) · **Décision :**
[ADR-0002](../docs/adr/0002-drift-predictions.md) · **Code :** `monitoring/drift_predictions/`
· **Tests :** `tests/test_drift_predictions.py` (14 tests). Les heures sont celles de Tunis (UTC+1).

## 1. Problème

Le Lab 7 surveille ce que le modèle **reçoit** (PSI par variable) et la santé du service. Pour un
crédit, l'issue réelle (le client rembourse ou non) n'est connue que des mois après la décision :
pendant ce temps, rien ne dit si le modèle se trompe davantage. L'extension ajoute deux niveaux :
ce que le modèle **répond** (scores et décisions, disponibles tout de suite, sans label) et ce
qu'il **vaut réellement** (ROC AUC et coût métier, calculés quand la vérité terrain arrive).

## 2. Architecture

1. **Traçabilité :** l'API (version 2.1.17) lit l'en-tête `X-Request-ID` (ou en génère un),
   le renvoie et l'écrit avec un horodatage dans chaque ligne de journal de prédiction (Loki).
2. **Vérité terrain simulée :** `traffic.py --labels-out` note l'issue réelle de chaque demande ;
   `ground_truth.py` ne la publie sur S3 qu'après un retard (10 min pour la démo, des mois en
   réalité). `--concept-drift P` fait passer une part P des bons payeurs en défaut.
3. **Job `prediction-monitor` (CronJob, 5 min) :** lit Loki, archive sur S3, calcule le PSI
   Evidently des scores et des décisions sur des fenêtres de 15 et 60 min contre la référence
   (scores du champion v14 sur `test.csv` : refus 58,5 %, ROC AUC 0,803, coût 0,525), joint les
   labels par `request_id` sur les 30 dernières minutes, puis pousse les métriques au Pushgateway.
4. **Deux alertes distinctes :** `ScoringPredictionDrift` (warning : PSI des scores > 0,25 sur
   15 min et > 0,125 sur 60 min, ou refus à ±15 points) et `ScoringPerformanceDegradation`
   (critique, `ct_trigger` : au moins 100 labels et ROC AUC < 0,70 ou coût > 1,3 × la référence).

## 3. Ligne de base (trafic normal, 16:06)

17 882 prédictions sur 60 min, PSI des scores 0,001, refus 58,5 % (référence 58,5 %) ;
9 635 demandes étiquetées : ROC AUC **0,807** (référence 0,803), coût **0,520** (0,525). La
production se comporte comme le jeu de test : aucune alerte.

## 4. Démo : dérive des entrées et du monde réel

À **16:11:34**, trafic dérivé : clients plus jeunes (`age` × 0,6), montants plus élevés
(`credit_amount` × 2,5) et 40 % des bons payeurs qui ne remboursent plus (concept drift).

| Heure | Délai | Événement |
|---|---|---|
| 16:11:34 | 0 | Début de la dérive ; taux de refus 58,5 % → 67,6 % |
| 16:20 | +8,5 min | PSI des scores 0,19 : sous le seuil (fenêtre encore mixte) |
| 16:21:02 | +9,5 min | `ScoringDataDrift` (Lab 7) : les **entrées** ont changé |
| 16:25 | +13,5 min | PSI des scores **0,402** : `DÉRIVE`, alerte en attente (`for: 5m`) |
| 16:30:53 | +19 min | **`ScoringPredictionDrift` notifiée** (webhook), sans aucun label |
| 16:30 | +19 min | Labels de la période dérivée : coût **0,722 > 0,683** (1,3 × 0,525) |
| 16:35:53 | +24 min | **`ScoringPerformanceDegradation` notifiée** : la vérité terrain confirme |
| 16:40 | +28,5 min | ROC AUC **0,674** : passe à son tour sous 0,70 |
| 16:46 | +34,5 min | Plateau : PSI ≈ 0,44, coût ≈ 0,97, ROC AUC ≈ 0,66 |

Retour au trafic normal à 16:54:18. Résolution attendue : environ 15 à 20 min pour
`ScoringPredictionDrift` (fenêtre de 15 min), 40 à 45 min pour `ScoringPerformanceDegradation`
(10 min de retard des labels plus 30 min de fenêtre).

## 5. Ce que la démo montre

- **L'alerte précoce précède la preuve :** 5 minutes d'avance ici, des mois avec un vrai délai
  de remboursement. C'est elle qui protège pendant l'attente.
- **Le coût métier réagit avant la ROC AUC (10 min d'avance) :** les nouveaux mauvais payeurs
  ont des profils de bons payeurs, ils sont **acceptés** et chacun coûte 5 (faux négatif). L'AUC,
  qui ne mesure que le classement, baisse plus lentement. D'où les deux critères.
- **Surveiller la seule décision ne suffit pas :** PSI des décisions 0,037 contre 0,455 pour les
  scores ; le taux de refus (+9,3 points) n'atteint pas le seuil de 15 points.
- **Fausses alertes :** le PSI des scores réagit à tout changement de population, même sans perte
  de qualité (par exemple une campagne vers les jeunes). C'est pourquoi `ScoringPredictionDrift`
  n'est qu'un warning qui demande une analyse, et que seule `ScoringPerformanceDegradation`
  (prouvée par les labels) peut déclencher le ré-entraînement du Lab 6.

## 6. Difficultés et limites

- **Image cassée par un nettoyage trop agressif :** le Dockerfile supprimait tous les dossiers
  `tests/` des dépendances, dont le module `evidently.legacy.tests` dont Evidently a besoin
  (`ModuleNotFoundError` au premier vrai calcul). Corrigé en 1.0.1 : tester l'image construite,
  pas seulement le code.
- **Fenêtres réglées pendant la démo :** sur 6 h, les labels dérivés étaient noyés (fenêtre
  ramenée à 30 min) ; la lecture Loki limitée à 20 000 lignes ne couvrait que 17 min sur la
  fenêtre « 60 min » (limite relevée à 100 000, archive S3 rendue incrémentale, image 1.0.2).
- **Limites assumées :** vérité terrain simulée (minutes au lieu de mois, labels tirés de
  `test.csv`) ; référence de 200 demandes seulement ; en production, des fenêtres de jours ou
  de semaines et une revue humaine avant tout ré-entraînement.
