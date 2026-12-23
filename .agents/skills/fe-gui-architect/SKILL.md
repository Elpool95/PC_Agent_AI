---
name: fe-gui-architect
description: >-
  Guida alla progettazione, ottimizzazione e aggiunta di interfacce grafiche
  Tkinter (pulsanti, badge telemetria, dialog modali) in PC Agent AI. Usare quando
  si aggiungono nuovi pulsanti, finestre modali o componenti FE in modules/agent_win11.py.
---

> **PC Agent AI — Workspace Skill** | **Categoria:** Frontend & Tkinter GUI | **Versione:** 1.0.0 | **Autore:** Elpool95

---

# Frontend & Tkinter GUI Architect

Workflow standard per aggiungere o ottimizzare interfacce grafiche in `PC_Agent_AI` mantenendo reattività, coerenza visiva, modularità e compatibilità con i test GUI.

## 1. Architettura e Modularità

- **Finestra principale**: `PCAgentGUI` in `modules/agent_win11.py`.
- **Nuove finestre modali / dialog**: creare un modulo dedicato in `modules/` (es. `modules/settings_dialog.py`, `modules/event_viewer_dialog.py`) ereditando da `tk.Toplevel`, impostando `self.transient(parent)` e l'icona `doc/assets/icon.ico`.
- **Separazione responsabilità**: nessuna logica OS/registro/subprocess nella GUI; richiamare solo funzioni esposte in `modules/tools.py` o moduli dedicati.

## 2. Regole di Layout e Tema Scuro

- **Ancoraggio critico**: `footer_frame` e `input_frame` devono essere impacchettati con `side=tk.BOTTOM` **prima** di `chat_area` (`expand=True`), così non vengono mai tagliati a `820x620` o `900x760`.
- **Palette ufficiale**:
  - Sfondo principale: `#1e1e1e` | Pannelli/header: `#252526` | Input/console/Treeview: `#141414`
  - Pulsanti standard: `#2d2d30` (`activebackground="#3e3e42"`, `relief=tk.FLAT`)
  - Stati: attivo/OK `#2e7d32` / `#81c784`, warning `#ffb74d`, critico `#ff5252`, info `#4fc3f7`
- **Etichette pulsanti**: brevi in inglese (2–3 parole, es. `Win Errors`, `GPU DDU`); preservare l'ordine dei primi 6 pulsanti in `btn_frame` (`Top Process` .. `Balance Mode`) verificato da `tests/test_gui.py`.

## 3. Reattività, Threading e Sicurezza (HITL)

1. **Zero blocchi sul thread UI**: eseguire qualsiasi scansione o comando di sistema dentro `threading.Thread(..., daemon=True)` o tramite `self._avvia_azione_unica("chiave", fn)`.
2. **Aggiornamenti thread-safe**: aggiornare i widget solo sul thread principale con `self.root.after(0, ...)` (verificando `winfo_exists()` nelle finestre modali).
3. **Conferma utente (HITL)**: per azioni mutative avviate dalla GUI usare sempre `self._chiedi_conferma_utente(titolo, prompt)` (già thread-safe).

## 4. Verifica Obbligatoria

1. Compilazione statica dei file modificati:
   ```bash
   python -m py_compile modules/agent_win11.py
   ```
2. Test GUI headless/offscreen e suite completa (`config/pytest.ini`):
   ```bash
   python -m pytest -c config/pytest.ini --rootdir=. tests/test_gui.py -v --no-cov
   python -m pytest -c config/pytest.ini --rootdir=.
   ```
3. Applicare la checklist della skill `usability-test` per contrasto, troncamenti e chiusura pulita.

---

*PC Agent AI Skill v1.0.0 — Autore: Elpool95 | Licenza: MIT | Validata con `skill-evaluator` | Documentazione: `doc/testing-and-skills.md`*
