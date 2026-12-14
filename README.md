<p align="center">
  <img src="images/logo.png" alt="Pool Pilot" width="260">
</p>

# Pool Pilot

**Pool Pilot** est une intégration Home Assistant pensée pour piloter, suivre et documenter l’entretien d’une piscine au quotidien.

Elle centralise les mesures de l’eau, calcule la filtration recommandée, suit les alertes, mémorise les tests bandelette, gère les produits du Pool House et expose des entités prêtes à être utilisées dans Lovelace.

<p align="center">
  <img src="docs/screenshots/integration-device-page.jpg" alt="Pool Pilot dans Home Assistant" width="420">
</p>

## Points forts

- Filtration intelligente avec durée recommandée quotidienne.
- Mode auto intelligent avec suivi du cycle, heures réalisées et prochaine programmation.
- Analyse des paramètres d’eau : température, pH, chlore, ORP, TAC, TH, stabilisant, sel.
- Estimation du chlore libre à partir de l’ORP, du pH et de la température si aucun capteur chlore n’est disponible.
- Balance de Taylor, LSI, pHs, minF et interprétation de l’équilibre de l’eau.
- Carnet d’entretien et historique des mesures.
- Test bandelette avec sauvegarde persistante.
- Pool House : stock produits, seuils, recommandations et suivi des corrections.
- Notifications Pool Pilot : alertes, stock faible, batterie faible, rappel bandelette, résumé quotidien.
- Démarrage sécurisé : l’intégration ne bloque pas Home Assistant si la météo ou une entité externe est indisponible.

## Captures

| Suivi piscine | Balance de Taylor | Pool House |
|---|---|---|
| <img src="docs/screenshots/dashboard-home-overview.jpg" width="260"> | <img src="docs/screenshots/dashboard-taylor-balance.jpg" width="260"> | <img src="docs/screenshots/dashboard-pool-house.jpg" width="260"> |

| Test bandelette | Notifications | Entités exposées |
|---|---|---|
| <img src="docs/screenshots/dashboard-strip-test-form.jpg" width="260"> | <img src="docs/screenshots/dashboard-notifications.jpg" width="260"> | <img src="docs/screenshots/integration-sensors-overview.jpg" width="260"> |

## Installation via HACS

1. Ouvrir **HACS**.
2. Rechercher **Pool Pilot** dans le catalogue.
3. Ouvrir **Pool Pilot** puis choisir **Télécharger** / **Installer**.
4. Redémarrer Home Assistant.
5. Aller dans **Paramètres → Appareils et services → Ajouter une intégration**.
6. Rechercher **Pool Pilot**.

### Installation via dépôt personnalisé

Si Pool Pilot n'est pas encore visible dans votre catalogue HACS, ou pour tester une version avant son référencement :

1. Ouvrir **HACS → Dépôts personnalisés**.
2. Ajouter :

```text
https://github.com/amery74/ha-poolpilot
```

3. Choisir le type **Intégration**.
4. Installer **Pool Pilot** puis redémarrer Home Assistant.

## Configuration

Lors de l’ajout de l’intégration, Pool Pilot demande les principales informations de la piscine :

- nom de la piscine ;
- type de traitement ;
- volume en m³ ;
- type de revêtement ;
- capteur température ;
- pH, ORP, chlore libre ou chlore estimé ;
- pompe de filtration ;
- météo ou capteur de température prévue ;
- pompe à chaleur ou couverture si disponible.

Les options avancées permettent d’ajuster :

- pH cible ;
- chlore libre cible ;
- durée minimale et maximale de filtration ;
- coefficient de filtration ;
- mode de placement de la filtration automatique ;
- heure centrale de filtration ;
- heure de début minimale et heure de fin maximale ;
- seuils de température ;
- sensibilité au risque d’algues ;
- notifications.

## Entités principales

Pool Pilot expose notamment : état de santé de l’eau, alertes, balance de Taylor, carnet d’entretien, chlore actif / HOCl, chlore libre estimé, durée de filtration recommandée, état de baignade, état filtration intelligente, facteur météo, filtration effectuée aujourd’hui, Pool House et test bandelette.

## Filtration intelligente

Le mode auto intelligent calcule chaque jour une durée de filtration à partir de la température de l’eau, de la météo prévue et des limites minimum/maximum.

