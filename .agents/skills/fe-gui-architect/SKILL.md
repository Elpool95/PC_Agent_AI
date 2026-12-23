---
name: fe-gui-architect
description: >-
  Guida alla progettazione, ottimizzazione e aggiunta di interfacce grafiche
  Tkinter in stile RobCo/C64 CRT (pulsanti compatti, quadranti telemetria, dialog
  modali) in PC Agent AI. Usare quando si aggiungono nuovi pulsanti, finestre
  modali o componenti FE in modules/agent_win11.py.
---

> **PC Agent AI — Workspace Skill** | **Categoria:** Frontend & Tkinter GUI | **Versione:** 1.0.0 | **Autore:** Elpool95

---

# Frontend & Tkinter GUI Architect (RobCo / C64 CRT)

Workflow standard per aggiungere o ottimizzare interfacce grafiche in `PC_Agent_AI` mantenendo lo stile compatto **Commodore 64 + Fallout (RobCo / Pip-Boy CRT)**, reattività e compatibilità con i test GUI.

## 1. Architettura e Dimensioni Compatte

- **Finestra principale**: `PCAgentGUI` (`740x560`, `minsize 680x500`) in `modules/agent_win11.py`.
- **Finestre modali**: moduli dedicati in `modules/` (`settings_dialog.py` da `460px+`, `event_viewer_dialog.py` `760x500` / `minsize 660x420`) con `tk.Toplevel`, `self.transient(parent)` e `doc/assets/icon.ico`.
- **Separazione responsabilità**: nessuna logica OS/registro/subprocess nella GUI; richiamare solo `modules/tools.py` o `modules/ascii_ui.py` per i micro-widget CRT.

## 2. Palette RobCo / C64 CRT & Tipografia

- **Sfondo & Bordi**: root `#0b0f0c`, pannelli/console `#0e1410`, input/pulsanti `#141e17`, bordi fosforo `highlightbackground="#2b4a33"`, `highlightthickness=1`, separatori `1px` `#1d3022`.
- **Font uniforme**: `Consolas 8` (`bold` per intestazioni e valori chiave), `Consolas 9` per console chat e input.
- **Colori semantici**: Pip-Boy green `#4ade80` / `#d9f99d`, C64 cyan `#4fc3f7`, Vault-Tec amber/gold `#ffb74d` / `#ffd54f`, critico `#ff5252`, azione primaria `#1b5e20`, chiusura/cancel `#261616`.
- **Ancoraggio critico**: `footer_frame` e `input_frame` impacchettati con `side=tk.BOTTOM` **prima** di `chat_area` (`expand=True`).

## 3. Pulsanti, Quadranti & Indicatori Live

- **Pulsanti rapidi**: su 2 righe compatte (`padx=7, pady=2`) in `btn_frame`; preservare sempre l'ordine dei primi 6 pulsanti (`Top Process` .. `Balance Mode`) verificato da `tests/test_gui.py`.
- **Quadranti Gaming**: card con bordo `#2b4a33`/`#263029` e barra laterale `3px` per categoria (Ambra GPU, Ciano Timer/RAM/Rete, Verde Windows/HW) + tooltip CRT `[CLICK TO TOGGLE]`.
- **Effetti telemetria (`modules/ascii_ui.py`)**:
  - Percentuali (CPU, RAM, GPU, PSU): `mini_barra_crt_segmenti()` → `[███░░░]` (`█` nel colore attivo, `░` attenuato `#3d5e46`, parentesi `#5b8a67`).
  - Temperature (CPU, GPU): `indicatore_temp_crt()` → `[COOL]` / `[WARM]` / `[HOT!]`.
  - Ventole (CPU, GPU): `rotore_ventola_crt()` → `[|]`, `[/]`, `[-]`, `[\]` (o `[·]` se ferme).
  - **Red Alert Pip-Boy**: gli elementi critici (`#ff5252`) e il bordo del pannello telemetria lampeggiano ogni `550 ms` (`#ff5252` ↔ `#8c2424`) solo in presenza di criticità reali (`_tick_red_alert`).

## 4. Reattività, Sicurezza HITL & Verifica

- Eseguire query/comandi in `threading.Thread(..., daemon=True)` o `_avvia_azione_unica()`, aggiornare la UI con `self.root.after(0, ...)` e chiedere conferma con `_chiedi_conferma_utente()`.
- Verifica obbligatoria dopo ogni modifica FE:
  ```bash
  python -m py_compile modules/agent_win11.py modules/ascii_ui.py modules/settings_dialog.py modules/event_viewer_dialog.py
  python -m pytest -c config/pytest.ini --rootdir=. tests/test_gui.py -v --no-cov
  python -m pytest -c config/pytest.ini --rootdir=.
  ```

---

*PC Agent AI Skill v1.0.0 — Autore: Elpool95 | Licenza: MIT | Validata con `skill-evaluator` | Documentazione: `doc/testing-and-skills.md`*
