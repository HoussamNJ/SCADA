# Évaluation de la fusion multimodale visage + empreinte

Résultats reproductibles :

```bash
python scripts/evaluate_fusion.py --lfw data/datasets/lfw --fvc data/datasets/fvc
```

Le script produit `fusion_results.json` et les figures `fusion_*.png` de ce dossier. Il utilise le code de production : `app/biometrics/face.py` (YuNet + SFace), `app/biometrics/fingerprint.py` (`extract`, `count_matches`) et `app/biometrics/fusion.py` (`fuse`). La première exécution dure environ 45 minutes sur 8 cœurs CPU, à cause des 50 400 comparaisons d'empreintes. Les suivantes durent environ 2 minutes grâce au cache `data/datasets/fvc_cache/`. Graine aléatoire : 42.

## 1. Protocole

| | Visage | Empreinte |
|---|---|---|
| Jeu de données | **LFW** : 158 identités ayant au moins 10 photos | **FVC2002 DB1-DB3 B + FVC2004 DB1-DB3 B** : 6 capteurs × 10 doigts × 8 impressions |
| Gabarit | moyenne de 3 photos (comme en production) | impression 1, un seul gabarit (comme `enrolment_service`) |
| Sondes | 7 autres photos par identité | impressions 2 à 8 (TIF converti en PNG en mémoire) |
| Échecs d'acquisition | FTE 0 / 158, FTA 0 / 1 106 | FTE 0 / 60, FTA 0 / 420 (10 / 420 sur empreinte partielle) |

**Sujets chimériques.** Aucune base publique ne contient le visage et l'empreinte des mêmes personnes. Chaque doigt FVC est donc associé à une identité LFW tirée au hasard, ce qui donne un « sujet virtuel ». Cette méthode suppose les deux modalités indépendantes, hypothèse habituelle en évaluation multimodale. Vingt appariements aléatoires sont tirés pour vérifier que le résultat ne dépend pas d'une association particulière (§5).

**Tentatives.**
- Authentique : sonde k du sujet i contre le gabarit du sujet i.
- Imposteur « zéro effort » : sonde k du sujet j (visage et doigt de j) contre le gabarit du sujet i, avec i ≠ j.
- Chaque pli contient 30 sujets virtuels, soit **210 tentatives authentiques et 6 090 tentatives d'imposteurs**.

**Séparation calibration / test.** La séparation se fait par doigt : les doigts 101 à 105 de chaque capteur forment le pli de calibration (A), les doigts 106 à 110 le pli de test (B). Aucun doigt, aucune identité et aucun score n'apparaît des deux côtés. Les bornes, le poids et les seuils sont estimés sur A seulement, figés, puis mesurés sur B. Le découpage inverse (calibration sur B, test sur A) est publié comme contrôle de stabilité (§4).

**Échec d'acquisition.** Un échec d'acquisition sur une sonde rejette la tentative, quelle que soit la méthode.

## 2. Règle de fusion et calibration (pli A)

Fusion au niveau des scores (ISO/IEC TR 24722) :

1. Normalisation min-max robuste avec écrêtage : la médiane des imposteurs donne 0, la médiane des authentiques donne 1.
2. Somme pondérée : `S = w · norm(visage) + (1 − w) · norm(empreinte)`.

| Paramètre | Valeur calibrée | Règle de choix |
|---|---|---|
| Bornes visage (cosinus) | 0,103 → 0,742 | médianes imposteurs / authentiques |
| Bornes empreinte (correspondances) | 2 → 28,5 | médianes imposteurs / authentiques |
| Poids du visage `w` | **0,55** | FRR minimal à FAR ≤ 0,1 % ; ex aequo départagés par l'EER (figure `fusion_weight.png`) |
| Seuil LOW / HIGH `FUSION_THRESHOLD` | **0,273** | FAR ≤ 0,1 % sur la calibration |
| Plancher visage `FUSION_FACE_FLOOR` | **0,31** (cosinus) | seuil visage à FAR ≤ 1 % sur la calibration (justification au §3) |
| Seuil CRITICAL `FUSION_THRESHOLD_CRITICAL` | **0,56** | > max(w, 1 − w) : aucune modalité seule, même parfaite, ne suffit. Le visage doit aussi atteindre `FACE_THRESHOLD` (0,40) |

Ces valeurs sont celles de `app/config.py` et de `.env.example`.

![Choix du poids](fusion_weight.png)

## 3. Résultats sur le pli de test (B)

