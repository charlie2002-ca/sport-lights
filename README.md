# Sport Lights

Intégration Home Assistant : tes lumières flashent aux couleurs de ton équipe quand elle marque, au bon moment pour ta télé. LNH et NFL.

## Installer

1. Paramètres > Marketplace > icône d'ajout par lien : `https://github.com/charlie2002-ca/sport-lights`, type **Intégration**.
2. Redémarre Home Assistant.
3. Paramètres > Appareils et services > Ajouter une intégration > **Sport Lights**. Choisis tes lumières, ton téléphone et tes équipes. « Lampes de l'adversaire » sert à placer les deux équipes où tu veux dans la pièce.

Il faut Home Assistant 2026.11 ou plus récent.

## Utiliser

| Réglage | À quoi ça sert |
| --- | --- |
| **J'écoute** | L'équipe que tu regardes. `Aucun` arrête tout. |
| **Effet** | Équipe (ses couleurs), Lumière de but (rouge), Party ou Tranquille (sans flash). |
| **Ambiance** | Garde les lumières aux couleurs de ton équipe, ou des deux équipes, pendant le match. Les ampoules Tuya Local (Globe) font un fondu lent entre les couleurs; les autres (NOMA) prennent chacune une couleur dominante. Tout revient comme avant à la fin. |
| **Vitesse du dégradé** | Vitesse du fondu, de 1 (très lent) à 100. |
| **Effets pour l'adversaire** | Flashe aussi quand l'autre équipe marque, à ses couleurs. |
| **Délai télé** | Le retard de ta télé sur le pointage en direct. |
| **Calibrer** | Mesure ce délai pendant un match. Pèse une fois, attends l'avis sur ton téléphone, puis pèse encore quand ta télé affiche la même heure de jeu. |
| **Test but** | Fait l'effet d'un but tout de suite, par-dessus l'ambiance si elle est allumée. |
| **Test ambiance** | Montre l'ambiance 30 secondes. Pèse encore pour arrêter. |
| **Match** | Match en cours ou prochain match, contre qui, jamais le pointage. |

Au football, l'effet part aux touchés. Une option ajoute les placements.

## Bon à savoir

- Les ampoules Tuya (Globe) ajoutées avec Tuya Local jouent l'effet elles-mêmes, donc il est fluide. L'intégration active toute seule leur entité « Scene ». Les autres ampoules changent de couleur par commandes.
- Les lumières reviennent comme avant après l'effet.
- Le pointage vient de l'adresse publique d'ESPN, qui n'est pas documentée et peut changer.
- **Les flashs peuvent déclencher une crise chez une personne photosensible.** Choisis Tranquille au besoin.
