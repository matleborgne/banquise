# Banquise

Application GNOME (GTK4, libadwaita) pour traiter de très grosses tables (CSV, Excel, largeur fixe, JSON, XML, Parquet…) comme dans un tableur, sans écrire de code. Tout ce qui est fait à la souris s'écrit en Python Polars dans une trace visible, modifiable et rejouable sans l'application.

![Une table de ventes filtrée, avec un champ calculé](images/apercu.png)

Toutes les images montrent des données inventées.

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

Évitez `inputs.nixpkgs.follows` au premier essai : le `flake.lock` fourni contient les versions testées.

## Faire essayer sous Windows

Deux archives existent pour Windows 10 et 11 (64 bits). Les commandes se lancent sous Linux (x86_64) et le résultat est dans `result/`.

| Archive | Commande | Taille | À installer avant |
| --- | --- | --- | --- |
| portable | `nix build .#windows` | 129 Mo | rien |
| light | `nix build .#windows-light` | 54 Mo | Python 3.12 à 3.15 (64 bits) et Polars |

La personne décompresse l'archive et lance `Banquise.exe`, sans droit d'administrateur. Un fichier `LISEZMOI.txt` et les données fictives du dossier `demo` l'accompagnent. La version light cherche le Python de l'ordinateur et, s'il manque quelque chose, affiche quoi installer.

Ces versions servent à essayer. Les composants viennent de conda-forge et de PyPI et sont vérifiés par leur empreinte. Elles ont été contrôlées avec Wine, pas encore sur un vrai Windows. Les réglages et les copies de travail restent dans le dossier `donnees`, à côté du programme.

## Utiliser

Le premier bouton, **Mode**, change de type de travail : **Traitement de données** (Ctrl+1) ou **Assemblage de fichiers** (Ctrl+2). Rien n'est fermé : chaque travail se retrouve comme vous l'avez laissé, et un message prévient quand un assemblage se termine pendant que vous êtes ailleurs.

![Le menu Mode, qui change de type de travail](images/bascule.png)

Dans le traitement de données, trois menus rangent les actions selon ce sur quoi elles agissent. Chaque action n'est que dans un seul d'entre eux.

