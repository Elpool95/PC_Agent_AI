---
name: continuous-optimizer
description: >-
  Analizza periodicamente PC_Agent_AI per individuare ottimizzazioni di performance
  (overhead CPU/RAM, subprocess, polling, streaming AI), nuovi tuning Windows/Gaming
  sicuri e opportunità di modularizzazione del codice. Usare quando l'utente chiede
  cosa ottimizzare ancora, un audit di performance o miglioramenti continui del software.
---

> **PC Agent AI — Workspace Skill** | **Categoria:** Performance & Architecture | **Versione:** 1.0.0 | **Autore:** Elpool95

---

# Continuous Optimizer — Ricerca Continua Ottimizzazioni

Procedura strutturata per analizzare in modo ricorrente `PC_Agent_AI` e proporre/implementare miglioramenti concreti, misurabili e sicuri.

## Aree di analisi obbligatorie

1. **Overhead runtime di `PC Agent AI` (CPU, RAM, I/O)**:
   - Ispezionare `_loop_telemetria()` in `modules/agent_win11.py` e i sensori in `modules/tools.py`.
   - Individuare chiamate `subprocess` / `powershell.exe` frequenti sostituibili con API Win32 native (`ctypes`, `winreg`, `iphlpapi`, NVML) o connessioni keep-alive.
   - Verificare la separazione tra tick veloci (1s) e polling lenti (10–15s) per evitare lavoro ridondante.

2. **Ottimizzazioni Windows & Gaming (sicure e reversibili)**:
   - Controllare copertura di `modules/win_gaming_tuning.py`, `modules/tools.py` e `config/settings.py` (MMCSS, Core Parking, GameDVR, MPO, MSI Mode, NVAPI, Net Tuning, ISLC, servizi BG).
   - Proporre solo interventi 100% reversibili con snapshot in `reports/gaming_state.json`, conferma utente e rispetto rigoroso di `PROTECTED_PROCESSES`.

3. **Reattività AI & UX**:
   - Verificare `modules/ai_agent.py` (streaming `send_message_stream`, cache `hw_info`, latenza tool, fallback modelli) consultando la documentazione aggiornata di `google-genai`.

4. **Debito tecnico & Modularità**:
   - Monitorare dimensione e complessità dei file in `modules/` (`modules/tools.py`, `modules/agent_win11.py`) proponendo estrazioni incrementali retrocompatibili (facciata in `modules/tools.py`).

## Verifica dopo ogni ottimizzazione

- Eseguire sempre il Quality Gate completo:

  ```bash
  python -m py_compile config/settings.py modules/tools.py modules/win_gaming_tuning.py modules/ai_agent.py modules/agent_win11.py
  python -m pytest -c config/pytest.ini --rootdir=.
  bandit -r config modules -ll
  ```

- Aggiornare la documentazione tramite la skill `docs-sync`.

---

*PC Agent AI Skill v1.0.0 — Autore: Elpool95 | Licenza: MIT | Validata con `skill-evaluator` | Documentazione: `doc/testing-and-skills.md`*
