# 06 — Limites et perspectives

## 1. Limites

### Techniques
- **Une seule modalité biométrique** : la voix a été retirée (clonage vocal). Le système dépend donc entièrement du visage pour l'imputabilité. Le TOTP en CRITICAL compense la sécurité, mais pas la disponibilité : en CRITICAL, un opérateur dont le visage est inutilisable ne peut pas agir.
- **Vivacité** : le défi actif (rotation de la tête) arrête la photo, l'écran fixe et la vidéo rejouée dans la mauvaise direction. Il ne garantit pas la résistance au masque 3D, ni au deepfake vidéo injecté par caméra virtuelle sur un poste compromis.
- **Estimation du lacet** à partir de 5 points : robuste pour ±30°, elle reste sensible à un mauvais cadrage. Le sens dépend d'une capture non mise en miroir (paramètre `LIVENESS_INVERT_YAW` en cas de pilote atypique).
- **Évaluation sur données publiques** : LFW (photos de presse, sans masque réel). Les dégradations (masque, flou, sous-exposition) sont **simulées**. Les sondes LFW sont indépendantes, contrairement aux images d'une rafale : le gain de la fusion multi-instance est surestimé.
- **Petite population** d'évaluation (150 identités, dont 59 avec 6 sondes ou plus pour la règle top-3) : la résolution des FAR mesurés est limitée, environ 10⁻⁴ à 10⁻⁵. Un FAR de 0 % observé ne signifie pas un FAR nul.
- **Biais démographique non mesuré** : LFW ne fournit pas d'attributs fiables et sa population est déséquilibrée.
- Gabarits **non annulables** : en cas de compromission de la clé maître, le gabarit est exposé (contrairement aux *cancelable biometrics*).

### Fonctionnelles
- Le SCADA est **simulé**. L'intégration réelle passerait par un proxy entre la HMI et les automates (OPC UA / Modbus), avec un contrôle au niveau du protocole.
- Pas de co-validation à deux personnes (*four-eyes*) pour les commandes les plus critiques.
- Pas de gestion des sessions multiples par poste, ni de changement de quart automatisé.

### Juridiques
- Analyse de conformité **pédagogique** : la validation effective relève de la CNDP. Les auteurs ne sont pas juristes.
- Le moratoire de la CNDP sur la reconnaissance faciale (D-97-2020) est **le principal risque juridique**, puisque le système repose sur le visage seul. Il faut vérifier son statut et obtenir une position de la CNDP avant tout déploiement.
- La note d'information devra porter le numéro d'autorisation CNDP réel.

### Organisationnelles
- Les cérémonies d'enrôlement et d'enregistrement des postes reposent sur la confiance dans l'administrateur sécurité. Il faudrait un double contrôle et une vérification d'identité documentaire.
- Les procédures de secours (perte de la clé maître, indisponibilité du serveur) ne sont pas formalisées.

## 2. Améliorations nécessaires avant un déploiement réel

| Priorité | Amélioration |
|---|---|
| 1 | **Autorisation préalable CNDP** (descriptif, engagement de conformité, note d'information) |
| 1 | Clé maître dans un **HSM / KMS**, rotation des clés, sauvegarde chiffrée hors site |
| 1 | **PAD passif** (texture, profondeur, caméra IR) et évaluation **ISO/IEC 30107-3** (APCER/BPCER) |
| 1 | Campagne d'évaluation interne sur le matériel réel du site, puis recalibrage des seuils, avec mesure des biais par groupe (et sur un jeu équilibré de type RFW/BFW) |
| 1 | Position de la CNDP sur le moratoire de la reconnaissance faciale ; si nécessaire, **seconde modalité de repli** : empreinte en *match-on-card* (lecteur sur le poste, gabarit sur la carte de l'opérateur) |
| 2 | ***Match-on-card*** : gabarit sur une carte à puce personnelle (recommandation CNDP), suppression de la base centrale |
| 2 | Authentificateur de poste **attesté** (TPM / WebAuthn avec attestation) ou mTLS par certificat de poste issu de la PKI interne |
| 2 | **Co-validation à deux personnes** pour CRITICAL (*four-eyes*), notification en temps réel au chef de quart |
| 2 | Proxy de commande entre la HMI et les automates : le jeton de renforcement contrôle les écritures OPC UA |
| 3 | Ancrage du journal (WORM, horodatage RFC 3161), export SIEM (syslog / CEF) |
| 3 | Détection de deepfake / caméra virtuelle, PostgreSQL avec chiffrement transparent, haute disponibilité |
| 3 | Gabarits révocables (*cancelable biometrics*, ISO/IEC 24745) |
