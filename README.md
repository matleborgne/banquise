# Banquise

Application GNOME (GTK4, libadwaita) pour traiter de très grosses tables CSV, Excel ou Parquet comme dans un tableur, sans écrire de code. Tout ce qui est fait à la souris s'écrit en Python Polars dans un script visible, modifiable et rejouable sans l'application.

## Essayer

```
nix run .            # dans le dossier décompressé
nix flake check      # construit le paquet et lance les tests
nix develop          # environnement de développement ; puis : python -m banquise
```

## Installer dans un flake NixOS

```nix
inputs.banquise.url = "path:/chemin/vers/banquise";   # ou github:… plus tard

# dans la liste des modules
inputs.banquise.nixosModules.default

# dans la machine voulue
programs.banquise.enable = true;
```

Évite `inputs.nixpkgs.follows` au premier essai : le `flake.lock` fourni contient les versions testées.

## Utiliser

- **Ouvrir** un fichier : l'encodage, le séparateur et les types sont proposés, puis modifiables.
- **+** ajoute une colonne typée avec une formule. La barre sous les onglets fait la même chose : `ttc = [montant] * 1,2`.
- **Double clic** sur une cellule : ne garde que les lignes qui ont cette valeur.
- **Clic sur un titre de colonne** : trier, filtrer, renommer, changer le type, statistiques.
- **Étapes**, à droite : désactiver, modifier, supprimer, ou cliquer pour revoir la table à ce moment-là.
- **Script**, en bas : tout code Python Polars est accepté. Toute table créée y obtient un onglet.
- Ctrl+Z annule n'importe quelle action, car tout est dans le script.

## Formules

Style Excel français : `;` entre les arguments, virgule décimale, colonnes entre crochets.

| Besoin | Formule |
| --- | --- |
| Condition | `SI([montant] > 100; "grand"; "petit")` |
| Plusieurs conditions | `ET([a] > 1; [b] = "x")`, `OU(…)`, `NON(…)` |
| Total de la ligne | `SOMME([a]; [b])` |
| Total de la colonne | `SOMME([a])` |
| Total par groupe | `SOMME([a]) PAR [region]` |
| Cumul | `CUMUL([a]) PAR [region] TRI [date]` |
| Valeur précédente | `PRECEDENT([a]) PAR [client] TRI [date]` |
| Texte vers nombre ou date | `CNUM([a])`, `DATEVAL([a]; "jj/mm/aaaa")` |

`PAR` et `TRI` viennent de SQL, pour ce qu'Excel n'a pas. La liste complète est dans le bouton « Fonctions ». Contrairement à Excel, `=` distingue les majuscules.

## Très gros fichiers

Chaque CSV ou Excel est copié une fois en Parquet dans `~/.cache/banquise` (dossier et taille maximale réglables dans les préférences). Prévois environ la moitié de la taille du CSV, et 1,6 fois sa taille s'il n'est pas en UTF-8, car il faut alors une copie intermédiaire. Les tris trop gros pour la mémoire utilisent aussi ce dossier.

`PAR` sur une très grosse table peut manquer de mémoire. `Regrouper` puis `Joindre` donne le même résultat pour beaucoup moins de mémoire.

## Organisation du code

| Fichier | Rôle |
| --- | --- |
| `formule.py` | formule Excel vers expression Polars |
| `operations.py` | catalogue des opérations : écrire et relire leur ligne de Python |
| `script.py` | découpage du script en étapes, modifications |
| `importer.py` | analyse des CSV par extraits |
| `moteur.py` | processus de calcul : exécution, cache Parquet, export |
| `client.py` | lien entre la fenêtre et ce processus |
| `fenetre.py`, `formulaires.py`, `dialogue_import.py`, `tableau.py` | interface |
| `nix/` | paquet, module NixOS, Polars 2 depuis les fichiers officiels de PyPI |

Pour ajouter une opération : une classe dans `operations.py`, une entrée dans `BARRE` de `fenetre.py`, un cas dans `tests/test_script.py`.