| Méthode | FAR zéro effort | borne sup. 95 % | FRR | EER | Acceptation avec fausse empreinte* |
|---|---|---|---|---|---|
| Visage seul (seuil 0,40) | 0,066 % (4 / 6 090) | 0,150 % | 0,48 % (1 / 210) | 0,46 % | 0,07 % (4 / 6 090) |
| Empreinte seule (seuil 15) | 0 % (0 / 6 090) | 0,049 % | **43,33 %** (91 / 210) | 14,29 % | 56,67 % (3 451 / 6 090) |
| Fusion pondérée sans plancher | 0,016 % (1 / 6 090) | 0,078 % | 0,48 % (1 / 210) | **0,39 %** | **53,53 %** (3 260 / 6 090) |
| **Fusion pondérée + plancher visage (production LOW / HIGH)** | **0,016 %** (1 / 6 090) | 0,078 % | **0,48 %** (1 / 210) | — | **0,44 %** (27 / 6 090) |
| **Fusion, seuil critique + visage ≥ 0,40 (production CRITICAL)** | **0 %** (0 / 6 090) | 0,049 % | 18,57 % (39 / 210) | — | 0,03 % (2 / 6 090) |
| Somme simple (w = 0,5) | 0,016 % (1 / 6 090) | 0,078 % | 0,48 % (1 / 210) | 0,39 % | 57,16 % |
| Règle max | 0,066 % (4 / 6 090) | 0,150 % | 0,48 % (1 / 210) | 0,46 % | 56,70 % |
| Règle min | 0 % (0 / 6 090) | 0,049 % | 30,48 % (64 / 210) | 11,40 % | 8,97 % |
| Décision ET (visage ≥ 0,40 et empreinte ≥ 15) | 0 % (0 / 6 090) | 0,049 % | 43,33 % (91 / 210) | — | 0,03 % |
| Décision OU | 0,066 % (4 / 6 090) | 0,150 % | 0,48 % (1 / 210) | — | 56,70 % |

\* *Scénario d'usurpation de l'empreinte* : l'imposteur présente son propre visage avec une fausse empreinte de la victime. Le score d'empreinte est pris égal au score authentique de la victime, ce qui est un cas défavorable : une vraie fausse empreinte ferait plutôt moins bien.

![Comparaison des méthodes](fusion_comparison.png)

![Courbes DET](fusion_det.png)

Ce que montrent les mesures :
- **L'empreinte seule est faible sur FVC.** Son EER est de 14,3 % et son FRR de 43 % au seuil de production (15 correspondances). Les impressions FVC sont volontairement difficiles (déplacement, rotation, pression, peau sèche ou humide), et l'appariement RootSIFT + RANSAC n'est pas un algorithme à minuties. En revanche, aucun imposteur ne dépasse 6 correspondances (`fusion_fp_distributions.png`) : le seuil de 15 garde une marge réelle contre les acceptations à tort.
- **La fusion pondérée fait mieux que chaque modalité seule.** Sur le pli de test, le FAR passe de 4 à 1 acceptation à tort sur 6 090 par rapport au visage seul, à FRR égal (1 / 210), et l'EER passe de 0,46 % à 0,39 %. Le gain reste modeste sur un seul pli ; les 20 appariements du §5 le confirment.
- **La fusion par somme a une faiblesse.** Une empreinte parfaite apporte à elle seule 0,45 au score fusionné, au-dessus du seuil de 0,273. Sans protection supplémentaire, **une fausse empreinte présentée avec n'importe quel visage passe dans 53,5 % des cas**. C'est plus faible que l'ancien parcours « empreinte seule », qui exigeait en plus un TOTP. Le **plancher visage** (le visage, seule modalité protégée par la vivacité, doit au moins faiblement concorder) ramène ce taux à **0,44 %**, sans changer le FAR ni le FRR « zéro effort ».
- **Seuil CRITICAL.** Ce seuil exige que les deux modalités contribuent. Il ne laisse passer aucun imposteur et seulement 2 usurpations d'empreinte sur 6 090. Il coûte 18,6 % de faux rejets, soit environ un essai sur cinq à recommencer. La fusion étant **obligatoire en CRITICAL** (`CRITICAL_REQUIRES_FUSION`), c'est le coût assumé pour exiger deux modalités sur les commandes à impact sanitaire, qui sont rares et toujours doublées d'un TOTP. Avec le visage seul strict (seuil 0,45), le FRR serait d'environ 1 %.
- **Comparaison des règles.**
  - La règle **max** et la décision **OU** se comportent comme le visage seul et héritent de la faiblesse face à l'usurpation.
  - La règle **min** et la décision **ET** sont limitées par l'empreinte : FRR de 30 à 43 %.
  - La somme pondérée calibrée avec plancher est le meilleur compromis mesuré.

