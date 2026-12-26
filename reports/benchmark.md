# Benchmark de latence — german-credit, modèle v12

1000 appels par backend, après 10 appels de chauffe · x86_64 · Python 3.12.16

| Backend | P50 (ms) | P95 (ms) | P99 (ms) |
|---|---|---|---|
| sklearn_pipeline | 3.127 | 3.529 | 3.748 |
| onnx_python | 0.064 | 0.067 | 0.070 |
| onnx_batch_100 | 0.267 | 0.278 | 0.291 |

Accélération ONNX vs scikit-learn (P50, 1 ligne) : x48.9
