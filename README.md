<p align="center">
  <img src="doc/assets/elpool-agent-pc-logo.png" alt="Elpool Agent PC" width="420" />
</p>

# Elpool Agent PC (PC Agent AI)

**Versione corrente:** `v1.4.0` *(Semantic Versioning `MAJOR.MINOR.PATCH` — aggiornata a ogni patch, minor o major release; fonte unica in `config/settings.py` → `APP_VERSION`)*

Assistente desktop leggero per **Windows 10/11** nato con lo scopo di **ottimizzare al massimo la Gaming Mode e la telemetria hardware soprattutto su PC con componenti datati o configurazioni sbilanciate** (es. CPU di vecchia generazione / 4-core abbinate a GPU moderne, dischi SATA/HDD con molte ore di utilizzo), affiancato da un chatbot AI basato su **Google Gemini** con esecuzione sicura di strumenti locali.

## Perché nasce questo progetto

Su PC con componenti non più recentissimi ogni singolo ciclo di CPU, picco di I/O su disco o processo in background fa la differenza tra un gameplay fluido e continui micro-stutter. **Elpool Agent PC** è progettato per:

- **Ridurre al minimo il collo di bottiglia CPU** in gioco tramite limite FPS automatico adattato al monitor principale (`Hz - 3`), unparking dei core, riduzione priorità dei processi background e telemetria in modalità *Eco* (`2.5s`, priorità `BELOW_NORMAL`).
- **Spostare il carico sulla GPU quando conviene**, rilevando automaticamente configurazioni CPU-bound con GPU RTX e guidando all'attivazione di **DLDSR**, **HAGS** e **PhysX su GPU dedicata**.
- **Tenere sotto controllo l'usura dell'hardware datato**, integrando temperature e stato di salute S.M.A.R.T. stile *CrystalDiskInfo* (`Good` / `Caution` / `Bad`) per SSD, NVMe e HDD.
- **Mantenere tutto 100% reversibile e sicuro**: ogni modifica della Gaming Mode viene salvata su snapshot persistente (`reports/gaming_state.json`) e ripristinata con un clic su `Balance` (anche dopo il riavvio), senza mai toccare processi di sistema o anti-cheat.

## Funzionalità principali

- **Telemetria live (1s standard / 2.5s Eco in Gaming Mode)**:
  - **CPU**: utilizzo `%`, temperatura `°C` (colorata dinamicamente su soglie `CPU_WARN` / `CPU_CRIT`), consumo `W` e ventole di sistema `%` *(via PWM `Controls` di LibreHardwareMonitor, con fallback `RPM`)*.
  - **RAM**: utilizzo, tipo DDR, frequenza attiva `MHz`, modalità canale (`Dual Channel` / `Single Channel`) e dettaglio dei singoli banchi fisici.
  - **Dischi & Salute S.M.A.R.T.**: rilevamento automatico di tutte le unità montate, spazio libero, velocità `R/W MB/s`, **temperatura `°C`** (soglie differenziate SSD vs HDD con colorazione dedicata) e **stato salute stile CrystalDiskInfo** (`Good %`, `Caution`, `Bad`) con avvisi colore per singolo disco.
  - **GPU NVIDIA**: utilizzo `%`, temperatura `°C` (colorata dinamicamente su soglie `GPU_TEMP_WARN` / `GPU_TEMP_CRIT`), VRAM, consumo `W`, ventole `%` e frequenza Core `MHz` *(via NVML `nvidia-ml-py` in-process, con fallback `nvidia-smi`)*.
  - **Rete**: interfaccia attiva, link speed, IP locale, traffico `↓ / ↑` live e `Ping` nativo in-process (`IcmpSendEcho` via `iphlpapi.dll`, zero `ping.exe`) verso `1.1.1.1` con colorazione automatica (`> 100 ms` arancione, `>= 150 ms` / `Timeout` rosso).
  - **Griglia live Gaming Status (12 badge 3×4)**: indicatori colorati cliccabili in tempo reale per `FPS Cap`, `Timer Resolution (0.5 ms)`, `Standby RAM (ISLC)`, `Servizi BG`, `HAGS`, `DLDSR`, `PhysX`, `VBS/CoreIso`, `LHM Lock`, `NV Tuning`, `Net Tuning` e `Win Gaming` (MMCSS `Tasks\Games`, CPU Core Parking OFF, GameDVR OFF, stato MPO e MSI Mode GPU/NIC).
  - **Footer di sistema**: versione di Windows e versione del driver grafico installato.
