<div align="center">

<img src="assets/unified-mcp-announcement.svg" width="100%" alt="Unified Agent Env" />

# Unified Agent Env (UAE)

**Un micronoyau MCP local pour agents IA : une passerelle figée de 8 outils et une mémoire partagée.**
Python stdlib seule · CPU uniquement · local-first · `0 $`

[English](README.md) · **Français**

</div>

> **Statut : v0.2.0 — développement précoce, projet solo, 4 commits.**
> Un squelette fonctionnel (noyau, transports STDIO/HTTP, 4 plugins, dashboard, 12 tests qui passent). **Pas encore de benchmark.** Voir [Ce qui est mesuré](#ce-qui-est-mesuré-et-ce-qui-ne-lest-pas).

---

## Ce que c'est

Faire tourner 6 à 8 serveurs MCP séparés (routeur, mémoire, cache, graphe…) = 6 à 8 configs, ports, dashboards et modes de panne. UAE ne consolide que les capacités qui ont prouvé leur utilité dans **un seul processus**, accessible à tout client MCP (Claude, Codex, Hermes, OpenCode, Antigravity…) en STDIO ou Streamable HTTP.

- **Gateway** — un `tools/list` figé ; les serveurs MCP en aval sont découverts et appelés à la demande, pas chargés d'avance.
- **Memory** — base SQLite partagée (WAL + FTS5), handoffs entre agents, baux consultatifs courts. Recherche sémantique optionnelle (Qdrant + ONNX CPU) via plugin.
- **Dashboard** — interface web locale authentifiée, 7 vues.

## Les 8 outils figés

| Moteur | Outils |
|---|---|
| Gateway (4) | `mcp_discover` · `mcp_read` · `mcp_exec` · `mcp_status` |
| Memory (4) | `memory_recall` · `memory_remember` · `memory_handoff` · `memory_lease` |

La liste ne change jamais en cours de session : le cache de prompt du provider n'est donc pas invalidé quand un serveur aval est activé/désactivé. Vérifié en sondant `tools/list` en STDIO : 8 outils, ≈5,5 Ko de JSON.

## Architecture

```
 Clients MCP (Claude · Codex · Hermes · OpenCode · …)
            │  STDIO  ou  Streamable HTTP (/mcp)
 ┌──────────▼───────────────────────────────────────────┐
 │ transport/   protocol · stdio_server · http_server   │
 ├──────────────────────────────────────────────────────┤
 │ kernel/      bus · storage (SQLite WAL + FTS5)       │
 │ gateway/     discovery · bridge · lifecycle (RAM)    │
 │ security/    guard (fail-closed)                     │
 │ plugins/     security_guard · handles_store ·        │
 │              semantic_memory · vector_visualizer     │
 └──────────┬───────────────────────────────────────────┘
            │ à la demande, enfants inactifs tués
      serveurs MCP aval (config.json → "servers")
```

## Modèle de sécurité — et ses limites

| Mécanisme | Effet | Limite (honnête) |
|---|---|---|
| Outils inconnus refusés (fail-closed) | Appel refusé si l'outil n'est pas indexé | — |
| Séparation `read` / `exec` | `mcp_read` n'exécute jamais d'outil mutant | La classification peut se tromper ; surchargeable |
| Épinglage SHA-256 des outils | Met en quarantaine un outil dont le schéma dérive | **Trust-on-first-use** : détecte la dérive *après* la première vue, pas un outil malveillant dès le départ. Pré-remplir `pinned_servers` pour y remédier |
| Provenance (`verified > observed > inferred`) | Indique la fiabilité d'un fait stocké | **Auto-déclarée par l'agent appelant.** Le serveur ne la vérifie pas |
| API locale protégée par jeton | Dashboard/HTTP exigent un jeton | Modèle de confiance local ; non durci pour une exposition réseau |
| Isolation d'env | Les enfants n'héritent pas de l'env par défaut | — |

## Ce qui est mesuré, et ce qui ne l'est pas

| Élément | Valeur | Statut |
|---|---|---|
| Tests automatisés | 12 / 12 OK (2,6 s, Python 3.12.10) | **MESURÉ** 2026-12-17 |
| Outils figés | 8 (4 + 4) | **MESURÉ** |
| Taille de `tools/list` | ≈5,5 Ko (8 outils) | **MESURÉ** 2026-12-17 |
| Dépendances | 0 obligatoire (`mcp`, `fastembed`, `qdrant-client` optionnels) | **VÉRIFIÉ** (`pyproject.toml`) |
| Latence FTS5 (« <5 ms ») | — | NON MESURÉ (objectif) |
| RSS au repos (« ~30 Mo ») | — | NON MESURÉ dans cette version |
| Discovery ≥95 % sur jeu isolé | — | NON MESURÉ (gate Phase 1) |
| « 25k–62k tokens gaspillés avec 50–200 outils » | — | Affirmation de la littérature, non mesurée ici ; sources dans `research/` |
| Surcoût de l'ancien routeur sur petites traces | −28,1 % (pire) | Mesuré dans l'ancien dépôt, **non rejoué ici** |

Les plafonds RAM de `config.example.json` (35 % souple / 45 % hôte, 350 Mo par enfant, arrêt après 180 s d'inactivité) sont des **réglages**, pas des résultats.

## Démarrage rapide

Python ≥ 3.12 requis. Pas d'installation nécessaire pour essayer.

**PowerShell**
```powershell
$env:PYTHONPATH = "$PWD\src"
python -m unified_agent_env.cli doctor            # runtime, FTS5, défauts sécurité, plugins
python -m unified_agent_env.cli serve             # HTTP /mcp + dashboard sur 127.0.0.1:8790
python -m unified_agent_env.cli serve --transport stdio   # pour Claude Desktop / clients CLI
python -m unittest discover -s tests              # 12 tests
```

**bash (Linux / macOS)** — *le code est portable ; seul le chemin Windows a été exécuté jusqu'ici*
```bash
export PYTHONPATH="$PWD/src"
python3 -m unified_agent_env.cli doctor
python3 -m unified_agent_env.cli serve
python3 -m unified_agent_env.cli serve --transport stdio
python3 -m unittest discover -s tests
```

Autres sous-commandes : `status`, `plugins`, `clients` (détecte/installe la config client, `--dry-run` par défaut), `init` (`UAE_HOME` portable, `--dry-run` par défaut). `pip install -e .` expose aussi la commande `uae` (déclarée dans `pyproject.toml`).

Vues du dashboard : overview · servers · tools · memory · handoffs · ecosystem · observatory.

## Feuille de route

| Phase | Objectif | Critère de sortie | État |
|---|---|---|---|
| 1 — Durcir la gateway | Corriger les bugs de l'ancien routeur, fail-closed, API protégées, fast-path épinglé | Discovery ≥95 % sur jeu isolé ; 0 fuite d'API non authentifiée | Squelette présent ; **gate non mesurée** |
| 2 — Mémoire & coordination | Cycle de vie des faits (`supersedes_id`), baux consultatifs, handoffs adressés par contenu | Voir [`docs/THEORY_AND_ROADMAP.md`](docs/THEORY_AND_ROADMAP.md) | Partiellement implémenté ; pas de benchmark |
| 3 — CLI, config, dashboard uniques | `init` / `doctor` / `status`, dashboard 7 vues | Voir docs | CLI + dashboard présents ; aucune gate exécutée |
| 4 — Packaging multi-OS | Windows / Linux / macOS | Voir docs | Non démarré |

**Prochain pas :** un benchmark reproductible pour la Phase 1 (jeu de discovery isolé + taille de tools/list + latence + RSS), puis le portage des capacités restantes du routeur et de la mémoire.

---

## Le parcours — d'où ça vient

UAE est la fin d'une chaîne, pas une première idée. Les dates sont celles des premiers commits dans les historiques git locaux.

| Date | Projet | Ce que ça tentait | Résultat |
|---|---|---|---|
| 2026-08-22 | **Lab-SRV1** | Base de homelab / infra | Fondation ; début de l'habitude de tout documenter |
| 2026-10-21 | **mcp-loom-mcp** (Loom) | Indexer des documents avec des ancres pour réduire les tokens | v0.1.x ; les ancres coûtent *plus* de tokens sur petits documents → retiré, indexation FTS5 conservée |
| 2026-10-22 | **CacheForge → IcyCache** | Passerelle LLM / cache de réponses | Dépassé par le cache de prompt natif des providers → retiré, leçons de compression gardées |
| 2026-10-22 | **Mcp-QadGraph** | Diagnostics de clusters vectoriels sur Qdrant | Plafond O(n²·d) en Python pur, un seul schéma de payload → intégré au dashboard (borné/échantillonné) |
| 2026-10-28 | **Icy-Loom** | Daemon Python avec primitives de sécurité (rôles, bornes de racine, journal de dérive) | Doublonnait la gateway ; 21 outils exposés → primitives fusionnées dans le noyau |
| 2026-10-31 | **Osiris** | Middleware : crédit de boucle, marqueurs `unverified` honnêtes | Chevauchait cache/compaction natifs → on garde crédit de boucle + marqueurs `unverified` |
| 2026-11-22 | **KYRX** | Plan de flotte multi-agents | Trop de friction en solo → une idée gardée : handles adressés par contenu |
| — | **Smart-MCP-Router**, **Unified-Memory-MCP** | Routeur d'outils à la demande ; mémoire partagée d'agents | Vrais bugs trouvés (discovery à 0 résultat, `GET` non authentifiés, pas d'invalidation de faits) → c'est ce que UAE corrige. *(pas d'historique git local ; pas de dates)* |
| 2026-12-17 | **unified-agent-env** | Ne fusionner que ce qui a prouvé son ROI | Ce dépôt |

### Pourquoi je suis rendu là

1. **La fragmentation faisait mal au quotidien.** Chaque outil résolvait un vrai problème, mais ensemble : multiples configs, ports et dashboards sur plusieurs clients IA.
2. **Le surpoids d'outils est un coût structurel.** Charger beaucoup de schémas d'outils d'avance coûte du contexte et casse le cache de prompt à chaque activation/désactivation de serveur.
3. **Certains de mes projets ont perdu face à la plateforme.** Le cache de prompt natif a battu mon proxy de cache ; mon système d'ancres a perdu sur les petits documents ; mon routeur ajoutait du surcoût sur les petites sessions. J'ai documenté ces échecs au lieu de les cacher (voir [`docs/MCP_ISSUES_AND_SOLUTIONS.md`](docs/MCP_ISSUES_AND_SOLUTIONS.md)) et la règle est devenue : *ne garder que ce qui a un ROI prouvé.*

### Le pipeline que je suis

`lire l'état réel actuel → recherche datée → recoupement lu vs trouvé → explication → proposition d'un delta minimal → validation → exécution → vérification par preuve.` Chaque affirmation de ce README est étiquetée MESURÉ / VÉRIFIÉ / NON MESURÉ pour cette raison. Le dossier de recherche (14 sources notées, revue adversariale — **je n'ai pas vérifié chaque référence arXiv une par une**) est dans [`research/unified-agent-env/`](research/unified-agent-env/).

### L'évolution en une ligne

Plusieurs serveurs spécialisés → audit de ce qui a vraiment marché → retirer les perdants, absorber les gagnants → un noyau à interface figée → *(prochain)* le prouver par un benchmark.

## Projets historiques

| Historique | Sort |
|---|---|
| Smart-MCP-Router, Unified-Memory-MCP | Portés vers Engine 1 / Engine 2 (portage en cours) |
| IcyLoom, KYRX, QadGraph | Meilleures parties absorbées |
| Osiris, mcp-loom-mcp, IcyCache | Retirés ; une petite idée gardée de chacun |

**Checklist de dépréciation (pas encore faite) :** note de dépréciation dans chaque README historique ; `npm deprecate` / avis PyPI pour tout paquet publié ; puis archivage GitHub.

## Principes de conception

1. **Figer l'interface.** Ne jamais modifier `tools/list` en cours de session.
2. **SQLite d'abord, vecteurs ensuite.** Le rappel lexical ne coûte aucune RAM en plus ; le sémantique est optionnel.
3. **Les faits ont un cycle de vie.** Le dédoublonnage par hash arrête les doublons, pas la vérité périmée — un fait peut être remplacé.
4. **Appliquer dans le code, pas dans les prompts.** Épinglage, séparation read/exec, refus fail-closed.
5. **Simple bat malin.** Consolider les capacités éprouvées, jamais des fusions de code à l'aveugle ; couper tout ce qui n'a pas de ROI mesuré.

Détail : [`docs/THEORY_AND_ROADMAP.md`](docs/THEORY_AND_ROADMAP.md).

## Structure du dépôt

```
src/unified_agent_env/   kernel · gateway · security · transport · plugins · clients · dashboard · cli
plugins/                 security_guard · handles_store · semantic_memory · vector_visualizer
tests/                   test_kernel_skeleton · test_full_unified_mcp
scripts/                 verify_multi_ai.py (vérif. tool-calling en direct, optionnelle)
docs/                    MCP_ISSUES_AND_SOLUTIONS · THEORY_AND_ROADMAP
research/                dossier de recherche approfondie
config.example.json      valeurs par défaut (à copier dans ton UAE_HOME)
```

<sub>MIT · par **Malik Belkacemi** ([MlkBlk-IT](https://github.com/MlkBlk-IT)) · Montréal · CPU uniquement, budget `0 $`, preuves d'abord.</sub>