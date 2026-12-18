# 03 — Pipeline biométrique

## 1. Modalités retenues : le visage, complété par l'empreinte digitale et leur fusion

### 1.1 Comparaison des modalités envisagées

| | **Visage (modalité principale)** | Voix (retirée) | **Empreinte (complément, fusion)** |
|---|---|---|---|
| Capteur | webcam du poste | micro du poste | lecteur dédié |
| Pertinence | sans contact, rapide, compatible avec le casque et les gants ; matériel déjà présent | compatible avec les gants et le masque | très discriminante |
| Limites | masque, visière, éclairage ; moratoire CNDP sur la reconnaissance faciale (à vérifier) | bruit des machines ; **clonage vocal en temps réel accessible au grand public** | gants obligatoires en zone procédé, hygiène, matériel supplémentaire |
| Attaques | photo, écran, vidéo, masque 3D, deepfake injecté | enregistrement, **synthèse vocale** | moulage |

### 1.2 Pourquoi la voix a été retirée (écart par rapport au sujet, validé avec l'encadrant)

Le sujet demande au moins deux modalités. La première version combinait le visage (SFace) et la voix (WeSpeaker). La voix était protégée contre le rejeu par une phrase de chiffres aléatoire, vérifiée par une reconnaissance vocale hors ligne (Vosk). Elle a été **retirée après échange avec l'encadrant**, pour les raisons suivantes :
- **Obsolescence sécuritaire.** En 2026, quelques secondes d'audio public (réunion, vidéo, message vocal) suffisent à cloner une voix en temps réel avec des outils grand public. La phrase aléatoire ne protège plus : le clone prononce n'importe quelle phrase.
- **Fiabilité dans l'environnement industriel.** Notre propre évaluation de la v1 mesurait un FRR de 38,8 % pour la voix avec un bruit de machine à 5 dB de RSB. La salle de contrôle est contiguë aux pompes.
- **Biais.** La v1 mesurait un FRR de 3,5 % chez les locutrices contre 0 % chez les locuteurs (modèle entraîné sur VoxCeleb).
- **Minimisation (loi 09-08).** Une donnée sensible en moins collectée, chiffrée et conservée.

**Compensation.** Les fonctions de sécurité qu'apportait la voix sont reprises par d'autres mécanismes :

| Ce qu'apportait la voix | Remplacé par |
|---|---|
| Second facteur indépendant pour CRITICAL | **TOTP obligatoire** pour CRITICAL (possession, indépendant du visage) |
| Marge de décision par la fusion de deux scores | **fusion multi-instance** (moyenne des 3 meilleures images) et **seuil renforcé** de 0,45 pour CRITICAL |
| Repli quand le visage est impossible | mode dégradé **TOTP** (LOW et HIGH uniquement, journalisé) |
| Anti-rejeu par phrase aléatoire | défi de rotation aléatoire + nonce + signature du poste sur l'empreinte des images |

La version multimodale reste archivée (`projet_final_GroupeX_v1.0.0-multimodal-backup.zip`) avec son évaluation. Elle peut servir de base de comparaison dans le rapport.

## 2. Chaîne de traitement du visage

