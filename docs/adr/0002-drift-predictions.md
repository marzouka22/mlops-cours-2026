# ADR-0002 — Surveiller les prédictions sans label, puis la performance avec la vérité terrain différée

- **Statut :** proposé
- **Date :** 2026-12-31
- **Auteur(s) :** @marzouka22
- **Relu par :** à faire relire par le partenaire de binôme
- **Périmètre :** extension ext/drift-predictions
- **Liens :** issue de déclaration de l'extension, PR `ext/drift-predictions`, ADR-0001, Lab 6 (CT), Lab 7 (monitoring)

## Contexte

Le Lab 7 surveille les **entrées** (PSI par variable) et le service (latence, erreurs). Mais
pour un crédit, l'issue réelle (rembourse ou non) n'est connue que des mois après la décision :
pendant ce temps, on ne sait pas si le modèle se trompe davantage. Il faut donc des signaux
utilisables **sans label**, puis une mesure de la performance **réelle** quand les labels
arrivent, sans confondre les deux. Contraintes : PC de 8 Go (pas de base de données en plus),
stack déjà en place (Loki, Pushgateway, Prometheus, S3 SeaweedFS, webhook CT du Lab 6), aucun
seuil ni colonne en dur hors de `dataset.yaml` et des variables d'environnement du job.

## Options envisagées

| Option | Avantages | Inconvénients |
|---|---|---|
| Drift des entrées seul (statu quo, Lab 7) | Déjà en place | Une variable peut dériver sans effet sur les décisions, et inversement ; aucune mesure de la qualité réelle |
| Drift des scores et du taux de décision (PSI, Evidently) | Disponible immédiatement, un seul indicateur résume l'effet de toutes les entrées sur le modèle | Ne dit pas si le modèle se trompe : un changement de population légitime le déclenche aussi |
| Performance réelle sur vérité terrain jointe par identifiant | Seul signal qui mesure vraiment la qualité (ROC AUC, coût métier) | Arrive avec des mois de retard, échantillon petit au début |
| Base de données des prédictions (PostgreSQL) | Requêtes SQL, jointures faciles | Une brique lourde de plus sur 8 Go ; Loki + archive S3 suffisent au volume du projet |

## Décision

Nous combinons les deux signaux, avec des **alertes distinctes** :

1. l'API journalise chaque prédiction avec un `request_id` (en-tête `X-Request-ID` du client,
   sinon généré) et un horodatage ; un CronJob toutes les 5 minutes l'archive sur S3 (journal
   durable, Loki ne garde que 72 h) ;
2. **drift des prédictions** (alerte `ScoringPredictionDrift`, warning) : PSI Evidently des
   scores et des décisions sur des fenêtres glissantes de 15 et 60 minutes contre la référence
   (scores du champion sur `test.csv`), ou écart du taux de refus de plus de 15 points ;
3. **dégradation de performance** (alerte `ScoringPerformanceDegradation`, critique,
   `ct_trigger`) : ROC AUC réelle < 0,70 (`promotion_threshold`) ou coût par décision > 1,3 fois
   la référence, seulement à partir de 100 demandes étiquetées ; le job peut appeler le webhook
   de ré-entraînement du Lab 6.

Raison principale : le signal sans label protège pendant les mois d'attente, et seul le signal
avec label justifie un ré-entraînement. Les seuils viennent de la convention du crédit (PSI
0,25), de `dataset.yaml` (0,70) et d'une marge de 30 % sur le coût de référence.

## Conséquences

- **Positives :** alerte précoce sans attendre les labels ; mesure réelle du coût métier ;
  aucune nouvelle brique lourde (Loki, S3, Pushgateway réutilisés) ; ré-entraînement déclenché
  sur une preuve, pas sur une suspicion.
- **Négatives / dette acceptée :** vérité terrain simulée (retard de minutes au lieu de mois,
  labels tirés de `test.csv`, concept drift paramétré) ; le PSI des scores réagit à tout
  changement de population, même sans perte de qualité (faux positifs à discuter) ; référence
  de 200 demandes seulement ; fenêtres courtes adaptées à la démo, à allonger en production
  (jours, semaines) ; à rouvrir si les fausses alertes de drift dépassent une par semaine.
- **Vérification :** `tests/test_drift_predictions.py` (identifiant journalisé, PSI, Evidently,
  jointure, ROC AUC égale à scikit-learn, retard des labels, seuils de dégradation) ; démo : une
  dérive injectée déclenche `ScoringPredictionDrift` avant que `ScoringPerformanceDegradation`
  confirme la baisse avec la vérité terrain.
