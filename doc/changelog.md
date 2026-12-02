# Changelog — PC Agent AI

Riepilogo cronologico delle funzionalità, ottimizzazioni e hardening sviluppati.

## 1. Avvio & Portabilità (`v1.1.0`)

- Aggiunto installer grafico dedicato (`modules/installer.py`) avviato da `install.bat` con finestra di avanzamento (progress bar, checklist dei 5 step, log live e pulsante `Launch App`, più fallback `--cli`).
- Aggiunta verifica automatica di **LibreHardwareMonitor** durante l'installazione: rileva installazioni/processi già presenti e, se assente, scarica in sicurezza l'ultima release ufficiale da GitHub in `tools/LibreHardwareMonitor/` (con validazione HTTPS/host e protezione Zip Slip).
- Corretto `avvia_agent.bat` con percorsi relativi (`%~dp0`) e rilevamento automatico di `.venv\Scripts\pythonw.exe`, `pythonw` e `pyw`.
- Creato `install.bat` per installazione automatica (`.venv`, `requirements.txt`, `LibreHardwareMonitor`, `config/.env`, collegamento automatico sul Desktop con icona Windows).
- Rimossi tutti i riferimenti personali e hardware hardcoded: rilevamento dinamico di CPU, core, RAM, GPU, dischi e versione Windows.
- Aggiunto loader nativo per `.env` / `config/.env` in `config/settings.py`.

## 2. Telemetria Hardware & UI (`v1.2.0`)

- Aggiunto pulsante **`Settings`** nella barra principale con finestra modale dedicata per configurare/aggiornare `GEMINI_API_KEY` (campo mascherato con toggle `Show`/`Hide`, salvataggio sicuro in `config/.env` e riconnessione live di `GeminiAgent` senza riavvio) e modificare modello Gemini, soglie di allerta, intervalli telemetria e FPS Cap (`config/user_settings.json`, con `Reset Default`).
- Aggiunto consumo CPU in Watt (`CPU Package`) e velocità ventole scheda madre (`RPM`) da LibreHardwareMonitor.
- Rilevamento dinamico di tutti i dischi montati, disposti su griglia 2 colonne con colore indipendente per singolo disco (`#ff5252` critico `>= 90%`, `#ffb74d` warning `>= 80%`, `#ce93d8` normale).
- Aggiunti dettagli completi dei banchi RAM fisici (slot, capacità, DDR, frequenza `MHz`, voltaggio, codice modello, modalità `Dual Channel`) e pulsante `RAM Detail`.
- Aggiunta riga live Rete (interfaccia attiva, link speed, IP locale, `↓ / ↑` e `Ping` verso `1.1.1.1`).
- Aggiunti `Fan %` e `Clock MHz` sulla riga GPU.
- Aggiunto footer inferiore con versione Windows 11 e versione driver grafico NVIDIA; ancorati `footer_frame` e `input_frame` in basso (`side=tk.BOTTOM`) con finestra iniziale `900x760`.
- Rilevamento automatico del piano energetico attivo all'avvio (`Gaming Mode ●` / `Balance ●`).
- Unificato `Top Process` (Top 5 CPU + Top 5 RAM), aggiunto `Clear` e uniformate le etichette pulsanti in inglese sintetico.

## 3. Agent AI (Google Gemini)

