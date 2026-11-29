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