La période peut être centrée autour d’une heure choisie, ou contrainte entre une heure de début minimale et une heure de fin maximale. Ces trois réglages sont exposés sous forme d’entités `select`, `number` et `time`, afin d’être pilotables depuis le Dashboard ou une automatisation Home Assistant.

Le cycle expose dans ses attributs : état, durée cible, durée déjà effectuée, limite de fin, prochaine programmation, fenêtres prévues et détail du calcul.

## Tests bandelette

Les tests bandelette sont mémorisés dans l’intégration et restaurés après redémarrage.

<p align="center">
  <img src="docs/screenshots/dashboard-strip-test-result.jpg" alt="Résultat test bandelette" width="420">
</p>

Les valeurs peuvent alimenter les calculs d’équilibre de l’eau et compléter les capteurs physiques.

## Notifications

Pool Pilot peut envoyer des alertes eau, recommandations produits, suivis de filtration automatique, alertes stock faible, alertes batterie faible, rappels test bandelette et résumés quotidiens.

Les préférences sont sauvegardées côté intégration et restent conservées après redémarrage.

## Dashboard Pool Pilot intégré

À partir de **v1.5.4**, la carte **Pool Pilot Dashboard** est directement incluse dans l'intégration. Il n'y a plus de second dépôt HACS à installer.

Après l'installation ou la mise à jour de Pool Pilot et le redémarrage de Home Assistant, la ressource Lovelace est enregistrée automatiquement en mode de ressources **storage**.

Ajoutez ensuite une carte à votre tableau de bord avec :

```yaml
type: custom:pool-pilot-dashboard-card
pool_name: Piscine
```

La carte conserve l'auto-détection des entités Pool Pilot via les attributs `pool_pilot_key` et `pool_pilot_instance`. Les associations manuelles restent prioritaires.

### Utilisateurs de l'ancien dépôt Dashboard

Si `pool-pilot-dashboard` était déjà installé séparément dans HACS, vous pouvez le désinstaller après être passé à Pool Pilot **v1.5.4**. La carte intégrée utilise le même type `custom:pool-pilot-dashboard-card`, vos tableaux de bord existants restent donc compatibles.

### Mode Lovelace YAML

Si les ressources Lovelace sont gérées en YAML, ajoutez manuellement la ressource suivante :

```yaml
resources:
  - url: /pool_pilot/frontend/pool-pilot-dashboard-card.js?v=1.5.4
    type: module
```

## Dépannage

Après une mise à jour : redémarrer Home Assistant, vider le cache de l’application si l’ancienne carte reste affichée, puis vérifier les logs avec :

```bash
ha core logs -n 100
```

Les warnings Home Assistant indiquant qu’une intégration personnalisée n’est pas testée sont normaux pour une intégration installée via HACS.

## Versions recommandées

- Pool Pilot : **v1.5.4** ou plus récent pour le Dashboard intégré.
- Pool Pilot Dashboard : inclus dans Pool Pilot à partir de v1.5.4.
- Home Assistant : **2026.3.0** ou plus récent.

## Licence

Projet personnel Home Assistant pour le suivi et l’automatisation d’une piscine résidentielle.


## Mesures et système de désinfection

Dans les options de l’intégration, choisissez le système correspondant à votre installation :

- **Chlore libre** : un capteur de chlore libre est disponible.
- **ORP / RedOx** : l’installation expose l’ORP mais pas de chlore libre.
- **ORP + chlore libre** : les deux mesures sont disponibles.

Le bouton **Lancer une mesure** est facultatif : sélectionnez-le uniquement si votre appareil expose une entité permettant de déclencher une analyse.  
Le champ **Dernière mesure** est également facultatif : il affiche la date et l’heure fournies par le capteur de l’utilisateur.



## Configuration de la pompe

La pompe n’est plus obligatoire pour utiliser Pool Pilot.

- **Commande pompe (optionnelle)** : sélectionnez un `switch` ou un `input_boolean` uniquement si Pool Pilot doit pouvoir démarrer et arrêter la pompe.
- **État de la pompe (optionnel)** : sélectionnez un `binary_sensor`, un `switch` ou un `input_boolean` si vous souhaitez seulement afficher et suivre son état.
- Si aucun de ces champs n’est renseigné, Pool Pilot continue de calculer les recommandations de filtration, mais ne pilote pas la pompe.

Ne créez pas de faux interrupteur uniquement pour terminer l’installation.

