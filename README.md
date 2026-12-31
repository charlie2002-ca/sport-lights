# Sport Lights

Intégration Home Assistant : tes lumières flashent aux couleurs de ton équipe quand elle marque, au bon moment pour ta télé. Les 64 équipes de la LNH et de la NFL sont là.

## Installer

1. Paramètres > Marketplace > icône d'ajout par lien : `https://github.com/charlie2002-ca/sport-lights`, type **Intégration**.
2. Redémarre Home Assistant.
3. Paramètres > Appareils et services > Ajouter une intégration > **Sport Lights**. Choisis tes lumières, ton téléphone et tes équipes.

Il faut Home Assistant 2026.11 ou plus récent.

## À chaque match

Choisis ton équipe dans **J'écoute**. C'est tout : ça se remet à `Aucun` tout seul après le match.

| Réglage | À quoi ça sert |
| --- | --- |
| **J'écoute** | L'équipe que tu regardes. `Aucun` arrête tout. |
| **Ambiance** | Garde les lumières aux couleurs de ton équipe, ou des deux équipes, pendant le match. |
| **Effet** | Au but : Équipe (ses couleurs), Lumière de but (rouge), Party ou Tranquille (sans flash). |
| **Effets pour l'adversaire** | Flashe aussi quand l'autre équipe marque, à ses couleurs. |
| **Match** | Match en cours ou prochain match, contre qui, jamais le pointage. |

Au football, l'effet part aux touchés. Une option du formulaire ajoute les placements.

## À régler une fois

| Réglage | À quoi ça sert |
| --- | --- |
| **Test but** | Fait l'effet d'un but tout de suite, par-dessus l'ambiance si elle est allumée. |
| **Test ambiance** | Montre l'ambiance 30 secondes. Pèse encore pour arrêter. |
| **Calibrer** | Mesure le délai pendant un match. Pèse une fois, attends l'avis sur ton téléphone, puis pèse encore quand ta télé affiche la même heure de jeu. |
| **Délai télé** | Le retard de ta télé sur le pointage en direct. |
| **Vitesse du dégradé** | Vitesse du fondu de l'ambiance, de 1 (très lent) à 100. |

Pour changer tes lumières, tes équipes ou les lampes de l'adversaire : Appareils et services > Sport Lights > **Configurer**.

## Bon à savoir

- Les ampoules Tuya (Globe) ajoutées avec Tuya Local jouent les effets elles-mêmes : le flash est fluide et l'ambiance fait un fondu lent. L'intégration active toute seule leur entité « Scene ». Les autres ampoules (NOMA) changent de couleur par commandes, et chacune garde une couleur dominante pendant l'ambiance.
- Les lumières reviennent comme avant après l'effet et après le match.
- Le pointage vient de l'adresse publique d'ESPN, qui n'est pas documentée et peut changer.
- **Les flashs peuvent déclencher une crise chez une personne photosensible.** Choisis Tranquille au besoin.
