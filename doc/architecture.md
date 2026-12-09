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
│   └── skills/                 # Skill on-demand (test-suite, usability-test, skill-evaluator, dependency-upgrade, docs-sync, continuous-optimizer)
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
│   ├── ai_agent.py             # Client Google Gemini (lazy-init on-demand, 30 tool consolidati, HITL, fallback modelli)
│   ├── installer.py            # Installer grafico/CLI (.venv, dipendenze, LHM, icona Desktop)
│   ├── lhm_sensors.py          # Client HTTP Keep-Alive e parser single-pass sensori LibreHardwareMonitor
│   ├── nvapi_drs.py            # Interfaccia in-process NVAPI DRS, rilevamento monitor/DLDSR e Pannello NVIDIA
│   ├── settings_dialog.py      # Finestra modale SettingsDialog (API key + soglie + profilo Gaming Mode)
│   ├── state_store.py          # Persistenza JSON atomica/thread-safe e helper privilegi/elevazione UAC
│   ├── tools.py                # Facciata telemetria (NVML, powrprof.dll, LHM, IcmpSendEcho), dischi, rete, servizi BG, TRIM, cache, firewall
│   ├── tray.py                 # Icona nativa Windows System Tray (Shell_NotifyIconW, zero dipendenze)
│   └── win_gaming_tuning.py    # Ottimizzazioni Windows Gaming (MMCSS Tasks\Games, Core Parking, GameDVR, MPO, MSI Mode, EcoQoS, Win11 Timer)
├── reports/                    # Report JUnit XML e log runtime (ignorati da Git)
├── tests/                      # Suite di test unitari, sicurezza e GUI
│   ├── test_ai_agent.py
│   ├── test_gui.py
│   ├── test_installer.py
│   ├── test_skills_evaluator.py
│   ├── test_tools.py
│   └── test_win_gaming_tuning.py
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
- Centralizza le soglie di allerta (`CPU_WARN=70`, `CPU_CRIT=90`, `GPU_TEMP_WARN=70`, `GPU_TEMP_CRIT=90`, `RAM_CRIT=85`, `DISK_WARN=50`, `DISK_CRIT=65`, `DISK_TEMP_WARN/CRIT` differenziate HDD/SSD, `PING_WARN_MS=100`, `PING_CRIT_MS=150`), `GAMING_PAUSABLE_SERVICES` (13 servizi background), `SAFE_TO_CLOSE`, `PROTECTED_PROCESSES` e `NO_WINDOW`.

### 2. Telemetria & Strumenti (`modules/tools.py`)

- **CPU & Ventole**: utilizzo via `psutil`; temperatura, consumo `W` e ventole scheda madre (`RPM`) via LibreHardwareMonitor (`http://localhost:8085/data.json`).
- **RAM**: utilizzo e paging via `psutil`; dettaglio banchi fisici, frequenza `MHz`, voltaggio, tipo DDR e modalità canale (`Dual Channel` / `Single Channel`) via WMI (`Win32_PhysicalMemory`).
- **Dischi**: rilevamento dinamico di tutte le unità montate, mappatura `PhysicalDriveX`, velocità `R/W MB/s` e analisi cache principali su `C:`.
- **GPU NVIDIA**: utilizzo `%`, temperatura `°C`, VRAM, Watt, Fan `%`, Core Clock `MHz` e versione driver via NVML `nvidia-ml-py` in-process (con cache statica e fallback `nvidia-smi`).
- **Rete**: interfaccia attiva, link speed, IP locale, traffico `↓ / ↑` e latenza `Ping` ICMP nativo (`IcmpSendEcho` via `iphlpapi.dll` con handle persistente).
- **Sistema & Controllo**: rilevamento versione Windows 11 e driver GPU, piano energetico attivo via `powrprof.dll` (fallback `powercfg`), gestione app all'avvio (`HKCU\Run`), pulizia `TEMP`, chiusura/throttle sicuri processi e protezione porta `8085` via Windows Firewall.

### 3. Agent AI (`modules/ai_agent.py`)

- Costruisce il prompt di sistema dinamicamente dall'hardware rilevato (`_hw_info_cache`) con **lazy-init reale** (nessun import `google-genai` all'avvio finché non si invia un messaggio).
- Espone **30 tool consolidati**, gestisce il fallback automatico su errori `503`/`504`/`429`/`404` (limitando la cronologia ricreata) e applica conferma obbligatoria HITL su tutti i tool mutativi.

### 4. Interfaccia Grafica (`modules/agent_win11.py` + `modules/settings_dialog.py`)

- Finestra `850x695` (minima `780x600`) con `footer_frame` e `input_frame` ancorati in basso (`side=tk.BOTTOM`) così da restare sempre visibili.
- Griglia dinamica per i dischi con diffing UI su `_RichTelemetryRow` e badge Gaming per evitare ridisegni superflui, oltre a guardia anti doppio-click e chunk coalescing sullo streaming AI.
- Inizializzazione non bloccante di `GeminiAgent` e telemetria Eco/Auto-Game Boost attiva anche quando minimizzata nella System Tray.
