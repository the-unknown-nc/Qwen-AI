# Qwen-AI 🤖

Interface web locale pour ton modèle Ollama `huihui_ai/qwen2.5-vl-abliterated:3b` — un vrai mode agent avec exécution de commandes en chaîne, auto-vérification des réponses, et une UI complète.

## Lancement

```bash
./start.sh
```

Puis ouvre **http://localhost:8765**.

Prérequis : Ollama doit tourner (`ollama serve`) et le modèle doit être présent (`ollama run huihui_ai/qwen2.5-vl-abliterated:3b`).

## Fonctionnalités

### Mode agent (commandes en chaîne)
- L'IA envoie une commande → voit le résultat → détecte les problèmes → enchaîne les commandes suivantes jusqu'à ce que la consigne soit **entièrement respectée** (jusqu'à `max_steps` étapes, réglable).
- Elle peut : exécuter des commandes bash, lire/écrire des fichiers, chercher sur le web, chercher des images.
- Chaque action et sa sortie apparaissent dans le panneau **📋 Logs** en bas.

### Auto-vérification avant affichage
- Avant d'afficher sa réponse, l'IA fait une **passe de vérification** : la réponse correspond-elle à la demande ? Les commandes étaient-elles correctes et réussies ?
- Si non → elle corrige et recommence (nombre de tentatives réglable dans les paramètres, défaut 1).
- La réponse ne s'affiche qu'une fois terminée et vérifiée.

### Sudo sécurisé
- Commande normale → exécutée directement.
- Commande avec `sudo` → **popup mot de passe** dans l'interface, le mot de passe reste uniquement en mémoire (jamais écrit sur disque). Mauvais mot de passe → nouvelle demande automatique.

### Autorisations (Paramètres ⚙️)
- ☑ Autoriser l'exécution de commandes
- ☑ Autoriser l'écriture de fichiers
- ☑ Autoriser internet (**SafeSearch désactivé** sur DuckDuckGo : paramètre `kp=-2`)
- Mode réflexion (think) visible dans les logs
- Vitesse : température, max tokens, contexte, timeout, max d'étapes

### Affichage
- 🌙 Mode sombre / ☀️ clair, choix de police et taille de texte
- Images : affichées en **une seule ligne scrollable**
- YouTube : carte avec **miniature + titre** (bon font "topic"), scrollable aussi
- Chats sauvegardés dans `Desktop/Qwen/Chats` (dossier modifiable)

### Chats
- Bouton **⏹ Stop** pendant la génération
- **Clic droit** sur un chat → modifier son **prompt système** (comportement dédié), renommer, supprimer
- Sidebar à gauche : nouvelles sessions + historique

## Structure

```
Qwen-AI/
├── server.py        # Backend : boucle agent, outils, sudo, recherche DDG
├── static/          # Interface (HTML/CSS/JS, zéro dépendance front)
├── start.sh         # Lancement
└── Desktop/Qwen/Chats/   # Chats sauvegardés (JSON)
```