| Étape | Implémentation (`app/biometrics/face.py`) |
|---|---|
| Acquisition | JPEG 640×480 capturé depuis `<video>`, non mis en miroir ; **rafale de 10 images** pendant le défi (2 de face, 6 pendant la rotation, 2 au retour de face) |
| Décodage | vérification du format (magic bytes JPEG/PNG), taille ≤ 1,5 Mo, redimensionnement ≤ 1280 px ; en mémoire uniquement (`samples.py`) |
| Détection | **YuNet** (OpenCV Zoo, 2023) : boîte + 5 points (yeux, nez, coins de la bouche), score ≥ 0,8 |
| Contrôle qualité | **exactement un visage** (un tiers ne peut pas présenter son visage) ; **visage entier dans l'image**, contrôlé sur les points caractéristiques (front au-dessus des yeux ≥ 0,7 × distance inter-oculaire, menton sous la bouche, joues), car le détecteur réajuste sa boîte à la partie visible ; taille ≥ 80 px ; netteté (variance du Laplacien ≥ 25) ; luminosité entre 35 et 225. À l'enrôlement, tout défaut est bloquant. En vérification, **seules les images de face sans défaut sont notées (2 au minimum)**. Un échec renvoie un code explicite (`face_cropped`, `face_blurry`, `multiple_faces`…) |
| Prétraitement | alignement affine sur les 5 points (`alignCrop`, 112×112) |
| Extraction | **SFace** (MobileFaceNet, perte de marge angulaire) → vecteur 128-d, normalisé L2 |
| Gabarit | moyenne normalisée de 3 à 5 vues frontales (\|lacet\| ≤ 0,2), après contrôle de cohérence (similarité minimale entre vues ≥ 0,45), puis contrôle anti-doublon 1:N (≥ 0,55 → refus) |
| Comparaison | **similarité cosinus** avec le gabarit de l'utilisateur revendiqué uniquement (1:1) |
| Fusion multi-instance | score = **moyenne des 3 meilleurs scores** parmi les images frontales **de qualité suffisante** de la rafale (\|lacet\| ≤ 0,15) (§4) |
| Vivacité | §3 |

## 3. Vivacité (détection d'attaque par présentation)

**Défi actif aléatoire** (`app/biometrics/liveness.py`). Le serveur tire « tournez la tête à GAUCHE » ou « à DROITE ». Le navigateur capture 10 images : 2 de face, 6 pendant la rotation (environ 2 s, pour absorber le temps de réaction), puis 2 au retour de face. Pour chaque image, le serveur estime un **indicateur de lacet** = (x_nez − x_milieu des yeux) / distance inter-oculaire. La rotation est mesurée **par rapport à la pose de repos de l'utilisateur** (médiane des 2 premières images), car une webcam décentrée donne un décalage constant de 0,05 à 0,1. Les conditions sont les suivantes :
- au moins 4 images exploitables, toutes **distinctes** (un flux statique est rejeté) ;
- au moins une image de face (\|lacet\| ≤ 0,10) ;
- une rotation ≥ 0,17 **dans la direction demandée** (sinon : « mauvaise direction ») ;
- une amplitude totale ≥ 0,17 ;
- une **trajectoire temporelle** conforme, les images étant analysées dans l'ordre de capture :
  - une image de face *avant* le pic de rotation, et un retour vers la face *après* ;
  - **une seule** excursion, maintenue sur au moins 2 images ;
  - aucune rotation franche dans le sens opposé ;
- toutes les images appartiennent à la même personne (similarité au gabarit ≥ 0,20 sur chaque image), ce qui empêche de mélanger une photo de face et un complice qui tourne la tête.

Résistance aux attaques :
- Une photo imprimée ou un écran fixe ne produit pas de trajectoire de lacet.
- Une **série de photos distinctes** de la victime (réseaux sociaux) contient souvent des poses variées. Sans contrôle de la trajectoire, **52 %** de séries de 8 photos LFW prises au hasard passaient le défi. Avec ce contrôle, elles ne sont plus que **0,8 %** ([évaluation §7.2](evaluation/RESULTATS.md)). Une série *choisie et ordonnée* par l'attaquant, puis injectée, reste possible : c'est une limite du PAD géométrique.
- Une vidéo préenregistrée a une chance sur deux d'être dans la mauvaise direction. Elle doit en plus passer par un poste enregistré (signature ECDSA de l'empreinte des images), dans la fenêtre de 120 s du nonce.
- En CRITICAL, l'attaquant doit en plus fournir le **code TOTP** du téléphone de la victime.

**Limites assumées** : masque 3D réaliste, deepfake vidéo injecté par caméra virtuelle sur un poste compromis. Un PAD passif certifié (ISO/IEC 30107-3 : texture, profondeur, infrarouge) serait nécessaire avant un déploiement réel.

## 4. Fusion multi-instance (niveau des scores)

Avec une seule modalité, la fusion se fait **entre plusieurs instances** de cette modalité (ISO/IEC TR 24722). C'est la rafale capturée pendant le défi de vivacité, sans coût supplémentaire pour l'opérateur.

