---
name: sonar-quality-check
description: >-
  Verifica qualità del codice, complessità cognitiva, code smell e security hotspot
  in stile SonarQube/SonarLint sui file Python modificati. Usare quando si aggiunge
  una nuova feature, si modifica modules/ o config/, o quando Sonar segnala errori.
---



> **PC Agent AI — Workspace Skill** | **Categoria:** Quality & Security | **Versione:** 1.0.0 | **Autore:** Elpool95

---

# SonarQube Quality Check Skill

Procedura standard per prevenire, rilevare e correggere issue SonarQube / SonarLint su ogni nuova feature in `PC_Agent_AI`.

## Procedura di verifica

1. **Analisi diretta con plugin SonarQube (se installato e attivo)**:
   - Eseguire `sonar-analyze` su tutti i file Python creati o modificati (`modules/`, `config/`, `tests/`).
   - Risolvere subito ogni issue **Blocker**, **Critical** o **High** (e i nuovi Code Smell introdotti dalla feature) usando `sonar-fix-issue` o refactoring mirato.
   - Prima di una release, verificare anche `sonar-quality-gate` (stato `PASS`) e `sonar-duplication`.

2. **Checklist preventiva sui file modificati (sempre eseguibile anche offline)**:
   - **Complessità cognitiva (`S3776`)**: spezzare funzioni con molti `if/elif` o loop annidati in helper dedicati (`<= 15`).
   - **Stringhe duplicate (`S1192`)**: estrarre in costanti i letterali ripetuti >= 3 volte.
   - **Dead code & eccezioni (`S1481`, `S1172`, `S5754`)**: rimuovere import/variabili inutilizzati e restringere i blocchi `except`.
   - **Security Hotspots**: verificare assenza di `shell=True`, validazione input su comandi OS/registro e timeout su chiamate di rete.

3. **Verifica SAST e Coverage locale (obbligatoria)**:
   ```bash
   python -m py_compile config/settings.py modules/tools.py modules/ai_agent.py modules/agent_win11.py modules/installer.py modules/tray.py
   python -m bandit -r modules config -ll
   python -m pytest -c config/pytest.ini --rootdir=.
   ```

4. **Criteri di completamento**:
   - `0` issue Sonar Blocker/Critical/High (o segnalazione esplicita se il plugin SonarQube non è attivo).
   - `0` issue `bandit` di severità Medium/High.
   - `0` test falliti e copertura totale **`>= 80%`** con `reports/junit.xml` aggiornato.

---

*PC Agent AI Skill v1.0.0 — Autore: Elpool95 | Licenza: MIT | Validata con `skill-evaluator` | Documentazione: `doc/testing-and-skills.md`*
