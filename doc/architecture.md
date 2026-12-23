# Architettura — PC Agent AI

## Panoramica

**PC Agent AI** è un'applicazione desktop Python/Tkinter portabile per Windows 10/11 che combina:

1. **Telemetria hardware live** (aggiornamento `1s` in modalità normale / `2.5s` Eco in Gaming Mode su thread daemon separati).
2. **Azioni rapide locali** (a 0 token) per analisi processi, dischi, RAM, avvio automatico, piani energetici e sicurezza LHM.
3. **Chatbot AI (Google Gemini)** con rilevamento dinamico dell'hardware del PC, esecuzione sicura di tool locali e fallback automatico tra modelli.

## Struttura del repository

```text
PC_Agent_AI/
├── .agents/
│   ├── rules/                  # Regole sempre attive (project.md, security.md, testing.md, sonar-quality.md, devops-dependencies.md, markdown.md)
│   └── skills/                 # Skill on-demand (continuous-optimizer, dependency-upgrade, docs-sync, skill-evaluator, sonar-quality-check, test-suite, usability-test)
├── config/
│   ├── __init__.py
│   ├── .env.example            # Template API key Gemini
│   ├── pytest.ini              # Configurazione pytest (JUnit XML + coverage >= 80%)
│   └── settings.py             # Soglie allerta, modelli Gemini, processi protetti, loader .env
├── doc/                        # Documentazione tecnica di progetto
│   ├── architecture.md
│   ├── changelog.md
│   ├── security.md
│   └── testing-and-skills.md
├── modules/
│   ├── __init__.py
│   ├── agent_win11.py          # GUI Tkinter (PCAgentGUI, _RichTelemetryRow)
│   ├── ai_agent.py             # Client Google Gemini (lazy-init on-demand, 40 tool consolidati, HITL, fallback modelli)
│   ├── ascii_ui.py             # Rendering dashboard e banner ASCII/CRT nella console
│   ├── event_viewer_dialog.py  # Finestra diagnostica Event Viewer Windows (errori critici e sospensione)
│   ├── gaming_services.py      # Gestione reversibile servizi BG (fissi + per-utente) e batch UAC Gaming/Balance
│   ├── gpu_driver_cleaner.py   # Pulizia DDU nativa Driver Store GPU e blocco driver Windows Update
│   ├── gui_actions.py          # Azioni locali GUI (Top Process, Storage + hiberfil.sys, RAM Detail, GPU DDU, Winget)
│   ├── hardware_ports.py       # Scanner scheda madre PnP e disabilitazione/ripristino porte e controller inutilizzati
│   ├── installer.py            # Installer grafico/CLI (.venv, dipendenze, LHM, icona Desktop, check/download Python)
│   ├── islc_memory.py          # Timer Resolution 0.50 ms, PDH Standby List, MemoryPurge e guardiano ISLC
│   ├── lhm_sensors.py          # Client HTTP Keep-Alive e parser single-pass sensori LibreHardwareMonitor
│   ├── net_tuning.py           # Ping ICMP nativo (IcmpSendEcho), nic info, diagnostica lag e Net Tuning
│   ├── nvapi_drs.py            # Interfaccia in-process NVAPI DRS, rilevamento monitor/DLDSR e Pannello NVIDIA
│   ├── power_tuning.py         # Gestione piani energetici Windows via powrprof.dll (in-process) con fallback powercfg
│   ├── process_tools.py        # Analisi CPU/RAM/processi e terminazione sicura con denylist di sistema
│   ├── settings_dialog.py      # Finestra modale SettingsDialog (API key + soglie + profilo Gaming Mode + Export/Import JSON)
│   ├── state_store.py          # Persistenza JSON atomica (transazione_json + os.replace) e helper privilegi/UAC
│   ├── storage_tools.py        # Analisi dischi/cache, salute S.M.A.R.T., pulizia avanzata/WinSxS, TRIM SSD, defrag HDD, NTFS tuning e ibernazione
│   ├── system_audit.py         # Audit Startup completo + backup/ripristino, BIOS/Device Manager/XMP e Punti di Ripristino
│   ├── tools.py                # Facciata orchestratrice telemetria, Gaming Mode, servizi BG, firewall e compatibilità
│   ├── tray.py                 # Icona nativa Windows System Tray (Shell_NotifyIconW + IPC risveglio istanza singola, zero dipendenze)
│   ├── win_gaming_tuning.py    # Ottimizzazioni Windows Gaming (MMCSS, Core Parking, GameDVR, MPO, MSI Mode, Mouse Accel, Bing OFF, UX Win11)
│   ├── windows_events.py       # Lettura Event Log Windows (System/Application) e diagnostica sospensione
│   └── winget_tools.py         # Aggiornamenti app/runtime e debloat UWP sicuro (allowlist curata) via Winget
├── reports/                    # Report JUnit XML e log runtime (ignorati da Git)
├── tests/                      # Suite di test unitari, sicurezza e GUI
│   ├── test_ai_agent.py
│   ├── test_gpu_driver_cleaner.py
│   ├── test_gui.py
│   ├── test_hardware_ports.py
│   ├── test_installer.py
│   ├── test_nvapi_drs.py
│   ├── test_skills_evaluator.py
│   ├── test_system_audit.py
│   ├── test_tools.py
│   ├── test_win_gaming_tuning.py
│   ├── test_windows_events.py
│   └── test_winutil_features.py
├── tools/
│   └── build_exe.py            # Build standalone Windows (.exe) tramite PyInstaller
├── avvia_agent.bat             # Launcher portabile senza console (pythonw -m modules.agent_win11)
├── install.bat                 # Installer automatico (.venv, dipendenze, config/.env, icona Desktop)
├── README.md
├── requirements.txt
└── requirements-dev.txt
```

