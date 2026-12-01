---
name: docs-sync
description: >-
  Allinea e aggiorna automaticamente README.md, doc/architecture.md, doc/changelog.md
  e la documentazione tecnica con lo stato reale di codice, moduli, badge, skill e test.
  Usare dopo nuove feature, refactoring, release SemVer o quando l'utente chiede di
  aggiornare la documentazione del progetto.
---



> **PC Agent AI — Workspace Skill** | **Categoria:** Documentation & Governance | **Versione:** 1.0.0 | **Autore:** Elpool95

---

# Docs Sync — Aggiornamento Documentazione

Procedura sistematica per mantenere allineati `README.md`, `doc/architecture.md`, `doc/changelog.md`, `doc/security.md` e `doc/testing-and-skills.md` al codice reale di `PC_Agent_AI`.

## Procedura di esecuzione

1. **Rilevare lo stato reale del repository**:
   - Leggere `APP_VERSION` in `config/settings.py`.
   - Elencare i moduli effettivi in `modules/`, i test in `tests/` e le skill in `.agents/skills/`.
   - Verificare i badge in `stato_ottimizzazioni_gaming()` (`modules/tools.py`) e i tool registrati in `modules/ai_agent.py`.

2. **Aggiornare i documenti chiave**:
   - `README.md`: allineare versione corrente (`APP_VERSION`), elenco funzionalità principali, griglia badge Gaming Status, struttura di `modules/` e requisiti.
   - `doc/architecture.md`: aggiornare l'albero del repository (`modules/`, `tests/`, `.agents/skills/`) e la descrizione dei componenti chiave.
   - `doc/changelog.md`: aggiungere le nuove funzionalità, ottimizzazioni, fix e metriche di test/coverage in ordine cronologico senza rimuovere voci storiche.
   - `doc/security.md` / `doc/testing-and-skills.md`: aggiornare solo se sono cambiati controlli di sicurezza, tool HITL, regole o elenco skill.

3. **Criteri di verifica**:
   - Nessun riferimento a file, moduli o flag inesistenti; nessun percorso assoluto personale o segreto hardcoded.
   - Eseguire `python .agents/skills/skill-evaluator/scripts/evaluate_skills.py` se sono state aggiunte/modificate skill.
   - Confermare che la suite `python -m pytest -c config/pytest.ini --rootdir=.` passi (`0` errori, coverage `>= 80%`).

---

*PC Agent AI Skill v1.0.0 — Autore: Elpool95 | Licenza: MIT | Validata con `skill-evaluator` | Documentazione: `doc/testing-and-skills.md`*
