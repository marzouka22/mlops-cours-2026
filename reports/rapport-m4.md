# Rapport — Lab 4 : packaging du modèle

Binôme : Salim Marzouka · Dataset : `german-credit` · Modèle : `scoring-model` v12 (alias `champion`, enregistré par le pipeline à 3 gates du Lab 3)

## 1. Comparatif des tailles

Taille mesurée par `docker image inspect -f '{{.Size}}'` (mesure utilisée par `make check-m4`) ; CVE comptées par Trivy 0.75.0 (`--severity HIGH,CRITICAL`, base du 26/12/2026).

| Image | Taille | CVE HIGH + CRITICAL |
|---|---|---|
| `scoring-api:naive` | 2 211 Mo | 423 (HIGH 416, CRITICAL 7) |
| `scoring-api:optimized` | **429 Mo** | **53 (HIGH 53, CRITICAL 0)** |
| `scoring-api:bentoml` | 1 415 Mo | 178 (HIGH 174, CRITICAL 4) |

Remarque : avec le stockage containerd de Docker, `docker image inspect` compte les couches compressées **et** décompressées. La première version de l'image optimisée affichait 536 Mo (compressée 125 Mo) ; elle a été allégée à 429 Mo avec `pip install --no-compile` et la suppression des dossiers `tests/` et `__pycache__` des dépendances dans le stage `builder`.

## 2. Comparatif des latences

`reports/benchmark.md` : 1 000 appels par backend après 10 appels de chauffe, x86_64, Python 3.12.16, PC portable 12 CPU / 8 Go de RAM.

| Backend | P50 (ms) | P95 (ms) | P99 (ms) |
|---|---|---|---|
| sklearn_pipeline | 3,127 | 3,529 | 3,748 |
| onnx_python | 0,064 | 0,067 | 0,070 |
| onnx_batch_100 | 0,267 | 0,278 | 0,291 |

Accélération ONNX contre scikit-learn (P50, 1 ligne) : **× 48,9**. Un lot de 100 demandes coûte 0,27 ms, soit 0,003 ms par demande.

## 3. Interprétation

- **Pourquoi l'image optimisée est-elle plus petite ?** Base `python:3.12-slim` au lieu de `python:3.12` (87 paquets Debian contre 471) ; build multi-stage : les dépendances sont installées dans un stage `builder` et seul `/deps` est copié ; `.dockerignore` en liste blanche (seuls `dataset.yaml`, `src/dataset_config.py`, `serve.py` et le modèle sont copiés) ; ni MLflow ni scikit-learn ni SciPy : ONNX Runtime suffit pour l'inférence. Résultat : 5 fois plus petite que l'image naïve. Elle est aussi plus sûre : utilisateur non-root `ml` (UID 10001), `HEALTHCHECK`, et surtout aucun secret, alors que l'image naïve embarque `.env` (identifiants S3) et `.git` à cause du `COPY . /app`, et tourne en root.
- **Pourquoi ONNX est-il plus rapide que scikit-learn ?** Le pipeline scikit-learn passe par pandas et par de nombreux appels Python (ColumnTransformer, imputation, one-hot, régression), chacun avec son coût d'interprétation. ONNX Runtime exécute tout le graphe (prétraitement compris) en code C++ optimisé, en un seul appel. Les prédictions restent identiques : écart maximal de 8,7 × 10⁻⁸ sur les 200 lignes de test, et 100 % de décisions identiques au seuil 0,318.
- **Que montrent les scans ?** Trivy : la base slim divise par 8 le nombre de CVE (53 contre 423) et supprime toutes les CRITICAL ; les CVE restantes viennent des paquets Debian de la base et se corrigent en reconstruisant l'image sur une base à jour. ModelScan : le modèle ONNX ne contient aucun code (format déclaratif protobuf, ModelScan ne le lit même pas) ; un pickle piégé est détecté en CRITICAL (`posix.system`) : charger un pickle exécute du code arbitraire. Le modèle du Registry MLflow est en skops, qui n'instancie que des types autorisés.

## 4. Choix recommandé

**`scoring-api:optimized`** (poussée sous `localhost:5001/scoring-api:1.0.0`). C'est la plus petite (429 Mo : téléchargement et démarrage rapides, utile pour l'autoscaling du Lab 5), la plus rapide (0,064 ms par prédiction), la plus sûre (0 CVE CRITICAL, non-root, aucun secret, modèle ONNX sans code) et elle est traçable (labels `mlflow.model_version=12`, alias `champion`). Le modèle est figé dans l'image : une image égale une version du modèle, et le rollback consiste à redéployer le tag précédent. BentoML est plus rapide à mettre en place mais trois fois plus lourd, plus exposé (178 CVE) et sert un pickle ; il convient pour un prototype, pas pour ce service de scoring en production.

## 5. Pistes d'amélioration

- Quantization INT8 du graphe ONNX (gain limité ici : le modèle fait 11 kB, mais utile pour un modèle plus lourd).
- Image distroless ou `python:3.12-slim` reconstruite régulièrement, pour réduire les CVE Debian restantes ; scan Trivy bloquant dans la CI (Lab 6).
- Retirer pandas de l'image (l'API utilise déjà numpy pour l'inférence) pour gagner environ 45 Mo.
- Signer l'image (cosign) et générer un SBOM pour la chaîne d'approvisionnement.
- Plusieurs workers uvicorn et test de charge Locust pour mesurer le débit sous charge (Lab 5).
