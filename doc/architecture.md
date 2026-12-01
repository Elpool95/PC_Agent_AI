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
│   ├── agent_win11.py          # GUI Tkinter (PCAgentGUI, _RichTelemetryRow, SettingsDialog)
│   ├── ai_agent.py             # Client Google Gemini + HITL + fallback modelli
│   ├── installer.py            # Installer grafico/CLI (.venv, dipendenze, LHM, icona Desktop)
│   ├── lhm_sensors.py          # Client HTTP Keep-Alive e parser single-pass sensori LibreHardwareMonitor
│   ├── tools.py                # Facciata telemetria (NVML, LHM, IcmpSendEcho), dischi, rete, NVAPI, powercfg, servizi BG, TRIM, cache, firewall
│   ├── tray.py                 # Icona nativa Windows System Tray (Shell_NotifyIconW, zero dipendenze)
│   └── win_gaming_tuning.py    # Ottimizzazioni Windows Gaming (MMCSS Tasks\Games, CPU Core Parking, GameDVR, MPO, MSI Mode GPU/NIC)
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
- Centralizza le soglie di allerta (`CPU_WARN=70`, `CPU_CRIT=90`, `GPU_TEMP_WARN=70`, `GPU_TEMP_CRIT=90`, `RAM_CRIT=85`, `DISK_WARN=50`, `DISK_CRIT=65`, `DISK_TEMP_WARN/CRIT` differenziate HDD/SSD, `PING_WARN_MS=100`, `PING_CRIT_MS=150`), `GAMING_PAUSABLE_SERVICES` (12 servizi background), `SAFE_TO_CLOSE`, `PROTECTED_PROCESSES` e `NO_WINDOW`.

### 2. Telemetria & Strumenti (`modules/tools.py`)

- **CPU & Ventole**: utilizzo via `psutil`; temperatura, consumo `W` e ventole scheda madre (`RPM`) via LibreHardwareMonitor (`http://localhost:8085/data.json`).
- **RAM**: utilizzo e paging via `psutil`; dettaglio banchi fisici, frequenza `MHz`, voltaggio, tipo DDR e modalità canale (`Dual Channel` / `Single Channel`) via WMI (`Win32_PhysicalMemory`).
- **Dischi**: rilevamento dinamico di tutte le unità montate, mappatura `PhysicalDriveX`, velocità `R/W MB/s` e analisi cache principali su `C:`.
- **GPU NVIDIA**: utilizzo `%`, temperatura `°C`, VRAM, Watt, Fan `%` e Core Clock `MHz` via `nvidia-smi`.
- **Rete**: interfaccia attiva, link speed, IP locale, traffico `↓ / ↑` e latenza `Ping` verso `1.1.1.1`.
- **Sistema & Controllo**: rilevamento versione Windows 11 e driver GPU, piano energetico attivo (`powercfg`), gestione app all'avvio (`HKCU\Run`), pulizia `TEMP`, chiusura sicura processi e protezione porta `8085` via Windows Firewall.

### 3. Agent AI (`modules/ai_agent.py`)

- Costruisce il prompt di sistema dinamicamente rilevando CPU, core, RAM, GPU e versione Windows a runtime.
- Gestisce il fallback automatico su errori `503`, `504`, `429` e `404` preservando la cronologia chat.
- Applica conferma obbligatoria lato codice (Human-in-the-Loop) su tutti i tool che modificano lo stato del sistema.

### 4. Interfaccia Grafica (`modules/agent_win11.py`)

- Finestra `850x670` (minima `780x580`) con `footer_frame` e `input_frame` ancorati in basso (`side=tk.BOTTOM`) così da restare sempre visibili.
- Griglia dinamica per i dischi con colore indipendente per singola partizione (`#ff5252` critico, `#ffb74d` warning, `#ce93d8` normale) e colorazione automatica basata su soglie per temperature CPU/GPU/dischi e latenza Ping.
- Inizializzazione non bloccante di `GeminiAgent` in background: l'app resta pienamente usabile anche offline.
