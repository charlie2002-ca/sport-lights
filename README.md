# Sport Lights

Intégration Home Assistant : tes lumières suivent le match que tu écoutes, au bon moment pour ta télé. Les 64 équipes de la LNH et de la NFL sont là.

- **But ou touché :** flash aux couleurs de l'équipe.
- **Punition ou flag :** tout devient jaune-orange (15 secondes au hockey, 8 au football).
- **Ambiance :** les couleurs de ton équipe, ou des deux, du choix du match jusqu'à la fin.

## Installer

1. Paramètres > Marketplace > icône d'ajout par lien : `https://github.com/charlie2002-ca/sport-lights`, type **Intégration**.
2. Redémarre Home Assistant.
3. Paramètres > Appareils et services > Ajouter une intégration > **Sport Lights**. Choisis tes lumières et ton téléphone.

Il faut Home Assistant 2026.11 ou plus récent.

## À chaque match

1. Choisis le match dans **Match**. La liste montre ceux en cours et ceux des 24 prochaines heures.
2. Choisis une équipe dans **Je prends pour**. Les Canadiens et les Bengals se choisissent tout seuls. « Neutre » suit les deux équipes.

Tout revient comme avant après la fin du match.

| Réglage | À quoi ça sert |
| --- | --- |
| **Ambiance** | Aucune, Mon équipe ou Les deux équipes. S'allume dès que le match est choisi. |
| **Effet** | Au but : Équipe (ses couleurs), Lumière de but (rouge), Party ou Tranquille (sans flash). |
| **Effets pour l'adversaire** | Flashe aussi quand l'autre équipe marque. |
| **Jaune aux punitions** | Lumière jaune-orange aux punitions et aux flags des deux équipes. |
| **État du match** | Jamais le pointage, pour ne rien dévoiler. |

Au football, le flash part aux touchés. Une option du formulaire ajoute les placements.

## Rester synchro avec la télé

ESPN donne l'heure réelle de chaque jeu. La lumière part à cette heure-là, plus ton **Délai télé**.

1. Pendant le match, pèse sur **Calibrer**.
2. Ton téléphone te dit quoi surveiller à la télé, par exemple « quand ta télé affiche 13:30 ». Pèse encore à ce moment-là.
3. Si ça décale en cours de match, corrige avec **Délai −5 s** et **Délai +5 s**, ou recommence la calibration.

**Retard d'ESPN** montre combien de secondes ESPN prend pour inscrire un jeu. S'il dépasse ton délai télé, les lumières arrivent en retard.

## Bon à savoir

- **Test but**, **Test punition** et **Test ambiance** marchent sans match.
- Pour changer tes lumières ou placer celles de l'adversaire : Appareils et services > Sport Lights > **Configurer**.
- Les ampoules Tuya (Globe) ajoutées avec Tuya Local jouent les effets elles-mêmes : le flash est fluide et l'ambiance fait un fondu lent. L'intégration active toute seule leur entité « Scene ». Les autres ampoules (NOMA) changent de couleur par commandes, et chacune garde une couleur dominante pendant l'ambiance.
- Les données viennent des pages publiques d'ESPN, qui ne sont pas documentées et peuvent changer.
- **Les flashs peuvent déclencher une crise chez une personne photosensible.** Choisis Tranquille au besoin.