![Espace des scores normalisés](fusion_scatter.png)

![FAR / FRR selon le seuil](fusion_thresholds.png)

## 4. Stabilité : découpage inverse (calibration sur B, test sur A)

| | Pli A → test B (production) | Pli B → test A (contrôle) |
|---|---|---|
| w calibré / seuil standard | 0,55 / 0,273 | 0,45 / 0,216 |
| Fusion + plancher : FAR | 0,016 % (1 / 6 090) | 0,148 % (9 / 6 090) |
| Fusion + plancher : FRR | 0,48 % (1 / 210) | 1,43 % (3 / 210) |
| Fusion + plancher : fausse empreinte | 0,44 % (27 / 6 090) | 0,95 % (58 / 6 090) |
| Visage seul : FAR / FRR | 0,066 % / 0,48 % | 0,099 % / 1,43 % |
| CRITICAL : FAR / FRR | 0 % / 18,57 % | 0 % / 29,05 % |

Dans le sens inverse, le FAR de test (0,148 %) dépasse l'objectif de 0,1 % fixé en calibration. Avec environ 6 000 imposteurs par pli, l'objectif de 0,1 % correspond à 6 acceptations à tort : un seuil calibré sur si peu d'erreurs se transpose imparfaitement d'un pli à l'autre. C'est une limite de taille d'échantillon à signaler, pas un défaut de la règle. Le visage seul est moins bon sur ce pli lui aussi (6 / 6 090).

## 5. Stabilité sur 20 appariements aléatoires visage / empreinte

| EER sur le pli de test | moyenne | écart-type | min | max |
|---|---|---|---|---|
| Visage seul | 0,37 % | 0,28 % | 0 % | 0,95 % |
| Fusion pondérée | **0,16 %** | 0,22 % | 0 % | 0,48 % |
| Empreinte seule | 14,29 % (ne dépend pas de l'appariement) | — | — | — |

Au point de fonctionnement de production (fusion + plancher), sur les 20 appariements : FRR moyen 0,38 % (max 1,43 %), FAR moyen 0,15 % (max 0,57 %).

![Stabilité sur 20 appariements](fusion_pairings.png)

## 6. Robustesse (pli de test, seuils de production, gabarits intacts)

| Dégradation appliquée aux sondes | Visage seul (FRR) | Empreinte seule (FRR) | Fusion + plancher (FRR) |
|---|---|---|---|
| aucune | 0,48 % | 43,33 % | 0,48 % |
| visage : occultation du bas (masque) | 1,90 % | 43,33 % | 1,90 % |
| visage : flou gaussien σ = 2,5 | 2,38 % | 43,33 % | **0,48 %** |
| empreinte partielle (55 % supérieurs seulement) | 0,48 % | 64,76 % | 3,81 % |

La fusion compense un visage flou grâce à l'empreinte. Elle ne compense pas l'occultation : le plancher visage rejette alors les visages trop dégradés, ce qui est voulu. Une empreinte partielle dégrade la fusion (3,8 %), mais bien moins que l'empreinte seule (64,8 %).

![Robustesse](fusion_robustness.png)

## 7. Limites de cette évaluation
- **Sujets chimériques.** L'indépendance des deux modalités est supposée ; chez de vraies personnes, une corrélation (âge, qualité de peau, conditions d'acquisition) est possible.
- **Résolution statistique.** Avec 6 090 imposteurs par pli, un FAR mesuré de 0 signifie seulement FAR < 0,049 % (borne supérieure à 95 %). Avec 210 authentiques, chaque faux rejet vaut 0,48 %.
- **Visage.** Les sondes sont des photos LFW indépendantes, pas la rafale webcam avec vivacité et règle top-3 de la production. Le score visage réel serait plutôt plus stable (voir [RESULTATS.md](RESULTATS.md) §3).
- **Usurpation.** Les fausses empreintes sont simulées par un score authentique, sans vrai matériau (gélatine, silicone). L'empreinte n'a pas de détection de vivacité dans ce prototype.
- **Capteur.** Six capteurs FVC différents ; en production, un seul capteur serait utilisé, et les seuils devraient être recalibrés sur ses images.
- **Biais démographique** non mesuré.
