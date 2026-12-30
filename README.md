# Cours MLOps — repo du cours (2026)

Repo de travail du cours **Machine Learning Operations** (36 h, cycle ingénieur informatique).
Vous le copiez au Lab 0 et vous y travaillez **jusqu'à la soutenance** : chaque lab y ajoute
une brique, et le résultat final est votre mini-projet.

> [!NOTE]
> **En binôme**, deux organisations au choix : un repo commun (un membre le crée à partir de
> celui-ci, bouton **Use this template** ou fork, l'autre le clone) ou deux repos coordonnés
> (chacun crée le sien). Ajoutez votre partenaire et l'enseignant comme collaborateurs.
> Détails : Lab 0, étape 3.

## Projet en ligne

| | |
|---|---|
| **URL** | https://scoring-api-954660959573.europe-west1.run.app |
| **Essayer depuis un téléphone** | https://scoring-api-954660959573.europe-west1.run.app/docs (`POST /predict` > *Try it out*) |
| **Fournisseur** | Google Cloud Run, région `europe-west1` (Belgique), projet `mlops-scoring-519322` |
| **Image** | `ghcr.io/marzouka22/mlops-cours-2026/scoring-api:2.1.13` (publiée par la CI, modèle v14 = `@champion`) |
| **Décision** | [ADR-0001](docs/adr/0001-deploiement-cloud-run.md) |

Le service descend à zéro instance sans trafic : la première requête peut prendre quelques
secondes (démarrage à froid).

**Procédure de déploiement** (Cloud Shell ou poste avec `gcloud`) :

```bash
gcloud run deploy scoring-api \
  --image ghcr.io/marzouka22/mlops-cours-2026/scoring-api:<tag> \
  --region europe-west1 --project mlops-scoring-519322 \
  --port 8000 --startup-probe tcpSocket.port=8000,timeoutSeconds=240,periodSeconds=240,failureThreshold=1 \
  --allow-unauthenticated --cpu 1 --memory 512Mi --min-instances 0 --max-instances 3
```

Pré-requis : le package GHCR `scoring-api` est public ; un budget avec alertes est configuré
sur le compte de facturation ; aucun identifiant cloud n'est stocké dans le dépôt.

**Vérification :**

```bash
URL=https://scoring-api-954660959573.europe-west1.run.app
curl -fsS "$URL/health"
curl -fsS "$URL/metadata"
uv run python packaging/sample_request.py > /tmp/request.json
curl -fsS -X POST "$URL/predict" -H "Content-Type: application/json" -d @/tmp/request.json
```

## Démarrage

```bash
git clone git@github.com:VOTRE_USER/mlops-cours-2026.git && cd mlops-cours-2026
make prefetch    # avant la séance : images du socle (~3 Go)
make up          # cluster kind + registry + stockage S3 (SeaweedFS) + MLflow
make pf          # accès depuis le poste : S3 :8333, filer :8888, MLflow :5000
uv sync          # environnement Python du cours (Python 3.12)
```

Puis suivez le [Lab 0](labs/m0-setup/README.md) jusqu'au bout : `make check-m0` n'est vert
qu'une fois toutes ses étapes faites (bucket de test, smoke tests, premier commit).

Prérequis : Docker, kind, kubectl, helm, k9s, uv, git (installés au Lab 0).
**16 Go de RAM requis** à partir du Lab 2 (8 Go suffisent pour les Labs 0 et 1) : sinon,
prévenez l'enseignant dès la première séance (poste de l'école, VM, ou binôme équipé).

## Contenu

| Dossier | Rôle |
|---|---|
| `labs/` | Énoncés des 10 labs (0 à 9) et du mini-projet, scripts `check.sh` ([sommaire](labs/README.md)) |
| `infra/` | Installation des briques (`versions.env` = versions de référence) |
| `dataset.yaml`, `src/` | Contrat de données et code socle (credit scoring par défaut) |
| `docs/` | Gabarits du mini-projet : journal, ADR, dataset card, rapport, soutenance, syllabus |
| `rag/` | Projet Python isolé du Lab 9 (LLMOps) |
| `tools/` | Générateur PDF des énoncés, vérificateur énoncé ↔ fichiers |

Le reste (pipelines, API, manifests, monitoring…) est créé par vous, lab après lab.

## Le mini-projet en bref

Socle vérifié par `make check-m0` … `make check-m8` + une **extension personnelle** par étudiant
+ soutenance de 25 minutes avec **défi en direct**. Jalons : J0 (fin S3), J1 (fin S8),
J2 (fin S11), tag `final` 48 h avant la soutenance. Tout est dans
[`labs/m10-capstone/README.md`](labs/m10-capstone/README.md).

> [!TIP]
> Au jalon J1, remplacez ce README par celui de votre projet (le sommaire du cours reste dans
> `labs/README.md`).

## Signaler une erreur

Ouvrez une *issue* sur le repo du cours (`mlops-itbs-2026/mlops-cours-2026`) ; les corrections par
pull request sont bienvenues, en particulier pour le troubleshooting et les versions d'outils.
