# ADR-0001 — Déployer l'API de scoring sur Google Cloud Run

- **Statut :** accepté
- **Date :** 2026-12-31
- **Auteur(s) :** @marzouka22
- **Relu par :** à faire relire par le partenaire de binôme
- **Périmètre :** socle (déploiement cloud, Module 10)
- **Liens :** image publiée par la CI du Lab 6, `labs/m10-capstone/README.md` (« Déployer sur le cloud »)

## Contexte

Le mini-projet exige une API publique en HTTPS (`/health`, `/predict`, `/docs`, `/metadata`)
servant le modèle `@champion`, joignable depuis un téléphone via le QR code du poster. Le socle
reste sur le cluster kind local (8 Go de RAM, inaccessible depuis Internet). Contraintes :
budget étudiant (crédit Google Cloud de 50 $ à partager avec deux autres projets), aucun secret
dans Git, une URL stable jusqu'à la publication des notes, et l'image `scoring-api` déjà
construite, testée et publiée par la CI sur GHCR (port 8000, modèle ONNX embarqué).

## Options envisagées

| Option | Avantages | Inconvénients |
|---|---|---|
| Google Cloud Run (image GHCR) | HTTPS et URL fournis, scale-to-zero, 2 M de requêtes gratuites par mois, accepte l'image publique de GHCR sans la recopier | Carte bancaire demandée à l'ouverture, démarrage à froid de quelques secondes |
| Azure Container Apps | Azure for Students sans carte (100 $) | Inscription et configuration plus longues, crédit séparé du reste |
| Cluster managé (GKE) + KServe | Reproduit exactement le socle (canary, autoscaling KPA) | Coût continu des nœuds (plusieurs dizaines de $ par mois), incompatible avec le budget |
| Statu quo : kind local + tunnel (ngrok) | Gratuit | URL instable, dépend du PC allumé, refusé par l'exigence « fournisseur cloud » |

## Décision

Nous déployons l'image `ghcr.io/marzouka22/mlops-cours-2026/scoring-api:2.1.13` (modèle v14,
`@champion`) sur **Cloud Run**, région `europe-west1`, facturation à la requête, 0 à 3
instances, 1 vCPU / 512 Mio, accès public, port conteneur 8000 et sonde de démarrage TCP sur
8000. Raison principale : un coût quasi nul (scale-to-zero, quota gratuit) pour une URL HTTPS
stable, en réutilisant telle quelle l'image testée par la CI.

## Conséquences

- **Positives :** URL publique `https://scoring-api-954660959573.europe-west1.run.app`, même
  image que la production de lab (traçabilité CI → GHCR → cloud), aucun identifiant cloud dans
  le dépôt, budget d'alerte de 5 $ (alertes seules, sans plafond qui couperait le service).
- **Négatives / dette acceptée :** démarrage à froid de quelques secondes après une période sans
  trafic ; déploiement manuel (console puis `gcloud`) et non automatique par la CI ; pas de
  canary ni de monitoring Prometheus côté cloud (ceux du socle restent sur kind). Piège
  rencontré : la sonde de démarrage créée par la console restait sur le port 8080 alors que le
  conteneur écoute sur 8000 (révisions 00001 et 00002 en échec), corrigé par
  `gcloud run services update --port 8000 --startup-probe tcpSocket.port=8000`.
- **Vérification :** `curl $URL/health` répond `{"status":"ok","model_loaded":true}`,
  `/metadata` affiche la même version que `scoring-model@champion`, et une prédiction réussit
  depuis `/docs` sur un téléphone en 4G. À rouvrir si la version servie diverge du champion ou
  si l'alerte de budget se déclenche.