- **Azioni rapide locali**:
  - `Top Process`: mostra i Top 5 processi per CPU e i Top 5 per RAM.
  - `Storage`: report dettagliato stile *CrystalDiskInfo* (modello, interfaccia, salute S.M.A.R.T., temperatura, ore di accensione, GB/TB scritti), analisi delle principali cache/cartelle pesanti su `C:`, **pulizia mirata sicura** (con conferma esplicita) di DirectX Shader Cache, NVIDIA DX/GLCache e Windows/User Temp, **pulizia storage avanzata opt-in** (Windows Update Cache, Delivery Optimization, cache dev `pip`/`npm`/`pnpm`/`cargo`/`gradle` e pulizia componenti **WinSxS** via `DISM /StartComponentCleanup`) e **gestione ibernazione (`C:\hiberfil.sys`)** con disattivazione guidata per liberare spazio su SSD.
  - `Winget`: verifica localmente gli aggiornamenti app/runtime disponibili (evidenziando i runtime gaming `.NET`, `Visual C++`, `DirectX`, `NVIDIA`/`AMD`) e il bloatware UWP rimovibile nella allowlist sicura, con aggiornamento silenzioso (`winget upgrade --all`) previa conferma.
  - `Gaming Mode` / `Balance`:
    - Attiva il piano *Prestazioni eccellenti* con tuning `powercfg` completo (**8 tweak**: USB Suspend OFF, PCIe Power Mgmt OFF, Disk Standby OFF, CPU Core Unpark 100%, CPU Min/Max State 100%, Boost Aggressive, Active Cooling), con supporto opzionale in `Settings` alla creazione di un **Punto di Ripristino Windows pre-tuning** (`Checkpoint-Computer`, cooldown 24h).
    - Applica ottimizzazioni Windows HKCU senza UAC (Game Mode ON, Game DVR OFF, Notifiche Toast / Non Disturbare / Suoni Notifiche OFF, **Trasparenze Mica/Acrylic, Aero Peek, Miniature Live DWM, Ombre Finestre/Icone e tutte le Animazioni Win32 OFF** con broadcast immediato `WM_SETTINGCHANGE` e snapshot fedele per `Balance`, VRR & Windowed Opt ON, preservando ClearType).
    - **Ottimizzazione nativa stile ISLC**: imposta la **Timer Resolution di Windows a `0.50 ms`** (zero UAC, con protezione `PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION` su Windows 11 anche quando l'app è in System Tray, ripristinata su `Balance`), monitora la **Standby List RAM** via PDH, esegue **auto-purge immediato (`>= 512 MB`)** quando avviata da Admin e attiva il guardiano automatico in background con cooldown anti-thrash e auto-trim dei processi background sotto soglia RAM libera (`<= 768 MB`).
    - Imposta automaticamente via `NVAPI DRS` (zero UAC) il **Limite FPS NVIDIA (`Max Frame Rate`)** in base al monitor principale (`Hz - 3`), **Low Latency Mode (`ON`)** e **Power Management (`Prefer Maximum Performance`)**, ripristinando tutto fedelmente su `Balance`.
    - Chiude in sicurezza (oppure mette in **EcoQoS + `BELOW_NORMAL` + I/O Low** se disabilitato da Settings) browser, app background non protette e overlay superflui (`GameBar`, `Overwolf`, `NVIDIA Share/Overlay`, `Medal`), attiva l'**Auto-Game Boost (`HIGH` + I/O HIGH + `EcoQoS OFF`)** su giochi noti, cartelle store e finestre fullscreen pesanti, applica **throttle dinamico CPU/I-O/EcoQoS** sui processi background esosi (`>= 2%` CPU o `>= 150 MB` RAM) senza chiudere né toccare anti-cheat, protegge i giochi dal Working Set trim e propone la pausa con **blocco anti-riavvio** (`start= disabled` + snapshot del tipo di avvio originale) di **14 servizi background Windows** (`WSearch`, `SysMain`, `DiagTrack`, `UsoSvc`, `DPS`, `PcaSvc`, `Spooler`, `WpnService`, `TrkWks`, `lfsvc`, `BDESVC`, `WerSvc`, `BITS`, `wuauserv`).
  - **Avvio automatico Admin & Indicatore `🛡 Admin`**: all'avvio richiede automaticamente l'elevazione **UAC** una sola volta (`--no-admin-auto` previene qualsiasi loop in caso di rifiuto); il pulsante `🛡 Admin` resta sempre visibile (**verde acceso** se *Admin (Zero UAC)*, **spento/grigio** ma cliccabile in *Utente Standard*).
  - **System Tray, Istanza Singola & Avvio minimizzato**: riduce l'app accanto all'orologio di Windows (menu rapido *Mostra / Gaming Mode / Balance Mode / Esci*) mantenendo attivi i worker/guardiano ISLC; impedisce l'apertura di istanze duplicate tramite mutex Windows (`Local\PC_Agent_AI_SingleInstance_Mutex`), riportando in primo piano la finestra già attiva se l'app viene rilanciata; configurabile da `Settings` (`Avvia minimizzato nella System Tray`) o da CLI con `--minimized`.
    - Esegue un **Check-up pre-partita** su HAGS, VRR, PhysX (percorso DCH), **VBS / Integrità della memoria (Isolamento core)** (segnalando l'impatto sulle prestazioni gaming e la nota anti-cheat, con apertura guidata in Sicurezza di Windows), DLDSR su sistemi CPU-bound, dischi HDD con indicizzazione attiva, launcher secondari, rete/ping, spazio dischi, temperature e RAM, con feedback esplicito in console su ogni scelta.
  - `Start App`: elenca in modo completo le applicazioni all'avvio automatico di Windows da Registro (`HKCU`/`HKLM`/`WOW64`), **cartelle Startup** (`Utente`/`Tutti`) e **Task Pianificati di terze parti** all'avvio/logon, con **backup sicuro e ripristino** (`reports/startup_backup/`) via Agent AI.
  - `RAM Detail`: report completo su RAM fisica, paging, moduli installati, **controllo profilo XMP/DOCP/EXPO**, informazioni **BIOS / Scheda Madre** e scansione errori di **Gestione Dispositivi**.
  - `LHM Lock` (badge): verifica l'esposizione sulla LAN della porta `8085` di LibreHardwareMonitor e la blocca/sblocca via Windows Firewall (UAC — *User Account Control*) mantenendo attivo `localhost`.
  - `Settings` (⚙): apre una finestra dedicata direttamente dalla GUI per inserire/aggiornare la `GEMINI_API_KEY` (salvata in `config/.env` con campo mascherato e riconnessione live dell'Agent AI), cambiare il modello Gemini, applicare **preset rapidi Gaming Mode** (`Competitivo`, `Bilanciato`, `Leggero`), **esportare/importare il profilo in JSON portabile** (`Export`/`Import` senza segreti) e personalizzare tutte le soglie allineate per coppia (CPU/GPU/Disk/Ping/Telemetria/FPS Cap/RAM in `config/user_settings.json`, con `Reset Default`).
- **Chatbot AI (Google Gemini)**:
  - Risposte in **streaming in tempo reale** (`send_message_stream` con chunk coalescing e lazy-init reale on-demand per risparmiare ~40–55 MB RAM a riposo) con rilevamento dinamico dell'hardware (e cache `hw_info` all'avvio).
  - Espone **40 tool consolidati** per interrogare tutti i sensori (inclusa salute S.M.A.R.T. dei dischi e stato/toggle **MSI Mode GPU/NIC**), eseguire diagnostica lag/stutter, audit **Driver/BIOS/Gestione Dispositivi/XMP**, gestire **aggiornamenti e debloat sicuro via Winget** (`gestisci_app_winget`), avviare il **TRIM SSD** (`defrag /L`) e gestire l'**ibernazione (`hiberfil.sys`)**, gestire **Net Tuning** (incluso **Interrupt Moderation NIC**, **DNS Switcher** `Cloudflare`/`Google`/`Quad9`/`OpenDNS`/`DHCP` e **Flush DNS**), **Win Gaming Tuning** / **MPO** / **Accelerazione Mouse (`SPI_SETMOUSE`)** / **UX Win11** (`Termina attività` taskbar e menu contestuale classico), **Game Mode Windows**, **RAM & Windows Lite** (Widget OFF, App UWP background OFF, Search Highlights & Bing Search OFF, Edge Preload OFF, riduzione Working Set RAM) e **Defender Scan Cap**, eseguire **fix di sistema guidati** (`DISM /CheckHealth`, `/ScanHealth`, `/RestoreHealth`, `sfc /scannow`, `netsh winsock reset`), analizzare processi/storage/WinSxS, disabilitare/ripristinare app e task all'avvio, creare/elencare punti di ripristino e terminare processi bloccati in modo sicuro (chiedendo sempre conferma esplicita HITL e bloccando processi di sistema/protetti).
  - Fallback automatico tra modelli Gemini in caso di sovraccarico dei server (`503`/`429`).

## Requisiti

- **Windows 10 / 11**
- **Python 3.10+** (con `Add Python to PATH` abilitato) — *opzionale alla prima installazione: se assente, **`install.bat`** scarica e installa automaticamente l'ultima versione stabile ufficiale da `python.org`; inoltre all'avvio PC Agent AI controlla eventuali nuove release, installa l'aggiornamento, ricostruisce automaticamente `.venv` e riavvia l'app*
- **Chiave API Gemini** (gratuita su [Google AI Studio](https://aistudio.google.com/apikey)) — *opzionale: senza chiave la telemetria e i pulsanti locali funzionano comunque*
- *(Opzionale)* **[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)** con Web Server attivo su `http://localhost:8085` per leggere temperatura CPU, Watt CPU e ventole scheda madre
- *(Opzionale)* GPU **NVIDIA** con driver installati per la telemetria GPU (via NVML `nvidia-ml-py` in-process con fallback `nvidia-smi`)

## Installazione rapida

1. Scarica o clona questo repository:

   ```bash
   git clone https://github.com/Elpool95/PC_Agent_AI.git
   cd PC_Agent_AI
   ```

2. Fai doppio clic su **`install.bat`**: se Python 3.10+ non è presente sul PC, scarica e installa automaticamente l'ultima versione stabile da `python.org` (con `Add Python to PATH`), poi apre una piccola interfaccia grafica con barra di avanzamento, stato dei singoli passaggi e log in tempo reale che esegue automaticamente:
   - Creazione dell'ambiente virtuale isolato (`.venv`)
   - Installazione delle dipendenze da `requirements.txt`
   - **Verifica di LibreHardwareMonitor**: controlla se è già installato o attivo sul PC, altrimenti scarica automaticamente l'ultima release ufficiale da GitHub in `tools/LibreHardwareMonitor/`
   - Creazione del file `config/.env` da `config/.env.example`
   - Creazione automatica dell'icona di avvio **"PC Agent AI"** sul Desktop
   *(È disponibile anche la modalità console con `install.bat --cli`).*
3. Apri il file `config/.env` e inserisci la tua API Key:

   ```env
   GEMINI_API_KEY=la_tua_chiave_api
   ```

   *(In alternativa puoi impostare `GEMINI_API_KEY` come variabile d'ambiente di Windows).*
4. Avvia l'app con **`avvia_agent.bat`** (o dal collegamento sul Desktop).

## Personalizzazione

Puoi modificare soglie di allerta, modelli Gemini, app chiudibili in `Gaming Mode` e processi protetti in `config/settings.py`.

## Struttura del progetto

- `config/` — configurazioni, soglie e `pytest.ini` (`settings.py`, `.env.example`)
- `modules/` — moduli applicativi (`agent_win11.py`, `ai_agent.py`, `ascii_ui.py`, `event_viewer_dialog.py`, `gaming_services.py`, `gpu_driver_cleaner.py`, `gui_actions.py`, `hardware_ports.py`, `installer.py`, `islc_memory.py`, `lhm_sensors.py`, `net_tuning.py`, `nvapi_drs.py`, `power_tuning.py`, `process_tools.py`, `settings_dialog.py`, `state_store.py`, `storage_tools.py`, `system_audit.py`, `tools.py`, `tray.py`, `win_gaming_tuning.py`, `windows_events.py`, `winget_tools.py`)
- `tools/` — script di utilità e build (`build_exe.py` per pacchetto standalone PyInstaller) + LibreHardwareMonitor locale
- `tests/` — suite di test unitari, sicurezza e usabilità GUI
- `doc/` — documentazione tecnica completa (`architecture.md`, `security.md`, `testing-and-skills.md`, `licenses.md`, `changelog.md`)
- `reports/` — report di Quality Gate e sicurezza (`quality-security-report.md`), log runtime e JUnit XML locali (`*.log`, `*.xml` ignorati da Git)
- `.agents/` — regole (`rules/`) e skill (`skills/`) per coding agent

## Autore, Copyright & Licenza

- **Autore & Copyright**: `Copyright (c) 2026 Elpool95` — tutti i file sorgente e gli asset grafici (`doc/assets/`) sono rilasciati sotto licenza del progetto.
- **Contribuire**: leggi le linee guida in [CONTRIBUTING.md](CONTRIBUTING.md)
- **Sicurezza**: per segnalare vulnerabilità consulta [SECURITY.md](SECURITY.md) (e i dettagli tecnici in [doc/security.md](doc/security.md))
- **Licenza**: [MIT License](LICENSE) (`SPDX-License-Identifier: MIT`) — per l'elenco completo delle licenze di terze parti (`psutil` BSD-3-Clause, `google-genai` Apache-2.0, `nvidia-ml-py` BSD-3-Clause, `pytest` MIT, ecc.) vedi [doc/licenses.md](doc/licenses.md).
