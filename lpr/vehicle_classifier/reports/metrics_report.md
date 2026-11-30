# Reporte de métricas — clasificador de vehículos

Accuracy global en test (held-out): **97.1%**
Imágenes de test: 2513

## Precision / Recall / F1 por clase

```
              precision    recall  f1-score   support

        Auto      0.997     0.960     0.978      1365
   Bicicleta      0.968     0.976     0.972       245
   Camioneta      0.967     1.000     0.983       262
        Moto      0.865     1.000     0.928        90
      Pickup      0.973     0.985     0.979       261
         SUV      0.904     0.976     0.939       290

    accuracy                          0.971      2513
   macro avg      0.946     0.983     0.963      2513
weighted avg      0.973     0.971     0.972      2513

```

## Matriz de confusión

Ver `confusion_matrix.png` en esta misma carpeta.

## Cómo leer esto

- Precision baja en una clase = el modelo la usa de más (falsos positivos).
- Recall bajo en una clase = el modelo la deja pasar / confunde con otra (falsos negativos) — normalmente por poca cantidad de imágenes de esa clase en el dataset de origen.
- Si alguna clase quedó con pocas imágenes de test, ese número es menos confiable (más variable) que el de clases con más ejemplos.