- Esposti a `GeminiAgent` tutti i nuovi tool di telemetria, analisi spazio `C:`, banchi RAM, rete/ping, versioni OS/driver, chiusura sicura processi e protezione porta LHM.
- Aggiunta inizializzazione resiliente in background (l'app funziona anche offline o senza API key).
- Implementato fallback automatico tra modelli Gemini (`gemini-3.8-flash` -> `3.7-flash` -> `3.5-flash-lite` -> `3.1-flash-lite`) su errori `503`/`504`/`429`/`404` preservando la cronologia.

## 4. Architettura, Sicurezza, Test & Skill

- Riorganizzato il repository in `config/`, `modules/`, `tests/`, `reports/`, `doc/` e `.agents/` (`rules/`, `skills/`).
- Eseguito audit SAST/DAST/Pentest/Hardening: eliminato ogni `shell=True`, aggiunti `timeout` espliciti, validazione stretta su `ping`/`disk`/`kill`, mascheramento `%USERPROFILE%`, conferma nativa HITL (`messagebox.askyesno`) sui 5 tool sensibili e pulsante **`Lock LHM`** per bloccare la porta `8085` dalla LAN via Windows Firewall.
- Creata suite `pytest` con report JUnit XML (`reports/junit.xml`) e soglia di copertura `>= 80%` (66 test, ~81% coverage).
- Create regole di progetto (`project.md`, `security.md`, `testing.md`) e skill validate (`test-suite`, `usability-test`, `skill-evaluator`, `dependency-upgrade`).

## 5. Ottimizzazioni Gaming Mode, Servizi BG & Telemetria Avanzata

- **Blocco anti-riavvio per Servizi Background**: `pausa_servizi_gaming()` salva in `reports/gaming_state.json` il tipo di avvio originale (`servizi_start_type` letto da `HKLM\SYSTEM\CurrentControlSet\Services\*`), imposta `sc.exe config <servizio> start= disabled` prima di `Stop-Service -Force` per impedire a SCM/DCOM/Task Scheduler di riavviarli, e `riavvia_servizi_gaming()` ripristina esattamente il tipo di avvio originale (`delayed-auto`, `auto`, `demand`) prima di `Start-Service`.
- **Espansione allowlist a 12 servizi background**: aggiunti `UsoSvc`, `DPS`, `PcaSvc`, `Spooler`, `WpnService`, `TrkWks`, `lfsvc`, `BDESVC` e `WerSvc` agli originali `WSearch`, `SysMain` e `DiagTrack` (escluso intenzionalmente `DoSvc` perché protetto da Windows PPL `WINDOWS LIGHT`).
- **Colorazione telemetria su soglie temperature e Ping**: la barra CPU ora considera anche la temperatura (°C) oltre al carico (%), i dischi evidenziano `temp_alta`/`temp_critica`, e la barra Rete cambia colore quando il Ping supera `100 ms` (arancione) o raggiunge `>= 150 ms` / `Timeout` (rosso).
- **UI & Settings**: aggiornate le soglie default (`CPU 70/90 °C`, `GPU 70/90 °C`, `Disk 50/65%`, `Ping 100/150 ms`), allineati tutti i campi a coppie nella finestra Settings con `RAM Crit (%)` in fondo, ed esplicitato l'acronimo `UAC (User Account Control)` in tutti i tooltip e dialoghi di conferma.
- **Tuning NVIDIA extra via NVAPI (zero UAC)**: `applica_tuning_nvidia_gaming()` imposta automaticamente in Gaming Mode **Low Latency Mode (`ON`)** e **Power Management (`Prefer Maximum Performance`)**, con snapshot in `gaming_state.json` e ripristino fedele in `ripristina_tuning_nvidia_gaming()` su Balance.
- **Batch UAC unificato in Gaming Mode**: `esegui_batch_uac_gaming()` accorpa Servizi BG, HAGS e Standby RAM confermati dall'utente in **1 solo prompt UAC**.
- **Pulizia mirata spazio su `C:`**: aggiunti `analizza_cache_pulibili_c()` e `pulisci_cache_mirata_c()` (DirectX Shader Cache, NVIDIA DX/GLCache, Windows/User Temp) integrati in `Storage` (con conferma esplicita) e come tool HITL per Gemini.
- **Colorazione granulare per singolo valore**: introdotto `_RichTelemetryRow` in `PCAgentGUI` per colorare solo il singolo dato fuori soglia (es. temperatura CPU/GPU/disco, spazio disco o `Ping > 100 ms`) invece dell'intera riga.
- **System Tray nativa + avvio minimizzato**: aggiunto `modules/tray.py` (API Win32 `Shell_NotifyIconW`, zero dipendenze esterne) con menu rapido (*Mostra / Gaming Mode / Balance Mode / Esci*), chiusura `X` in tray, opzione `START_MINIMIZED` in Settings e flag CLI `--minimized` (**71 test**, **80.35% coverage**).

## 6. Performance, Streaming AI, TRIM SSD, LHM Auto-Start & Win Gaming Tuning

- **TRIM SSD da chat AI**: aggiunto `esegui_trim_ssd()` in `modules/tools.py` + wrapper HITL in `modules/ai_agent.py` (validazione stretta lettera disco, blocco automatico su HDD meccanici, `defrag <LETTER>: /L /V` con elevazione puntuale UAC).
- **LibreHardwareMonitor zero-click**: `modules/installer.py` preconfigura automaticamente `LibreHardwareMonitor.config` (`127.0.0.1:8085` solo localhost, avvio minimizzato) e registra il task pianificato Windows `PC_Agent_AI_LHM_AutoStart` (`/SC ONLOGON /RL HIGHEST`), avviato anche silenziosamente all'apertura di `PC Agent AI`.
- **Fix Net Tuning**: sostituiti gli apici doppi interni nei percorsi `reg.exe` con apici singoli `'HKLM\...'` dentro `-Command "..."` e aggiunto doppio refresh badge (`1500 ms` + `4000 ms`) post-UAC.
- **Nuovo modulo `modules/win_gaming_tuning.py` + 12° badge `Win Gaming`**: aggiunti tuning MMCSS `Tasks\Games` (`GPU Priority=8`, `Priority=6`, `Scheduling/SFIO=High`), CPU Core Parking OFF (`CPMINCORES=100%`), GameDVR OFF (HKCU), controllo/toggle MPO (`OverlayTestMode=5`) e verifica read-only **MSI Mode** su GPU NVIDIA e NIC fisiche, tutto reversibile con snapshot e 1 solo UAC.
- **Streaming Chat AI + cache `hw_info`**: aggiunto `invia_stream()` (`send_message_stream`) in `modules/ai_agent.py` e streaming live parola per parola nella console Tkinter di `modules/agent_win11.py`, eliminando le query hardware duplicate all'init dell'AI.
- **Riduzione overhead telemetria (Blocco 1)**: sostituito `ping.exe` con ping ICMP nativo in-process `IcmpSendEcho` (`iphlpapi.dll` via `ctypes`), introdotto HTTP Keep-Alive persistente verso LHM (`127.0.0.1:8085`) e polling differenziato (tick veloce `1s` vs dischi/rete/S.M.A.R.T. ogni 10 cicli).
- **Nuove Skill**: aggiunte `.agents/skills/docs-sync` e `.agents/skills/continuous-optimizer` validate con `skill-evaluator` (**88 test**, **80.68% coverage**, `0` issue Bandit High/Medium).
- **RAM & Windows Lite (Anti-Widget + Working Set)**: aggiunti in `modules/win_gaming_tuning.py` (esposti anche a `GeminiAgent` con conferma HITL) `stato_ram_windows_lite()`, `attiva_ram_windows_lite()` / `ripristina_ram_windows_lite()` (Widget taskbar e pre-caricamento WebView2 OFF, App UWP background OFF, Search Highlights OFF, Edge Startup Boost OFF, tutto con snapshot reversibile) e `riduci_working_set_background()` (`psapi.EmptyWorkingSet` sui soli processi background non protetti senza chiudere app).
- **Riduzione overhead telemetria (Blocco 2 — Zero Subprocess & Single-Pass)**: eliminati i subprocess periodici ogni 5s (`powercfg.exe` sostituito da `powrprof.dll` `PowerGetActiveScheme`/`PowerReadACValueIndex` in `modules/win_gaming_tuning.py`; `netsh.exe` sostituito da lettura diretta `winreg` su `FirewallRules` in `modules/tools.py`), unificate le 3 sessioni NVAPI DRS in un'unica sessione (`_nvapi_drs_get_multi`), saltata la scansione PCI MSI Mode durante il polling barra (`includi_msi=False`), introdotta cache TTL `30s` con invalidazione per monitor DLDSR e sicurezza LHM in `stato_ottimizzazioni_gaming(usa_cache=True)`, e resa single-pass la visita del JSON LibreHardwareMonitor (`_estrai_sensori_lhm_single_pass`) (**92 test**, **80.67% coverage**, `0` issue Bandit High/Medium).
- **AI & Settings (Aree 2 + 3)**: aggiunta validazione `PING_WARN_MS < PING_CRIT_MS` in `config/settings.py`; aggiunti tuning HKCU zero-UAC 100% reversibili **Windows Game Mode + Optimizations for Windowed Games** (`stato_game_mode_windows`, `attiva_game_mode_windows`, `ripristina_game_mode_windows` con snapshot in `gaming_state.json`); unificato il loop di fallback modelli in `modules/ai_agent.py` (`_esegui_con_fallback`) con nuovi trigger `RESOURCE_EXHAUSTED` / `DEADLINE_EXCEEDED` e nuovi tool esposti (`stato_ottimizzazioni_gaming`, Game Mode HITL); anticipata l'inizializzazione di `GeminiAgent` in `_carica_info_hw()` prima della query PowerShell RAM passando `hw_info` completo (`windows`, `cpu`, `gpu`) (**95 test**, **81.12% coverage**, `ai_agent.py` salito al **81%**, `0` issue Bandit High/Medium).
- **Refactoring modulare incrementale (Area 4) & Regole Markdown**: estratto il modulo dedicato `modules/lhm_sensors.py` (client HTTP Keep-Alive + parser single-pass LibreHardwareMonitor) con facciata 100% retrocompatibile in `modules/tools.py` (-208 righe); aggiunti `.markdownlint.json` e `.agents/rules/markdown.md` e risolti tutti i warning `MD022`/`MD031`/`MD032`/`MD012`/`MD047` su `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `doc/*.md` e `.agents/rules/*.md` (**95 test**, **81.17% coverage**, `0` issue Bandit High/Medium).
- **Fix doppia istanza LibreHardwareMonitor all'avvio**: aggiunto `_trova_task_avvio_lhm_esistente()` in `modules/installer.py` per rilevare eventuali attività pianificate LHM preesistenti (es. `LibreHardwareMonitor_Auto`) ed evitare la creazione del task duplicato `PC_Agent_AI_LHM_AutoStart`, riusando il task esistente anche in avvio/chiusura; aggiunta verifica `not installer._lhm_processo_attivo()` in `modules/agent_win11.py` (**96 test**, **81.20% coverage**, `0` issue Bandit High/Medium).
- **Ottimizzazione RAM PC Agent AI & App Background (EcoQoS + Auto-Trim + Lazy GenAI)**: aggiunta in `modules/win_gaming_tuning.py` la **Windows 11 Efficiency Mode (EcoQoS)** reversibile (`imposta_efficiency_mode_processo` via `SetProcessInformation`, integrata in `imposta_priorita_background_gaming` su `Gaming`/`Balance`), protezione del PID della finestra in primo piano in `riduci_working_set_background()` (ora eseguito automaticamente in `Gaming Mode`), auto-trim RAM di `PC Agent AI` (`riduci_working_set_corrente` con `gc.collect()` + `EmptyWorkingSet`) quando minimizzato/in tray, tetto massimo `CHAT_MAX_LINES = 500` sulla console chat e lazy-import di `google-genai` via `_LazyModuleProxy` in `modules/ai_agent.py` (**98 test**, **81.25% coverage**, `0` issue Bandit High/Medium).