1. Chaque image frontale exploitable de la rafale est comparée au gabarit, ce qui donne les scores s₁ … sₙ.
2. Les scores sont triés, puis on calcule **score = moyenne(s₍₁₎, s₍₂₎, s₍₃₎)**, la moyenne des 3 meilleurs (`MULTI_FRAME_TOP_K = 3`).
3. Le score fusionné est comparé au seuil du niveau : 0,40 (LOW / HIGH) ou 0,45 (CRITICAL).

**Règles évaluées** ([évaluation §3](evaluation/RESULTATS.md)) :

| Règle | EER | FAR à 0,40 | FRR à 0,40 | Commentaire |
|---|---|---|---|---|
| 1 image | 0,33 % | 0,039 % | 0,49 % | référence |
| Moyenne de 3 | 0 % | 0,013 % | 0 % | bonne, mais pénalisée par une image ratée |
| **Top-3 sur 6** | **0 %** | 0,034 % | **0 %** | meilleure séparation (d′ = 9,9) |
| Max sur 6 | 0 % | **0,102 %** | 0 % | FAR multiplié par 3 : une image chanceuse suffit à un imposteur |

La règle top-k est un compromis entre robustesse (écarter les images floues ou tournées) et sécurité (ne pas laisser une seule image décider).

## 4 bis. Fusion multimodale visage + empreinte (niveau des scores)

Quand l'opérateur choisit « Visage + empreinte (fusion des scores) », le poste envoie dans la même requête la rafale du défi de vivacité et un scan d'empreinte. La signature ECDSA du poste couvre les deux : images et empreinte (`digest_samples`).

1. **Scores bruts.**
   - Visage : score top-3 de la rafale (§4), un cosinus.
   - Empreinte : nombre de correspondances RootSIFT validées par RANSAC.

   Les deux échelles n'ont rien en commun.
2. **Normalisation min-max robuste** avec écrêtage dans [0, 1] (`app/biometrics/fusion.py`). La médiane des imposteurs donne 0 et la médiane des authentiques donne 1 :
   - visage : 0,103 → 0,742 ;
   - empreinte : 2 → 28,5 correspondances.
3. **Somme pondérée** : `S = 0,55 · norm(visage) + 0,45 · norm(empreinte)`.
4. **Décision.**
   - LOW / HIGH : `S ≥ 0,273` **et** score visage ≥ 0,31 (plancher). En HIGH, il faut en plus la vivacité.
   - CRITICAL : `S ≥ 0,56` **et** visage ≥ 0,40 **et** vivacité. Le TOTP reste obligatoire. **En CRITICAL, la fusion est obligatoire** (`CRITICAL_REQUIRES_FUSION = True`) : le visage seul est refusé, et un compte sans empreinte enrôlée ne peut pas ouvrir de défi CRITICAL.

Tous ces paramètres sont **calibrés** par `scripts/evaluate_fusion.py`. La calibration se fait sur un pli (doigts 101 à 105 de FVC2002/2004, associés à des identités LFW) et la mesure sur l'autre pli. Les résultats sont détaillés dans [l'évaluation de la fusion](evaluation/FUSION_RESULTATS.md). Résumé sur le pli de test :

| Méthode | FAR (zéro effort) | FRR | Fausse empreinte + visage de l'imposteur |
|---|---|---|---|
| Visage seul (0,40) | 0,066 % | 0,48 % | 0,07 % |
| Empreinte seule (15) | 0 % | 43,3 % | 56,7 % |
| Fusion sans plancher | 0,016 % | 0,48 % | **53,5 %** |
| **Fusion + plancher (LOW / HIGH)** | **0,016 %** | **0,48 %** | **0,44 %** |
| **Fusion CRITICAL** | 0 % | 18,6 % | 0,03 % |

**Pourquoi un plancher visage ?** Avec une somme, une empreinte parfaite vaut à elle seule 0,45 et dépasse le seuil de 0,273. Sans plancher, une fausse empreinte de la victime présentée avec n'importe quel visage serait acceptée. Le visage est la seule modalité protégée par la vivacité : il doit donc au moins faiblement concorder (seuil à FAR ≈ 1 % sur la calibration).

**Pourquoi 0,56 en CRITICAL ?** Ce seuil est supérieur à max(w, 1 − w). Aucune modalité seule, même avec un score parfait, ne peut l'atteindre : les deux doivent contribuer.