![Le menu Table : une couleur et un intitulé par type d'action](images/menu_table.png)

- **Fichiers** : ouvrir, assembler de nombreux fichiers en une table, enregistrer la trace.
- **Table** : ce qui agit sur les lignes ou sur toute la table. Filtrer, trier, supprimer les doublons, regrouper, tableau croisé, joindre, empiler, choisir les champs…
- **Champ** : ce qui agit sur un ou plusieurs champs. Cliquez d'abord sur leur titre, et le menu rappelle sur lesquels il agit. Ajouter un champ, ramener une valeur, chercher une liste dans un texte, changer le type, remplir les vides, renommer, supprimer, statistiques, format, figer, masquer.

La couleur d'un groupe indique le type d'action : bleu pour trier et filtrer, orange pour nettoyer, vert pour calculer et résumer, violet pour combiner des tables, rose pour organiser les champs, gris pour ce qui ne change pas les données. Chaque étape, à droite, porte la couleur de son action. La fenêtre qui s'ouvre aussi, et le clic droit range ses actions de la même façon. Le bas du menu explique l'action survolée.

Dans ces fenêtres, « Choisir » ouvre une liste à cocher, avec une recherche. Les champs choisis s'affichent en étiquettes, que l'on glisse pour changer leur ordre. Chaque étape est essayée avant d'être ajoutée : si l'opération est impossible, un décimal multiplié par un texte par exemple, le message dit pourquoi et la table ne change pas.

![La fenêtre Regrouper](images/regrouper.png)

### En détail

- **Zoom** : Ctrl+molette, Ctrl++ et Ctrl+-, ou le menu principal en haut à droite, de 70 à 200 %. Il agrandit les menus, les fenêtres et les données ensemble. Ctrl+0 revient à 100 %. Le réglage est gardé d'une fois à l'autre.
- **Ouvrir** un fichier (Ctrl+O) : le format, l'encodage, les lignes et colonnes à sauter et les types sont proposés, puis modifiables.
- **+**, dans la rangée d'onglets, ouvre une autre table. À l'import, « Tout en texte » laisse choisir les types plus tard.
- **×**, sur un onglet, ferme la table et retire ses étapes de la trace. Si une autre table s'en sert, seul l'onglet se ferme, et le bouton « 1 fermée » permet de le rouvrir. Le fichier n'est jamais touché.
- **Onglets** : glissez un onglet pour le déplacer. Double clic, ou clic droit puis « Renommer », pour changer le nom de la table : la trace suit partout. Un nom n'a que des lettres sans accent, des chiffres et `_`.
- **+**, après le dernier champ, propose un champ calculé, ou une valeur ramenée d'une autre table comme avec RECHERCHEV. Le premier ouvre la barre « nom = formule » (directement : Ctrl+=). Pendant la saisie, **un clic sur un titre de champ l'ajoute à la formule** : cliquez sur `ht`, tapez `+`, cliquez sur `tva`, puis Entrée. Échap abandonne.
- **+ dans une table regroupée** propose en plus « Ajouter depuis la source… » : cochez d'autres champs de la table de départ, le TTC par exemple, et ils sont totalisés avec les autres.
- **Champ calculé** (marqué *ƒx*) : cliquez sur son titre pour revoir son calcul et le modifier.
- **Titres de champs** : un clic choisit le champ. Ctrl+clic, Maj+clic ou glisser en choisissent plusieurs. Un clic droit ouvre les actions : trier, filtrer, nettoyer, regrouper, renommer, masquer, figer, etc. Ils ont les mêmes groupes, les mêmes noms et les mêmes couleurs que les menus du haut. Les flèches du clavier passent d'une action à l'autre.
- **Flèche d'un titre** (ou Alt+↓ dans le champ) : trier, ou filtrer en cochant les valeurs à garder, comme dans Excel. Une recherche suivie de « Appliquer » ne garde que ses résultats. Au-delà de 5 000 valeurs, la liste est partielle, mais la recherche porte sur toute la table.
- **Changer le type** : choisissez seulement le type voulu, « Date » ou « Décimal » par exemple. Pour une date, le format est deviné et reste libre : `JJ/MM/AAAA`, `AAAAMMJJ`, `AAAA-MM-JJ hh:mm`… Une date redevient un texte dans le format de votre choix. Pour un nombre, « 20 % » devient 0,2. Les unités (« 12 kg ») et les points de milliers (« 1.234,56 ») sont repérés, et le remplacement proposé. Vous pouvez en ajouter d'autres, appliqués dans l'ordre avant la lecture.
- **Filtrer par une formule** (Ctrl+Maj+F, le menu Table ou le clic droit sur un titre) ouvre une ligne semblable au-dessus de la table : cliquez sur le titre `MntTTC`, tapez `> 0`, puis Entrée, et seules les valeurs positives restent. Toutes les formules y servent : `ET([MntTTC] > 0; [region] = "Bretagne")`.
- **Filtres actifs** : les champs filtrés sont en jaune avec un entonnoir, et chaque filtre est rappelé au-dessus de la table, à modifier d'un clic dans cette même ligne ou à retirer.

![La ligne de filtre, au-dessus de la table](images/filtrer-formule.png)

- **Figer** : clic droit sur une cellule, un titre ou un numéro de ligne. Les champs figés passent à gauche.
- **Chercher un champ**, avec la loupe au-dessus des numéros de ligne (Ctrl+K) : tapez « Date » et seuls `DateCompta`, `DatePiece`, etc. restent à l'écran. Les accents et les majuscules ne comptent pas, plusieurs mots doivent tous être présents, et une virgule sépare plusieurs recherches. Ctrl+A dans la table choisit ensuite tous les champs visibles, pour changer leur type d'un coup. La loupe reste colorée tant que des champs sont écartés. La table et ses calculs ne changent pas, mais « Statistiques » et « Exporter en Excel » suivent ce qui est à l'écran.
- **Masquer** ne change que la vue : le champ reste dans la table et dans les calculs. « 2 masqués », sous la table, les fait revenir.
- **Double clic** sur une cellule : ne garde que les lignes qui ont cette valeur. Un second double clic sur cette valeur retire le filtre.
- **Double clic dans un tableau croisé ou une table regroupée** : ouvre l'onglet des données de départ, filtré sur ce que vous avez choisi. Une étiquette ou un titre de champ filtre sur sa valeur ; un résultat montre les lignes qui l'ont produit. Le tableau croisé ne change pas, et le détail suivant remplace le précédent.
- **Clic droit** sur une cellule : garder ou retirer cette valeur, plus grand, plus petit, même mois ou même année, remplacer la valeur, regrouper, et toutes les actions du champ dans le même menu.

![Le clic droit sur une valeur](images/clic-droit.png)

- **Statistiques** et **Exporter en Excel**, sous la table, portent sur toute la vue actuelle, pas seulement sur les lignes affichées, et sans les champs masqués. Les statistiques s'ouvrent dans un onglet.
- **Sous la table** : le nombre total de lignes, ou de lignes filtrées, et de champs. Cliquez sur un titre pour ajouter le nombre de vides du champ, avec la somme et la moyenne d'un nombre, ou la première et la dernière date. « Afficher » règle combien de lignes sont montrées (200 au départ).
- Les fenêtres se déplacent, s'agrandissent et gardent leur taille. Pendant qu'une formule y est écrite, les titres de la table restent cliquables derrière.
- Au clavier dans la table : flèches, Page, Début, Fin (avec Ctrl pour aller au bout), Ctrl+C pour copier la cellule, touche Menu pour les actions.
- **Étapes**, à droite : celles de l'onglet affiché. Une jointure se voit dans les deux onglets : en italique dans celui de la table qui sert de référence. Glisser pour changer l'ordre (ou Alt+↑ et Alt+↓), désactiver, modifier, supprimer, ou cliquer pour revoir la table à ce moment-là.
- **Trace**, en bas : le code Python de l'onglet affiché, où la table s'appelle toujours `lf`. Elle n'occupe que quelques lignes au départ : tirez son bord du haut pour l'agrandir, ou masquez-la avec le bouton de la barre du haut. Tout code Python Polars y est accepté. Toute table créée y obtient un onglet.
- **Refaire le même travail sur une autre table** : copiez la trace d'un onglet (Ctrl+A, Ctrl+C) et collez-la dans un autre. Les étapes, les formats et les champs masqués ou figés sont repris, mais chaque table garde son propre fichier.
- **Refactoriser**, au-dessus de la trace : réunit les étapes répétées (filtres d'un même champ, tris, renommages, changements de type, suppressions) et retire celles qui ne servent plus. Les champs et les premières lignes sont comparés avant et après : si quelque chose diffère, rien ne change. Le code écrit à la main n'est pas touché.
- **Enregistrer la trace** (Ctrl+S) écrit dans un fichier `.py` la trace de toutes les tables, avec leurs vrais noms.
- **Exporter** (Ctrl+E) : la table affichée en Excel, CSV ou Parquet, seulement les lignes affichées, ou plusieurs tables dans un classeur Excel. « Copier » permet de coller dans un tableur (Ctrl+Maj+C).
- Ctrl+Z annule n'importe quelle action, car tout est dans la trace. Si elle concerne une autre table, son onglet s'affiche.

### Chercher une liste dans des libellés

Cette action retrouve, à l'intérieur de libellés quelconques, tous les textes d'une autre table : un RECHERCHEV partiel, qui ne s'arrête pas au premier trouvé. Ouvrez les deux tables, puis le menu Champ, « + » ou le clic droit sur le titre d'un libellé, et « Chercher une liste dans un texte… ».

![Les produits d'une autre table, cherchés dans des libellés](images/liste.png)

- **Où chercher** : un ou plusieurs champs de votre table.
- **La liste** : une autre table, et le champ dont tous les textes sont cherchés. Les majuscules et les accents ne comptent pas, sauf si vous le demandez. « Mots entiers » évite de trouver « vin » dans « vinaigre », ce qui compte surtout si la liste a des textes très courts.
- **Le résultat** : le texte trouvé, ou un autre champ de la liste, un code ou une famille par exemple.
- **S'il y en a plusieurs** : toutes, réunies dans la même case avec ` ; ` et dans l'ordre de la liste ; une ligne par texte, et les lignes sans résultat restent ; ou seulement la première de la liste. Réunir donne toujours un texte, les deux autres choix gardent le type du champ ramené.

Une « ligne par texte » répète les autres champs : faites vos sommes de montants avant, ou gardez les valeurs réunies.

### Ouvrir un fichier

![Choix de l'encodage et des types, avec un aperçu](images/import.png)

| Format | Extensions | Remarque |
| --- | --- | --- |
| Texte délimité | `.csv`, `.tsv`, `.txt` | lu au fil de l'eau, même plus gros que la mémoire |
| Texte à largeur fixe | `.txt`, `.dat`, `.asc`, `.prn` | lu au fil de l'eau ; colonnes tracées à la souris |
| Classeur | `.xlsx`, `.xlsm`, `.xls`, `.xlsb`, `.ods` | une feuille à la fois |
| JSON | `.json`, `.geojson`, `.ndjson`, `.jsonl` | un objet par ligne : au fil de l'eau ; sinon, lu en mémoire |
| XML | `.xml` | une ligne par élément choisi, lu en mémoire |
| Base | `.sqlite`, `.sqlite3`, `.db`, `.dbf` | une table à la fois, en lecture seule ; les champs mémo d'un `.dbf` ne sont pas lus |
| Champs typés | `.parquet`, `.arrow`, `.feather`, `.ipc`, `.avro` | |

- **Lignes et colonnes à sauter** : un titre de rapport, des lignes vides ou des colonnes vides sans titre sont repérés, et leur nombre est proposé. Changez-le si la proposition ne convient pas. « Ne pas importer », dans la liste des types, écarte n'importe quelle colonne.
- **Types proposés** : ils suivent le nom du champ autant que son contenu. Un montant, un taux, un prix ou une quantité devient un nombre. Un numéro, un code ou une référence reste en texte, comme tout champ d'entiers dont le nom ne dit rien.
- **Largeur fixe** : les colonnes proposées sont tracées sur le début du fichier. Cliquez entre deux caractères pour couper, glissez un trait pour le déplacer, cliquez dessus pour le retirer, puis donnez un nom à chaque colonne.

![Colonnes d'un fichier à largeur fixe, tracées à la souris](images/largeur-fixe.png)

### Assembler des fichiers

« Assemblage de fichiers », par le premier bouton en haut à gauche, réunit des milliers de fichiers présentés différemment en une seule table Parquet.

1. **Choisissez un dossier** (ou des fichiers). Les formats peuvent être mélangés. Pour chaque fichier, l'encodage, le séparateur, la ligne de titres, les colonnes décalées et le genre de chaque champ sont devinés.
2. **Confirmez les correspondances.** « Mt HT », « MontantHT » et « Net Amount » sont réunis d'après leur nom et leur contenu. Deux titres présents dans un même fichier ne le sont jamais. Seules les propositions incertaines portent un triangle : confirmez-les ou déplacez-les. L'onglet « Fichiers » regroupe les fichiers qui ont les mêmes titres et permet une correction pour eux seuls.
3. **Assemblez.** Les dates et les nombres sont convertis selon l'écriture de chaque fichier (jour ou mois en premier, mois en lettres, virgule ou point, €, parenthèses). Les titres répétés et les lignes de total sont écartés.

![La revue des champs devinés](images/assemblage.png)

À côté de la table, `…_controle.csv` liste chaque ligne écartée et chaque valeur illisible, avec son fichier et sa ligne. `….modele.json` garde vos choix, à reprendre pour les fichiers suivants. Les fichiers d'origine ne sont jamais modifiés. 8 000 petits fichiers (180 000 lignes) prennent environ 1 min 30.

### Filtrer par valeurs

![Cases à cocher ouvertes par la flèche du titre](images/filtre.png)

### Ramener une valeur, comme RECHERCHEV

Exemple : la table `ventes` n'a que le code TVA, et `codes_tva` donne le taux de chaque code.

1. Ouvrez les deux tables et allez sur `ventes`.
2. « Champ », puis « Ramener une valeur », ou clic droit sur le titre `code_tva`.
3. Choisissez la référence et la valeur dans la table de correspondance, puis la même référence dans votre table.

![Ramener le taux de TVA depuis son code](images/correspondance.png)

Seul le champ choisi est ajouté, et le nombre de lignes ne change pas. La fenêtre signale les lignes sans correspondance et les références qui ont plusieurs valeurs (la première est alors gardée).

### Modules : ajouter ses propres outils

Le menu « Modules » contient ce que vous ajoutez. Il y en a de trois sortes.

| Sorte | Ce que c'est | Se partage en |
| --- | --- | --- |
| Script | Un traitement en une étape, avec ses réglages. Exemple : vérifier les taux de TVA. | un fichier `.py` |
| Modèle | Des étapes prêtes à l'emploi, à poser sur une table. Chacune reste modifiable. | un fichier `.py` |
| Module complet | Une fonction en plus, avec sa propre vue. | un `.zip`, ou son dossier |

Le menu a un groupe par sorte, avec de quoi en faire un autre en dessous. La colonne de droite sert aux trois.

![Le menu Modules](images/modules.png)

- **Ajouter un module reçu** : par le menu, ou en glissant le fichier dans la fenêtre. Un module est un programme, il peut donc agir sur vos fichiers. L'application montre son code et ce qu'elle y repère (accès aux fichiers, à internet, à d'autres programmes) avant de l'ajouter, et ne lance rien sans votre accord. Ce repérage n'est pas une garantie : n'ajoutez que des modules de personnes en qui vous avez confiance. Si le fichier change ensuite, l'accord est redemandé.
- **Transformer un script** (groupe Scripts) : un script qui ouvre un fichier avec Polars, le travaille et enregistre le résultat devient un script du menu. L'ouverture est remplacée par la table affichée, et ses constantes et ses champs deviennent des réglages. Un script écrit avec pandas doit d'abord être réécrit avec Polars.
- **Garder ces étapes** (groupe Modèles) fait un modèle avec les étapes de l'onglet, sans aucune donnée. Sur une table dont les champs portent d'autres noms, l'application propose les correspondances.
- **Retirer** : la poubelle au bout de chaque ligne du menu retire le module de l'application, sans toucher à son fichier. « Gérer et partager » permet de le remettre, ou de supprimer aussi le fichier, qui va alors dans la corbeille de l'ordinateur.
- **Gérer et partager** : créer le fichier à envoyer, modifier, retirer, remettre, supprimer.

Une étape faite avec un script en garde une copie dans le travail : il se rejoue ailleurs, même sans le module, et une nouvelle version ne change pas un ancien travail. Les modules sont dans `~/.local/share/banquise/modules` sous Linux, et à côté des réglages sous Windows.

#### Écrire un module

Un script est une fonction qui reçoit une table Polars et en rend une. Ses autres paramètres sont les réglages. La fiche `BANQUISE` est facultative :

```python
import polars as pl

BANQUISE = {
    "genre": "script",                 # ou "modele", "complet"
    "titre": "Calculer la TVA",
    "aide": "Ajoute le montant de TVA",
    "resultat": "même table",          # ou "nouvelle table"
    "reglages": {
        "ht": {"titre": "Montant hors taxe", "genre": "champ"},
        "taux": {"titre": "Taux, en %", "genre": "nombre"},
    },
}


def calculer(table, ht, taux=20):
    return table.with_columns((pl.col(ht) * taux / 100).round(2).alias("tva"))
```

Genres de réglages : `champ`, `champs`, `nombre`, `nombres`, `texte`, `textes`, `oui_non`, `choix` (avec sa liste `"choix"`) et `table` (un champ de cette table s'indique avec `"dans"`). La table reçue est un `LazyFrame` ; annotez-la `pl.DataFrame` pour la recevoir entière.

Un module complet est un dossier. `module.py` contient la fiche et une fonction `vue(banquise)`, qui rend un widget GTK. `calculs.py` contient des fonctions comme ci-dessus, lancées à part de l'interface. `demo/modules/controle_tva` en est un exemple.

| `banquise.` | Effet |
| --- | --- |
| `tables()`, `table_active()` | les tables ouvertes et leurs champs, et celle qui est affichée |
| `calculer(fonction, table, rappel, **reglages)` | lance une fonction de `calculs.py` ; `rappel` reçoit `colonnes`, `lignes` et `erreur` |
| `ajouter_table(fonction, table, nom, **reglages)` | ouvre son résultat dans un onglet |
| `ouvrir(chemin)`, `dire(texte)`, `suivre(fonction)` | ouvre un fichier, affiche un message, prévient quand les tables changent |
| `tableau()`, `choix_champs(champs, rappel)` | une grille, et de quoi choisir une table et ses champs |

### Tableau croisé

« Tableau croisé », dans le menu « Table », ouvre aussitôt un nouvel onglet vide, séparé des données de départ. Un clic droit sur plusieurs champs choisis fait de même en les plaçant en lignes (les décimaux vont dans les valeurs).

![Un tableau croisé et son menu, sous les étapes](images/croise.png)

Le menu des champs reste à droite, sous les étapes, tant que vous êtes dans l'onglet du tableau croisé. Comme dans Excel, cochez les champs ou faites-les glisser entre les zones Filtres, Colonnes, Lignes et Valeurs : le tableau se met à jour à chaque changement, et Ctrl+Z annule. Chaque zone accepte plusieurs champs. Un clic sur un champ placé permet de choisir ses valeurs, son calcul ou son nom.

- **Actualiser** reprend les données de départ. Les valeurs mises en colonnes sont fixées dans la trace : c'est ce bouton qui ajoute les nouvelles. Il fait aussi suivre les étapes ajoutées depuis à la table de départ, un champ calculé par exemple ; un message le rappelle quand c'est utile.
- **Différer** attend « Actualiser » pour recalculer, ce qui aide sur une très grosse table.
- Un nombre peut aussi aller en colonnes, un taux par exemple, avec 200 valeurs différentes au plus.
- La croix masque le menu, et le bouton en forme de grille, en haut à droite, le fait revenir.

### Agir sur plusieurs champs

![Deux champs choisis et leur menu](images/selection.png)

### Statistiques

![Statistiques de tous les champs dans un onglet](images/statistiques.png)

## Formules

Style Excel français : `;` entre les arguments, virgule décimale, champs entre crochets.

| Besoin | Formule |
| --- | --- |
| Condition | `SI([montant] > 100; "grand"; "petit")` |
| Plusieurs conditions | `ET([a] > 1; [b] = "x")`, `OU(…)`, `NON(…)` |
| Total de la ligne | `SOMME([a]; [b])` |
| Total du champ | `SOMME([a])` |
| Total par groupe | `SOMME([a]) PAR [region]` |
| Cumul | `CUMUL([a]) PAR [region] TRI [date]` |
| Valeur précédente | `PRECEDENT([a]) PAR [client] TRI [date]` |
| Chercher dans un texte | `CONTIENT([a]; "dupont")`, `COMMENCE.PAR(…)`, `FINIT.PAR(…)` |
| Même chose en distinguant les majuscules | `CONTIENT([a]; "Dupont"; VRAI)` |
| Texte vers nombre ou date | `CNUM([a])`, `DATEVAL([a]; "jj/mm/aaaa")` |

`PAR` et `TRI` viennent de SQL, pour ce qu'Excel n'a pas. La liste complète est dans le bouton « Fonctions ». Les recherches de texte, `SUBSTITUE` compris, ne tiennent pas compte des majuscules, sauf avec `VRAI` en dernier argument. Contrairement à Excel, `=` les distingue, comme `REGEX.EXTRAIRE`.

## Formats d'affichage

Un format change l'affichage, jamais la valeur ni les calculs. Les fichiers Excel exportés le gardent. Les codes sont ceux d'Excel en français, avec au plus trois parties : positif ; négatif ; zéro.

| Code | -1234,5 ou 3 février 2026 |
| --- | --- |
| `# ##0,00 €` | -1 234,50 € |
| `# ##0,00 €;- # ##0,00 €` | - 1 234,50 € |
| `# ##0;[Rouge]-# ##0` | -1 235 en rouge |
| `0,0 %` | -123450,0 % |
| `jj/mm/aaaa` | 03/02/2026 |
| `jjjj j mmmm aaaa` | mardi 3 février 2026 |

Ils sont gardés en tête de la trace, dans des commentaires : `#: ventes[montant] = # ##0,00 €` (`#: lf[montant] = …` dans l'onglet). Une table tirée d'une autre reprend le format des champs de même nom. Les champs masqués et figés y sont aussi notés.

## Très gros fichiers

Chaque fichier est copié une fois en Parquet dans `~/.cache/banquise` (dossier et taille maximale réglables dans les préférences). Prévoyez environ la moitié de la taille du CSV, et 1,6 fois sa taille s'il n'est pas en UTF-8, car il faut alors une copie intermédiaire. Les tris trop gros pour la mémoire utilisent aussi ce dossier.

`PAR` sur une très grosse table peut manquer de mémoire. `Regrouper` puis `Joindre` donne le même résultat pour beaucoup moins de mémoire.

## Organisation du code

| Fichier | Rôle |
| --- | --- |
| `formule.py` | formule Excel vers expression Polars |
| `operations.py` | catalogue des opérations : écrire et relire leur ligne de Python |
| `actions.py` | menus du haut : place, type et aide de chaque action |
| `choix.py` | listes déroulantes, à choix simple ou multiple |
| `script.py` | découpage de la trace en étapes, modifications |
| `reperage.py` | recherche d'une liste dans des libellés, fonction écrite dans la trace |
| `extraits.py` | trace vue depuis un onglet, sous le nom `lf`, et retour dans la trace entière |
| `refactoriser.py` | règles qui simplifient les étapes sans changer le résultat |
| `formats.py` | formats d'affichage à la manière d'Excel |
| `importer.py` | analyse des CSV par extraits, types d'après les noms |
| `sources.py` | autres formats : écrire et relire leur lecture, découpe à largeur fixe |
| `assemblage.py` | réunir de nombreux fichiers : lecture, conversion et écriture, dans son propre processus |
| `rapprocher.py` | correspondance des titres entre fichiers, corrections, modèle |
| `moteur.py` | processus de calcul : exécution, cache Parquet, export |
| `remonter.py` | double clic : filtre posé ou retiré, retour d'un total à ses lignes |
| `client.py` | lien entre la fenêtre et ce processus |
| `fenetre.py`, `travaux.py`, `menus.py`, `outils.py`, `formulaires.py`, `dialogue_import.py`, `dialogue_assemblage.py`, `decoupe.py`, `dialogue_format.py`, `barre_formule.py`, `menu_valeur.py`, `filtre_colonne.py`, `croise.py`, `ajout_source.py`, `onglets.py`, `statistiques.py`, `tableau.py` | interface |
| `plateforme.py`, `glisser.py` | ce qui diffère sous Windows |
| `nix/windows/` | archives pour Windows, portable et light |
| `demo/` | données fictives et démonstration en six étapes |
| `nix/` | paquet, module NixOS, Polars 2 depuis les fichiers officiels de PyPI |

Pour ajouter une opération : une classe dans `operations.py`, une entrée dans `TABLE` ou `CHAMP` de `actions.py`, un cas dans `tests/test_script.py`.

## Licence

Banquise est un logiciel libre, distribué sous la licence publique générale GNU, version 3 ou ultérieure (GPL-3.0-or-later). Vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer. Une version modifiée que vous distribuez doit rester sous cette licence, avec son code source. Le logiciel est fourni sans aucune garantie. Le texte complet est dans le fichier [LICENSE](LICENSE).