## Componenti chiave

### 1. Configurazione (`config/settings.py`)

- Carica automaticamente `GEMINI_API_KEY` da `.env` o `config/.env` senza dipendenze esterne.
- Definisce `GEMINI_MODEL` (`gemini-3.8-flash`), la catena `GEMINI_FALLBACK_MODELS` (`gemini-3.7-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`) e `GEMINI_TIMEOUT_MS`.
- Centralizza le soglie di allerta (`CPU_WARN=70`, `CPU_CRIT=90`, `GPU_TEMP_WARN=70`, `GPU_TEMP_CRIT=90`, `RAM_CRIT=85`, `DISK_WARN=50`, `DISK_CRIT=65`, `DISK_TEMP_WARN/CRIT` differenziate HDD/SSD, `PING_WARN_MS=100`, `PING_CRIT_MS=150`), `GAMING_PAUSABLE_SERVICES` (14 servizi background), `SAFE_TO_CLOSE`, `PROTECTED_PROCESSES` e `NO_WINDOW`.

### 2. Telemetria & Moduli Specializzati (`modules/tools.py`)

- **CPU & Ventole** (`lhm_sensors.py`): utilizzo via `psutil`; temperatura, consumo `W` e ventole scheda madre (`%` PWM via `Controls` con fallback `RPM`) via LibreHardwareMonitor (`http://localhost:8085/data.json`) con cache dischi resiliente e regex precompilate.
- **RAM & ISLC** (`islc_memory.py`): Timer Resolution `0.50 ms` (zero UAC), lettura Standby RAM via PDH, purge e guardiano ISLC con cooldown `45s`; dettaglio banchi fisici e modalità canale via WMI (`Win32_PhysicalMemory`) con cache `hw_cache.json`.
- **Dischi & Storage** (`storage_tools.py`): rilevamento dinamico delle unità montate, mappatura `PhysicalDriveX`, velocità `R/W MB/s`, salute S.M.A.R.T. combinata Windows+LHM, analisi/pulizia cache sicure su `C:` via `os.scandir` e TRIM SSD (`defrag /L`).
- **GPU NVIDIA** (`tools.py` + `nvapi_drs.py`): utilizzo `%`, temperatura `°C`, VRAM, Watt, Fan `%`, Core Clock `MHz` e versione driver via NVML `nvidia-ml-py` in-process (con cache statica e fallback `nvidia-smi`), oltre a NVAPI DRS (`Max Frame Rate`, `Low Latency`, `Power Management`, DLDSR).
- **Rete & Latenza** (`net_tuning.py`): interfaccia attiva, link speed, IP locale, traffico `↓ / ↑`, latenza `Ping` ICMP nativo (`IcmpSendEcho` via `iphlpapi.dll` con handle persistente), `_ping_multiplo` e Net Tuning reversibile.
- **Persistenza & Controllo Sistema** (`state_store.py` + `tools.py`): persistenza JSON atomica/transazionale (`transazione_json` + `os.replace`), piano energetico attivo via `powrprof.dll`, app all'avvio (`HKCU\Run`), chiusura/EcoQoS sicuri processi e regola porta `8085` su `winreg`.

### 3. Agent AI (`modules/ai_agent.py`)

- Costruisce il prompt di sistema dinamicamente dall'hardware rilevato (`_hw_info_cache`) con **lazy-init reale** (nessun import `google-genai` all'avvio finché non si invia un messaggio).
- Espone **40 tool consolidati**, gestisce il fallback automatico su errori `503`/`504`/`429`/`404` (limitando la cronologia ricreata) e applica conferma obbligatoria HITL su tutti i tool mutativi.

### 4. Interfaccia Grafica (`modules/agent_win11.py` + `modules/settings_dialog.py`)

- Finestra `850x695` (minima `780x600`) con `footer_frame` e `input_frame` ancorati in basso (`side=tk.BOTTOM`) così da restare sempre visibili.
- Griglia dinamica per i dischi con diffing UI su `_RichTelemetryRow` e badge Gaming per evitare ridisegni superflui, indicatore persistente `🛡 Admin` (verde se Admin, spento se Standard) con auto-elevazione UAC sicura all'avvio (`eleva_avvio_admin_se_necessario`), guardia anti doppio-click e chunk coalescing sullo streaming AI.
- Inizializzazione non bloccante di `GeminiAgent` e telemetria Eco/Auto-Game Boost + throttle dinamico CPU/RAM attivo anche quando minimizzata nella System Tray.