Quand la fusion est utilisée, les facteurs individuels `face` et `fingerprint` ne sont **pas** accordés. La fusion **remplace** les décisions unimodales au lieu d'ouvrir une seconde voie d'accès.

## 5. Décision (`app/decision/policy.py`)

Le service de step-up traduit le résultat biométrique en **facteurs** :

| Facteur | Condition |
|---|---|
| `pwd` | session ouverte par mot de passe |
| `device` | signature ECDSA valide d'un poste enregistré, sur le défi et l'empreinte des images |
| `face` | score fusionné ≥ 0,40 |
| `face_live` | `face` + vivacité réussie |
| `face_strict_live` | score fusionné ≥ 0,45 + vivacité réussie |
| `fingerprint` | empreinte seule (sans visage) : correspondances ≥ 15 |
| `multimodal` | fusion : S ≥ 0,273 et visage ≥ 0,31 |
| `multimodal_live` | `multimodal` + vivacité réussie |
| `multimodal_strict_live` | S ≥ 0,56, visage ≥ 0,40 et vivacité réussie |
| `otp` | code TOTP valide et jamais utilisé |

La politique combine ces facteurs selon le niveau de la commande :

| Niveau | Accordé si | Mode dégradé |
|---|---|---|
| LOW | `pwd` + `device` + (`face` **ou** `multimodal` **ou** `fingerprint` **ou** `otp`) | — (le TOTP est une alternative normale) |
| HIGH | `pwd` + `device` + (`face_live` **ou** `multimodal_live`) | `pwd` + `device` + `otp` (avec ou sans empreinte), marqué `degraded` |
| CRITICAL | `pwd` + `device` + `multimodal_strict_live` + `otp` (fusion obligatoire ; `face_strict_live` seul ne suffit plus) | **aucun** : l'imputabilité exige le visage et l'empreinte |

## 6. Seuils de fonctionnement

| Paramètre | Valeur | Justification (données de [l'évaluation](evaluation/RESULTATS.md)) |
|---|---|---|
| `FACE_THRESHOLD` | 0,40 | FAR ≈ 0,04 % et FRR ≈ 0,5 % (1 image) ; FRR 0 % avec la fusion top-3, sur LFW (150 identités) |
| `FACE_THRESHOLD_CRITICAL` | 0,45 | FAR ≈ 0,01 % ; FRR 1,15 % (1 image), 0 % (top-3) ; complété par le TOTP |
| `MULTI_FRAME_TOP_K` | 3 | meilleure séparation mesurée parmi les règles testées |
| `FUSION_W_FACE` | 0,55 | FRR minimal à FAR ≤ 0,1 % sur le pli de calibration ([fusion](evaluation/FUSION_RESULTATS.md)) |
| `FUSION_THRESHOLD` | 0,273 | FAR ≤ 0,1 % sur la calibration ; test : FAR 0,016 %, FRR 0,48 % |
| `FUSION_FACE_FLOOR` | 0,31 | visage à FAR ≈ 1 % ; ramène l'acceptation d'une fausse empreinte de 53,5 % à 0,44 % |
| `FUSION_THRESHOLD_CRITICAL` | 0,56 | > max(w, 1 − w) : les deux modalités doivent contribuer ; test : FAR 0 / 6 090, FRR 18,6 % |
| `MIN_MATCHES` (empreinte) | 15 | aucun imposteur FVC au-delà de 6 correspondances ; FRR 43 % sur FVC, d'où l'usage de l'empreinte surtout en fusion |
| `FACE_DUPLICATE_THRESHOLD` (1:N) | 0,55 | au-dessus du score imposteur maximal observé (0,49), pour éviter les faux doublons sur une population de N personnes |
| `ENROL_CONSISTENCY_FACE` | 0,45 | rejette un enrôlement incohérent (deux personnes, vues ratées) |
| `LIVENESS_YAW_TURN` / `LIVENESS_YAW_FRONTAL` | 0,17 / 0,10 | rotation franche mais confortable (environ 15 à 20°) |

Tous les seuils sont paramétrables dans `.env` (cf. `.env.example`). En pratique, ils sont à **réajuster sur les données réelles du site** : webcam, éclairage, population.
