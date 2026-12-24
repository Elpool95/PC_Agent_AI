import gc
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest
from modules.agent_win11 import PCAgentGUI


@pytest.fixture(scope="module")
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.update_idletasks()
    except tk.TclError:
        pass
    try:
        root.destroy()
    except tk.TclError:
        pass
    gc.collect()


@pytest.fixture
def gui_app(tk_root):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    with patch("threading.Thread") as mock_thread:
        app = PCAgentGUI(win, enable_tray=False)
    win.update_idletasks()
    yield app, win, mock_thread
    app._cancella_timer_e_risorse()
    if win.winfo_exists():
        win.destroy()
    del app
    gc.collect()


@pytest.mark.smoke
def test_gui_usability_labels_and_bottom_anchor(gui_app):
    app, root, _ = gui_app
    # Verifica etichette pulsanti richieste
    buttons = []
    def collect_buttons(widget):
        for child in widget.winfo_children():
            if isinstance(child, tk.Button):
                buttons.append(child.cget("text"))
            collect_buttons(child)
    collect_buttons(root)

    expected = {"Top Process", "Storage", "Ram Detail", "StartUp App", "Gaming Mode", "Balance Mode", "Winget", "⚙", "Clear", "Send"}
    assert expected.issubset(set(buttons))
    # Verifica ordine esatto dei pulsanti rapidi a sinistra
    assert buttons[:6] == ["Top Process", "Storage", "Ram Detail", "StartUp App", "Gaming Mode", "Balance Mode"]
    # Verifica griglia proporzionale a 12 mezze-colonne (1 tasto = 2 col, ⚙ + Clear = 1 + 1 = 2 col)
    assert int(app.btn_win_errors.grid_info()["columnspan"]) == 2
    assert int(app.btn_gpu_ddu.grid_info()["columnspan"]) == 2
    assert int(app.btn_winget.grid_info()["columnspan"]) == 2
    assert int(app.btn_admin.grid_info()["columnspan"]) == 2
    assert int(app.btn_settings.grid_info()["columnspan"]) == 1
    assert app._chat_scrollbar.cget("style") == "WinErr.Vertical.TScrollbar"
    assert app.lbl_footer.master.pack_info()["side"] == "bottom"
    assert app.entry.master.pack_info()["side"] == "bottom"


@pytest.mark.sanity
def test_gui_command_deck_hover_tooltips(gui_app):
    app, root, _ = gui_app
    btn_frame = app.btn_win_errors.master
    deck_buttons = [w for w in btn_frame.winfo_children() if isinstance(w, tk.Button)]
    assert len(deck_buttons) == 12
    for btn in deck_buttons:
        assert getattr(btn, "_crt_tooltip_text", ""), f"Tooltip mancante su {btn.cget('text')}"
        assert btn.bind("<Enter>")
        assert btn.bind("<Leave>")

    app._mostra_tooltip_crt(app.btn_settings, app.btn_settings._crt_tooltip_text)
    assert app._badge_tooltip_win is not None
    tip_lbl = app._badge_tooltip_win.winfo_children()[0]
    assert "Impostazioni" in tip_lbl.cget("text")

    app._nascondi_tooltip_badge()
    assert app._badge_tooltip_win is None


def test_gui_shutdown_stops_workers_and_safe_after(gui_app):
    app, win, _ = gui_app
    called = []
    assert app._safe_after(0, lambda: called.append("ok")) is not None
    win.update()
    assert called == ["ok"]
    app._cancella_timer_e_risorse()
    assert app._closing is True
    assert app._stop_event.is_set() is True
    assert app._icon_settings_gear is None
    assert app._safe_after(0, lambda: called.append("after_close")) is None
    with patch.object(app, "_closing", False), \
         patch.object(app.root, "winfo_exists", side_effect=tk.TclError("destroyed")):
        assert app._safe_after(0, lambda: called.append("err")) is None
    win.update()
    assert called == ["ok"]


@pytest.mark.sanity
def test_gui_disk_colors_per_individual_drive(gui_app):
    app, root, _ = gui_app
    items = [
        ("C", "C: 95.0% [!] (11GB liberi) R 0.0/W 0.0 MB/s", "#ff5252"),
        ("D", "D: 85.0% (30GB liberi) R 0.0/W 0.0 MB/s", "#ffb74d"),
        ("E", "E: 10.0% (800GB liberi) R 0.0/W 0.0 MB/s", "#ce93d8"),
    ]
    app._aggiorna_dischi_ui(items)
    root.update_idletasks()

    assert app.disk_labels["C"].cget("fg") == "#ff5252"
    assert app.disk_labels["D"].cget("fg") == "#ffb74d"
    assert app.disk_labels["E"].cget("fg") == "#ce93d8"

    # Aggiornamento in-place sugli stessi dischi
    items_updated = [
        ("C", "C: 94.0% [!] (12GB liberi)", "#ff5252"),
        ("D", "D: 70.0% (50GB liberi)", "#ce93d8"),
        ("E", "E: 11.0% (790GB liberi)", "#ce93d8"),
    ]
    app._aggiorna_dischi_ui(items_updated)
    assert app.disk_labels["D"].cget("fg") == "#ce93d8"


def test_gui_mode_toggle_and_clear_console(gui_app):
    app, root, _ = gui_app
    with patch("modules.tools.imposta_priorita_processo_corrente", return_value=True) as mock_prio:
        app._imposta_stato_modalita("gaming")
        assert "●" in app.btn_gaming.cget("text")
        assert app.btn_bilanciato.cget("text") == "Balance Mode"
        assert app._telemetry_interval == 2.5
        mock_prio.assert_called_with(True)

        app._imposta_stato_modalita("bilanciato")
        assert "●" in app.btn_bilanciato.cget("text")
        assert app.btn_gaming.cget("text") == "Gaming Mode"
        assert app._telemetry_interval == 1
        mock_prio.assert_called_with(False)

    app.aggiungi_testo("Tu", "messaggio di prova")
    assert "messaggio di prova" in app.chat_area.get("1.0", tk.END)
    app.pulisci_console()
    assert app.chat_area.get("1.0", tk.END).strip() == ""


def test_gui_carica_info_hw_and_chiama_gemini(gui_app):
    app, root, _ = gui_app
    mock_agent = MagicMock()
    mock_agent.errore_init = "offline"
    mock_agent.invia.side_effect = lambda txt, on_retry=None: (on_retry("Retry msg") if on_retry else None) or "OK AI"

    with patch("modules.tools.info_versioni_sistema", return_value={"windows": "Win11", "driver_gpu": "621.40"}), \
         patch("modules.tools.piano_energetico_attivo", return_value={"modalita": "bilanciato"}), \
         patch("modules.tools.info_banchi_ram", return_value={
             "banchi": [{"slot_breve": "ChA-0", "gb": 8, "frequenza_mhz": 2133, "voltaggio": "1.20V", "part_number": "CMK"}],
             "frequenza_mhz": 2133, "tipo": "DDR4", "modalita_canale": "Dual Channel", "totale_gb": 8
         }), \
         patch("modules.agent_win11.GeminiAgent", return_value=mock_agent), \
         patch("modules.installer.ha_task_lhm_da_bonificare", return_value=[]), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "sicuro": False}):
        app._carica_info_hw()
        root.update()

    assert "Win11" in app.lbl_footer.cget("text")
    assert "ChA-0" in app.lbl_ram_banchi.cget("text")
    assert "porta 8085" in app.chat_area.get("1.0", tk.END)

    # Verifica che all'avvio la Gaming Mode NON venga mai attivata in automatico e che LHM venga avviato silenziosamente se spento
    app.btn_gaming.config(text="Gaming Mode", bg="#2d2d30")
    with patch("modules.tools.info_versioni_sistema", return_value={"windows": "Win11", "driver_gpu": "621.40"}), \
         patch("modules.tools.piano_energetico_attivo", return_value={"modalita": "gaming"}), \
         patch("modules.tools.info_banchi_ram", return_value={"banchi": [], "frequenza_mhz": 0, "tipo": "RAM", "modalita_canale": "", "totale_gb": 0}), \
         patch("modules.agent_win11.GeminiAgent", return_value=mock_agent), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": False, "sicuro": False}), \
         patch("modules.installer.ha_task_lhm_da_bonificare", return_value=[]), \
         patch("modules.installer._lhm_processo_attivo", return_value=False), \
         patch("modules.installer.avvia_libre_hardware_monitor", return_value=(True, "ok")) as mock_lhm_start:
        app._carica_info_hw()
        root.update()
    assert app.btn_gaming.cget("text") == "Gaming Mode"
    mock_lhm_start.assert_called_once()
    assert mock_lhm_start.call_args.kwargs.get("silenzioso") is True
    assert "●" not in app.btn_gaming.cget("text")

    app._chiama_gemini("domanda")
    root.update()
    assert "OK AI" in app.chat_area.get("1.0", tk.END)


def test_gui_loop_telemetria_single_tick(gui_app):
    from types import SimpleNamespace
    app, root, _ = gui_app
    app.ram_info_hw = {"frequenza_mhz": 2133, "tipo": "DDR4", "modalita_canale": "Dual Channel"}

    wait_calls = {"n": 0}
    def fake_wait(timeout=None):
        wait_calls["n"] += 1
        if wait_calls["n"] > 1:
            raise KeyboardInterrupt()
        return False

    io_disk = {"PhysicalDrive0": SimpleNamespace(read_bytes=1024 * 1024, write_bytes=2 * 1024 * 1024)}
    io_net = {"Ethernet": SimpleNamespace(bytes_recv=100_000, bytes_sent=50_000)}
    fake_ram = SimpleNamespace(used=8 * 1024**3, total=24 * 1024**3, percent=33.3)
    fake_disk = SimpleNamespace(free=50 * 1024**3, percent=92.0)

    fake_info_dischi = {
        "C": {"drive": "PhysicalDrive0", "modello": "Samsung SSD 850 EVO 250GB", "tipo": "SSD", "bus": "SATA", "health_win": "Healthy"}
    }
    fake_lhm_ok = {
        "temperatura_c": "40 °C", "potenza_w": "20 W", "ventole_rpm": ["F1: 1500 RPM"],
        "dischi_lhm": {"samsung ssd 850 evo 250gb": {"temp_num": 41, "temperatura_c": "41°C", "life_percent": 89}},
    }

    with patch.object(app._telemetry_wake, "wait", side_effect=fake_wait), \
         patch("modules.tools.elenca_lettere_dischi", return_value=["C"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=fake_info_dischi), \
         patch("modules.tools.mappa_dischi_fisici", return_value={"C": "PhysicalDrive0"}), \
         patch("psutil.disk_io_counters", return_value=io_disk), \
         patch("psutil.net_io_counters", return_value=io_net), \
         patch("psutil.disk_usage", return_value=fake_disk), \
         patch("psutil.cpu_percent", return_value=22.0), \
         patch("psutil.virtual_memory", return_value=fake_ram), \
         patch("modules.tools.leggi_sensori_lhm", return_value=fake_lhm_ok), \
         patch("modules.tools.monitora_gpu", return_value={
             "gpu": "NVIDIA GeForce RTX 3070", "utilizzo_percent": "10%", "temperatura_c": "42°C",
             "temperatura_num": 42, "vram_usata_mb": "800", "vram_totale_mb": "8192",
             "consumo_watt": "28 W", "ventola_percent": "0%", "clock_mhz": "210 MHz"
         }), \
         patch("modules.tools.info_rete_attiva", return_value={"nome": "Ethernet", "ip": "192.168.1.2", "link_mbps": 1000}), \
         patch("modules.tools.misura_ping", return_value={"stato": "12 ms"}), \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming: OK", "colore": "#81c784"}):
        with pytest.raises(KeyboardInterrupt):
            app._loop_telemetria()
        root.update()

    assert "CPU:" in app.lbl_cpu.cget("text")
    assert "22.0%" in app.lbl_cpu.cget("text")
    assert "RTX 3070" in app.lbl_gpu.cget("text")
    assert "Ping: 12 ms" in app.lbl_net.cget("text")
    assert "PSU:" in app.lbl_psu.cget("text")
    assert "Picco:" in app.lbl_psu.cget("text")
    assert "41°C" in app.disk_labels["C"].cget("text")
    assert "Good 89%" in app.disk_labels["C"].cget("text")
    assert app.disk_labels["C"].cget("fg") == "#ff5252"

    # Verifica che il ping resti attivo anche in Gaming Mode (intervallo 2.5s)
    wait_calls["n"] = 0
    app._telemetry_interval = 2.5
    with patch.object(app._telemetry_wake, "wait", side_effect=fake_wait), \
         patch("modules.tools.elenca_lettere_dischi", return_value=["C"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=fake_info_dischi), \
         patch("modules.tools.mappa_dischi_fisici", return_value={"C": "PhysicalDrive0"}), \
         patch("psutil.disk_io_counters", return_value=io_disk), \
         patch("psutil.net_io_counters", return_value=io_net), \
         patch("psutil.disk_usage", return_value=fake_disk), \
         patch("psutil.cpu_percent", return_value=22.0), \
         patch("psutil.virtual_memory", return_value=fake_ram), \
         patch("modules.tools.leggi_sensori_lhm", return_value={"temperatura_c": "40 °C", "potenza_w": "20 W", "ventole_rpm": [], "dischi_lhm": {}}), \
         patch("modules.tools.monitora_gpu", return_value={"errore": "N/D"}), \
         patch("modules.tools.info_rete_attiva", return_value={"nome": "Ethernet", "ip": "192.168.1.2", "link_mbps": 1000}), \
         patch("modules.tools.misura_ping", return_value={"stato": "15 ms"}) as mock_ping, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming: OK", "colore": "#81c784"}):
        with pytest.raises(KeyboardInterrupt):
            app._loop_telemetria()
        root.update()
    mock_ping.assert_called_once()
    assert "Ping: 15 ms" in app.lbl_net.cget("text")


def test_gui_local_actions_and_chat_flow(gui_app):
    app, root, _ = gui_app

    with patch("modules.tools.analizza_sistema", return_value={
        "cpu_percent": 18.5, "ram_usata_gb": 8.0, "ram_totale_gb": 24.0, "ram_percent": 33.3,
        "top_processi_cpu": [{"name": "a.exe", "pid": 1, "cpu_percent": 10.0, "ram_mb": 50.0, "parent": "explorer.exe (500)"}],
        "top_processi_ram": [{"name": "b.exe", "pid": 2, "ram_mb": 200.0, "cpu_percent": 2.0, "parent": "services.exe (400)"}],
        "top_app_ram": [{"name": "b.exe", "istanze": 3, "ram_mb": 450.0, "cpu_percent": 4.5}],
    }):
        app.azione_stato_locale()
        root.update()
        txt_proc = app.chat_area.get("1.0", tk.END)
        assert "processi RAM" in txt_proc
        assert "explorer.exe (500)" in txt_proc
        assert "Totale aggregato per applicazione" in txt_proc

    with patch("modules.tools.monitora_archiviazione", return_value=[{"unita": "C:\\", "usati_gb": 200, "totali_gb": 220, "percent": 91.0, "liberi_gb": 20}]), \
         patch("modules.tools.stato_salute_dischi", return_value={"C": {"modello": "Samsung 850 EVO", "tipo": "SSD", "bus": "SATA", "etichetta": "Good 89%", "temperatura_c": "41°C", "power_on_hours": 29000, "data_written_gb": 44870.0}}), \
         patch("modules.tools.analizza_spazio_disco", return_value={"cartelle_analizzate": [{"cartella": "Temp", "mb": 50.0, "percorso": "C:\\Temp"}]}), \
         patch("modules.tools.analizza_cache_pulibili_c", return_value={"totale_mb": 5.0, "cartelle": [{"id": "dx_shader", "nome": "DirectX Shader Cache", "mb": 5.0, "percorso": "%USERPROFILE%\\D3DSCache"}]}), \
         patch("modules.tools.analizza_storage_avanzato", return_value={"totale_mb": 0.0, "totale_sistema_mb": 0.0, "totale_dev_mb": 0.0, "cartelle": [], "winsxs_disponibile": True}), \
         patch("modules.tools.stato_ibernazione", return_value={"abilitata": False, "hiberfil_presente": False, "hiberfil_gb": 0.0}):
        app.azione_dischi_locale()
        root.update()
        txt_disk = app.chat_area.get("1.0", tk.END)
        assert "SPAZIO CRITICO" in txt_disk
        assert "Good 89%" in txt_disk
        assert "41°C" in txt_disk

    with patch("config.settings.GAMING_INCLUDE_SERVICES", True), \
         patch("config.settings.GAMING_INCLUDE_NET_TUNING", True), \
         patch("config.settings.GAMING_INCLUDE_WIN_TUNING", True), \
         patch("config.settings.GAMING_INCLUDE_DEFENDER_CAP", False), \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming: FPS Cap 72 ●", "colore": "#81c784"}), \
         patch("modules.tools.attiva_modalita_prestazioni", return_value="Perf OK"), \
         patch("modules.tools.pulisci_file_temporanei", return_value="Temp OK"), \
         patch("modules.tools.diagnostica_pre_partita", return_value={
             "ok": True, "avvisi": [], "testo": "Check-up OK", "consiglia_dldsr": None,
             "dldsr_attivo": True, "risoluzioni_dldsr": ["3413x1440"],
             "vbs_hvci_attivo": False, "hdd_rilevati": ["D"], "launcher_opzionali_attivi": [],
         }), \
         patch("modules.tools.servizi_gaming_attivi", return_value=["WSearch"]), \
         patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True}), \
         patch("modules.tools.stato_defender_scan_tuning", return_value={"attivo": False}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.esegui_batch_uac_gaming", return_value={"eseguito": True, "messaggio": "Batch UAC (User Account Control) confermato (1 solo prompt): Servizi in pausa OK | HAGS abilitato OK ●."}) as mock_batch:
        app.azione_gaming_locale()
        root.update()
        txt = app.chat_area.get("1.0", tk.END)
        assert "Perf OK" in txt
        assert "Check-up OK" in txt
        assert "Servizi in pausa OK" in txt
        assert "HAGS abilitato OK" in txt
        mock_batch.assert_called_once_with(
            servizi=["WSearch"], abilita_hags_flag=True, pulisci_standby=False, ottimizza_rete=True
        )
        assert "DLDSR: ATTIVO ●" in txt
        assert "PhysX NVIDIA: GPU dedicata ●" in txt
        assert "Isolamento core): OFF ●" in txt
        assert "FPS Cap 72 ●" in app.lbl_gaming_status.cget("text")

    # Feedback esplicito su scelta 'No' per Servizi, HAGS, DLDSR, PhysX e VBS/Core Isolation
    with patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming: FPS Cap 72 ● | DLDSR: OFF ○", "colore": "#ffb74d"}), \
         patch("modules.tools.attiva_modalita_prestazioni", return_value="Perf OK"), \
         patch("modules.tools.pulisci_file_temporanei", return_value="Temp OK"), \
         patch("modules.tools.diagnostica_pre_partita", return_value={
             "ok": False, "avvisi": ["DLDSR", "VBS"], "testo": "Check-up WARN",
             "consiglia_dldsr": {"nativa": "2560x1080", "res_178": "3413x1440", "res_225": "3840x1620"},
             "dldsr_attivo": False, "risoluzioni_dldsr": [],
             "vbs_hvci_attivo": True, "hdd_rilevati": [], "launcher_opzionali_attivi": [],
         }), \
         patch("modules.tools.servizi_gaming_attivi", return_value=["WSearch"]), \
         patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("modules.tools._leggi_physx_auto", return_value=True), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=False):
        app.azione_gaming_locale()
        root.update()
        txt_no = app.chat_area.get("1.0", tk.END)
        assert "Servizi background lasciati attivi" in txt_no
        assert "HAGS lasciato disattivo" in txt_no
        assert "DLDSR lasciato disattivo" in txt_no
        assert "PhysX NVIDIA lasciato su 'Selezione automatica'" in txt_no
        assert "Isolamento core) lasciato attivo" in txt_no

    with patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming: FPS Cap OFF ○", "colore": "#9e9e9e"}), \
         patch("modules.tools.ripristina_modalita_bilanciata", return_value="Bil OK"), \
         patch("modules.tools.ha_servizi_gaming_in_pausa", return_value=True), \
         patch("modules.tools.ha_ottimizzazione_rete_attiva", return_value=False), \
         patch("modules.tools.ha_win_gaming_tuning_attivo", return_value=False), \
         patch("modules.tools.ha_defender_scan_tuning_attivo", return_value=False), \
         patch("modules.tools.riavvia_servizi_gaming", return_value="Servizi riavviati OK"):
        app.azione_bilanciato_locale()
        root.update()
        txt = app.chat_area.get("1.0", tk.END)
        assert "Bil OK" in txt
        assert "Servizi riavviati OK" in txt
        assert "FPS Cap OFF ○" in app.lbl_gaming_status.cget("text")

    with patch("modules.tools.elenca_app_avvio", return_value={"utente_corrente": {"App1": "x"}, "sistema": {}}):
        app.azione_avvio_locale()
        root.update()
        assert "App1" in app.chat_area.get("1.0", tk.END)

    with patch("modules.tools.info_banchi_ram", return_value={
        "totale_gb": 16, "tipo": "DDR4", "frequenza_mhz": 3200, "modalita_canale": "Dual Channel",
        "banchi": [{"slot": "ChA-0", "bank": "B0", "gb": 8, "tipo": "DDR4", "frequenza_mhz": 3200, "voltaggio": "1.20V", "part_number": "XYZ"}]
    }), \
         patch("modules.tools.leggi_info_bios", return_value={"produttore": "AMI", "versione": "1.0", "data_rilascio": "01/01/2025", "scheda_madre": "ASUS B550", "eta_anni": 1.0, "bios_datato": False}), \
         patch("modules.tools.scansiona_errori_gestione_dispositivi", return_value=[]):
        app.azione_ram_locale()
        root.update()
        assert "3200 MHz" in app.chat_area.get("1.0", tk.END)

    # Chat send: empty ignored
    app.invia_messaggio()
    assert str(app.send_btn.cget("state")) == "normal"

    # Chat send: valid message disables send_btn and _mostra_risposta re-enables it
    app.entry.insert(0, "ciao agent")
    with patch("threading.Thread"):
        app.invia_messaggio()
    assert str(app.send_btn.cget("state")) == "disabled"
    app._mostra_risposta("Risposta test")
    assert str(app.send_btn.cget("state")) == "normal"
    assert "Risposta test" in app.chat_area.get("1.0", tk.END)


def test_gui_chiedi_conferma_utente(gui_app):
    app, _, _ = gui_app
    with patch("modules.agent_win11.messagebox.askyesno", return_value=True) as m_yes:
        assert app._chiedi_conferma_utente("Confermi?") is True
        m_yes.assert_called_once()
    with patch("modules.agent_win11.messagebox.askyesno", return_value=False):
        assert app._chiedi_conferma_utente("Confermi?") is False


def test_gui_gaming_badges_grid_layout(gui_app):
    app, root, _ = gui_app
    badges = [
        {"id": "fps", "testo": "FPS Cap 72 ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "timer", "testo": "Timer: 0.50ms ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "standby", "testo": "Standby: 420 MB ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "svc", "testo": "Servizi BG: Pausa (3/3) ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "hags", "testo": "HAGS: ON ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "dldsr", "testo": "DLDSR: ON (3413x1440) ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "physx", "testo": "PhysX: GPU ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "vbs", "testo": "VBS/CoreIso: OFF ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
        {"id": "lhm", "testo": "LHM Lock: ON ●", "attivo": True, "fg": "#81c784", "bg": "#1a2b1d"},
    ]
    app._aggiorna_stato_gaming_ui("Gaming: OK", "#81c784", badges)
    root.update_idletasks()
    assert len(app.gaming_badges) == 9
    assert app.gaming_badges["timer"].cget("text") == "Timer: 0.50ms ●"
    assert app.gaming_badges["standby"].cget("fg") == "#81c784"
    assert app.gaming_badges["lhm"].cget("text") == "LHM Lock: ON ●"
    assert app.gaming_badges["fps"].cget("cursor") == "hand2"
    # Verifica che la griglia uniforme 3x3 rientri comodamente nella larghezza minima finestra (820px)
    assert app.gaming_grid_frame.winfo_reqwidth() <= 820
    # Verifica che tutte le 3 colonne abbiano uniform width configurata
    for col in range(3):
        cfg_col = app.gaming_grid_frame.columnconfigure(col)
        assert cfg_col["uniform"] == "gaming_badge"
        assert cfg_col["weight"] == 1

    # Verifica hover tooltip e cambio colore
    app._on_gaming_badge_enter("fps", app.gaming_badges["fps"])
    assert app._badge_tooltip_win is not None
    assert app.gaming_badges["fps"].cget("bg") == "#243d28"
    app._on_gaming_badge_leave("fps", app.gaming_badges["fps"])
    assert app._badge_tooltip_win is None
    assert app.gaming_badges["fps"].cget("bg") == "#1a2b1d"


def test_gui_gaming_badges_click_toggles(gui_app):
    app, root, _ = gui_app

    fake_status = {
        "testo_barra": "Gaming: OK",
        "colore": "#81c784",
        "badges": [
            {"id": "fps", "testo": "FPS Cap OFF ○", "attivo": False, "fg": "#9e9e9e", "bg": "#202020", "tooltip": "FPS info"},
        ],
        "servizi_in_pausa": [],
        "servizi_attivi": ["WSearch"],
    }

    # FPS Cap ON -> OFF e OFF -> ON
    with patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, 72)), \
         patch("modules.tools.disattiva_fps_cap_gaming", return_value={"eseguito": True, "messaggio": "FPS Cap disattivato ○."}) as mock_off, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("fps")
        root.update()
        mock_off.assert_called_once()
        assert "FPS Cap disattivato" in app.chat_area.get("1.0", tk.END)

    with patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, None)), \
         patch("modules.tools.applica_fps_cap_gaming", return_value={"applicato": True, "messaggio": "Limite FPS 72 OK"}) as mock_on, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("fps")
        root.update()
        mock_on.assert_called_once()

    # Timer toggle OFF -> ON e ON -> OFF
    with patch("modules.tools._TIMER_RES_ACTIVE", False), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"attivo": True, "messaggio": "Timer 0.50ms ON"}) as mock_t, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("timer")
        root.update()
        mock_t.assert_called_once_with(True)

    with patch("modules.tools._TIMER_RES_ACTIVE", True), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"attivo": False, "messaggio": "Timer OFF"}) as mock_t2, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("timer")
        root.update()
        mock_t2.assert_called_once_with(False)

    # Standby click (Admin e non-Admin)
    with patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools.pulisci_standby_list_ram", return_value={"eseguito": True, "messaggio": "Standby svuotata"}) as mock_sb, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("standby")
        root.update()
        mock_sb.assert_called_once_with(consenti_uac=False)

    # Servizi BG pausa e riavvio
    with patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.pausa_servizi_gaming", return_value="Servizi in pausa") as mock_pausa:
        app._toggle_gaming_badge("svc")
        root.update()
        mock_pausa.assert_called_once_with(["WSearch"])

    fake_status_paused = dict(fake_status, servizi_attivi=[], servizi_in_pausa=["WSearch"])
    with patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status_paused), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.riavvia_servizi_gaming", return_value="Servizi riavviati") as mock_riav:
        app._toggle_gaming_badge("svc")
        root.update()
        mock_riav.assert_called_once_with(["WSearch"])

    # HAGS ON -> OFF e OFF -> ON
    with patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.disabilita_hags", return_value="HAGS disabilitato") as mock_h_off, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("hags")
        root.update()
        mock_h_off.assert_called_once()

    with patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.abilita_hags", return_value="HAGS abilitato") as mock_h_on, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("hags")
        root.update()
        mock_h_on.assert_called_once()

    # DLDSR, PhysX, VBS aprono i rispettivi pannelli di controllo
    with patch("modules.tools.apri_pannello_nvidia", return_value=True) as mock_nv, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("dldsr")
        app._toggle_gaming_badge("physx")
        root.update()
        assert mock_nv.call_count == 2

    with patch("modules.tools.apri_isolamento_core_windows", return_value=True) as mock_vbs, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("vbs")
        root.update()
        mock_vbs.assert_called_once()

    # LHM Lock toggle OFF -> ON e ON -> OFF
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": False}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.blocca_lhm_da_lan", return_value="Regola LHM creata OK") as mock_lhm_on, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("lhm")
        root.update()
        mock_lhm_on.assert_called_once()
        assert "Regola LHM creata OK" in app.chat_area.get("1.0", tk.END)

    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": True}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.sblocca_lhm_da_lan", return_value="Regola LHM rimossa OK") as mock_lhm_off, \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value=fake_status):
        app._toggle_gaming_badge("lhm")
        root.update()
        mock_lhm_off.assert_called_once()
        assert "Regola LHM rimossa OK" in app.chat_area.get("1.0", tk.END)


def test_gui_minimized_pauses_and_resumes_telemetry(gui_app):
    app, root, _ = gui_app
    with patch.object(root, "state", return_value="iconic"):
        app._on_window_state_change()
    assert app._window_minimized is True

    app._telemetry_wake.clear()
    with patch.object(root, "state", return_value="normal"):
        app._on_window_state_change()
    assert app._window_minimized is False
    assert app._telemetry_wake.is_set() is True


def test_settings_salvataggio_e_dast(tmp_path, monkeypatch):
    from config import settings as cfg

    env_file = tmp_path / ".env"
    env_file.write_text("# commento\nOTHER_VAR=1\n", encoding="utf-8")
    user_json = tmp_path / "user_settings.json"

    # DAST: newline injection e chiavi malformate bloccate
    ok_bad1, _ = cfg.salva_gemini_api_key("AIzaValidKey1234\nEVIL=1", env_path=str(env_file))
    assert ok_bad1 is False
    ok_bad2, _ = cfg.salva_gemini_api_key("short", env_path=str(env_file))
    assert ok_bad2 is False
    ok_bad3, _ = cfg.salva_gemini_api_key("   ", env_path=str(env_file))
    assert ok_bad3 is False

    # Salvataggio API key valida + mascheramento
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert cfg.stato_gemini_api_key()["configurata"] is False

    ok_k, _ = cfg.salva_gemini_api_key("AIzaTestKey1234567890", env_path=str(env_file))
    assert ok_k is True
    assert "GEMINI_API_KEY=AIzaTestKey1234567890" in env_file.read_text(encoding="utf-8")
    assert "OTHER_VAR=1" in env_file.read_text(encoding="utf-8")
    stato = cfg.stato_gemini_api_key()
    assert stato["configurata"] is True
    assert stato["mascherata"] == "AIza••••7890"

    # Validazione soglie errate (warn >= crit, fuori range, modello invalido)
    ok_s1, _, _ = cfg.valida_e_normalizza_settings({"CPU_WARN": 90, "CPU_CRIT": 80})
    assert ok_s1 is False
    ok_s2, _, _ = cfg.valida_e_normalizza_settings({"GEMINI_MODEL": "bad model; rm -rf"})
    assert ok_s2 is False
    ok_s3, _, _ = cfg.valida_e_normalizza_settings({"RAM_CRIT": 150})
    assert ok_s3 is False

    # Salvataggio e ricaricamento valido (ripristinando i valori in memoria dopo il test)
    orig_cpu_warn = cfg.CPU_WARN
    try:
        ok_save, _ = cfg.salva_user_settings({"CPU_WARN": 68, "CPU_CRIT": 88}, path=str(user_json))
        assert ok_save is True
        assert cfg.CPU_WARN == 68
        assert user_json.is_file()
        loaded = cfg.carica_user_settings(path=str(user_json))
        assert loaded["CPU_WARN"] == 68
    finally:
        cfg.applica_settings_in_memoria({"CPU_WARN": orig_cpu_warn, "CPU_CRIT": 85})


def test_gui_settings_dialog_flusso_completo(gui_app, tmp_path):
    from config import settings as cfg

    app, root, _ = gui_app
    dlg = app.apri_settings()
    dlg.withdraw()
    dlg.update_idletasks()

    # Toggle occhio API Key (mostra/nascondi)
    assert dlg.entry_api_key.cget("show") == "•"
    assert dlg.btn_toggle_key.cget("text") == "👁"
    dlg._toggle_api_key()
    assert dlg.entry_api_key.cget("show") == ""
    assert dlg.btn_toggle_key.cget("bg") == "#007acc"
    dlg._toggle_api_key()
    assert dlg.entry_api_key.cget("show") == "•"
    assert dlg.btn_toggle_key.cget("bg") == "#3a3a3d"

    # Link cliccabile Google AI Studio
    assert dlg.lbl_api_link.cget("cursor") == "hand2"
    with patch("webbrowser.open_new_tab") as mock_open:
        dlg._apri_aistudio()
        mock_open.assert_called_once_with("https://aistudio.google.com/apikey")

    # Reset default
    dlg.entries["CPU_WARN"].delete(0, tk.END)
    dlg.entries["CPU_WARN"].insert(0, "77")
    dlg.ripristina_default()
    assert dlg.entries["CPU_WARN"].get() == str(cfg.USER_SETTINGS_SCHEMA["CPU_WARN"]["default"])

    # Validazione errore in UI (non chiude il dialog)
    dlg.entries["CPU_WARN"].delete(0, tk.END)
    dlg.entries["CPU_WARN"].insert(0, "99")
    dlg.salva()
    assert dlg.winfo_exists()
    assert "CPU_WARN" in dlg.lbl_errore.cget("text")

    # Salvataggio valido con nuova GEMINI_API_KEY e reload Agent
    dlg.ripristina_default()
    dlg.entry_api_key.insert(0, "AIzaGuiTestKey999999")
    with (
        patch.object(cfg, "salva_user_settings", return_value=(True, "ok")) as mock_s,
        patch.object(cfg, "salva_gemini_api_key", return_value=(True, "ok")) as mock_k,
        patch("threading.Thread") as mock_th,
    ):
        dlg.salva()
        mock_s.assert_called_once()
        mock_k.assert_called_once_with("AIzaGuiTestKey999999")
        mock_th.assert_called_once()
    assert not dlg.winfo_exists()
    assert "GEMINI_API_KEY aggiornata" in app.chat_area.get("1.0", tk.END)


def test_colori_telemetria_temperature_e_ping():
    from modules.agent_win11 import (
        _estrai_numero_float,
        _colore_cpu_telemetria,
        _colore_ping_telemetria,
    )

    assert _estrai_numero_float("38,5 °C") == 38.5
    assert _estrai_numero_float("72.0 °C") == 72.0
    assert _estrai_numero_float("<1 ms") == 1.0
    assert _estrai_numero_float(105) == 105.0
    assert _estrai_numero_float(None) is None
    assert _estrai_numero_float("N/D") is None

    # CPU: colore guidato anche dalla temperatura (°C) oltre che dal carico (%)
    assert _colore_cpu_telemetria(20.0, 45.0) == "#81c784"
    assert _colore_cpu_telemetria(20.0, 72.0) == "#ffb74d"
    assert _colore_cpu_telemetria(20.0, 92.0) == "#ff5252"

    # Ping: > 100ms arancione, >= 150ms o Timeout rosso, <= 100ms ciano
    assert _colore_ping_telemetria(41, "41 ms") == "#4db6ac"
    assert _colore_ping_telemetria(100, "100 ms") == "#4db6ac"
    assert _colore_ping_telemetria(101, "101 ms") == "#ffb74d"
    assert _colore_ping_telemetria(150, "150 ms") == "#ff5252"
    assert _colore_ping_telemetria(None, "Timeout") == "#ff5252"


def test_rich_telemetry_row_colorazione_granulare(gui_app):
    app, root, _ = gui_app
    app.lbl_cpu.set_segments([
        ("CPU: 25.0%", "#81c784"),
        (" | ", "#81c784"),
        ("92,0 °C", "#ff5252"),
        (" | 45 W", "#81c784"),
    ], summary_fg="#ff5252")
    root.update_idletasks()
    assert app.lbl_cpu.cget("text") == "CPU: 25.0% | 92,0 °C | 45 W"
    assert app.lbl_cpu.cget("fg") == "#ff5252"
    # Verifica che SOLO il segmento temperatura sia rosso mentre CPU % resta verde
    assert app.lbl_cpu._labels[0].cget("fg") == "#81c784"
    assert app.lbl_cpu._labels[2].cget("fg") == "#ff5252"


def test_system_tray_dispatch_e_avvio_minimizzato(gui_app):
    from modules.tray import WindowsTrayIcon, CMD_SHOW, CMD_GAMING, CMD_BALANCE, CMD_EXIT

    app, root, _ = gui_app
    called = []
    tray = WindowsTrayIcon(
        on_show=lambda: called.append("show"),
        on_gaming=lambda: called.append("gaming"),
        on_balance=lambda: called.append("balance"),
        on_exit=lambda: called.append("exit"),
    )
    tray._dispatch_command(CMD_SHOW)
    tray._dispatch_command(CMD_GAMING)
    tray._dispatch_command(CMD_BALANCE)
    tray._dispatch_command(CMD_EXIT)
    assert called == ["show", "gaming", "balance", "exit"]

    # Nascondi e mostra da tray
    app.nascondi_in_tray()
    assert app._window_minimized is True
    app.mostra_da_tray()
    assert app._window_minimized is False
    # Chiusura con tray attiva minimizza invece di distruggere
    fake_tray = MagicMock()
    fake_tray.active = True
    app.tray = fake_tray
    app._su_chiusura_finestra()
    assert app._window_minimized is True

    # Test stop e context menu Win32 mockato su WindowsTrayIcon
    tray._hwnd = 12345
    tray._running = True
    assert tray.active is True
    with patch("ctypes.windll.user32") as mock_u32, patch("ctypes.windll.shell32") as mock_sh32:
        mock_u32.CreatePopupMenu.return_value = 99
        mock_u32.TrackPopupMenu.return_value = CMD_GAMING
        tray._show_context_menu(12345)
        assert called[-1] == "gaming"
        tray.stop()
        mock_sh32.Shell_NotifyIconW.assert_called_once()
        assert tray.active is False


def test_esci_applicazione_chiude_lhm_ma_minimize_in_tray_no(gui_app):
    app, root, _ = gui_app

    # Minimizzare in tray tramite X NON deve chiudere LHM
    fake_tray = MagicMock()
    fake_tray.active = True
    app.tray = fake_tray
    with patch("modules.installer.chiudi_libre_hardware_monitor", return_value=(True, "ok")) as mock_close:
        app._su_chiusura_finestra()
    mock_close.assert_not_called()

    # Chiusura definitiva (esci_applicazione) DEVE chiudere LHM e fermare la tray
    with (
        patch("modules.installer.chiudi_libre_hardware_monitor", return_value=(True, "ok")) as mock_close,
        patch.object(root, "destroy") as mock_destroy,
    ):
        app.esci_applicazione()
    fake_tray.stop.assert_called_once()
    mock_close.assert_called_once_with(silenzioso=False)
    mock_destroy.assert_called_once()


def test_windows_tray_icon_run_loop_e_start():
    from modules.tray import WindowsTrayIcon

    tray = WindowsTrayIcon(tooltip="Test Tray")
    with patch("modules.tray.sys.platform", "linux"):
        assert tray.start() is False
        tray.stop()

    with (
        patch("ctypes.windll.user32") as mock_u32,
        patch("ctypes.windll.kernel32") as mock_k32,
        patch("ctypes.windll.shell32") as mock_sh32,
    ):
        mock_k32.GetModuleHandleW.return_value = 1
        mock_u32.CreateWindowExW.return_value = 1234
        mock_u32.LoadIconW.return_value = 56
        mock_sh32.Shell_NotifyIconW.return_value = 1
        mock_u32.GetMessageW.return_value = 0

        tray._run_loop()
        assert mock_u32.RegisterClassW.called
        assert mock_u32.CreateWindowExW.called
        assert mock_sh32.Shell_NotifyIconW.call_count >= 2
        assert tray.active is False

        # Caso CreateWindowExW fallisce (hwnd == 0)
        mock_u32.CreateWindowExW.return_value = 0
        tray._run_loop()
        assert tray.active is False


def test_badge_net_tuning_toggle(gui_app):
    app, root, _ = gui_app

    # Attivazione dal badge net (confermata)
    with patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.attiva_ottimizzazione_rete", return_value="Net Tuning attivato ●.") as mock_on, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("net")
    mock_on.assert_called_once()

    # Ripristino dal badge net (confermato)
    with patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.ripristina_ottimizzazione_rete", return_value="Net Tuning ripristinato ○.") as mock_off, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("net")
    mock_off.assert_called_once()

    # Annullamento utente -> nessuna azione UAC
    with patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=False), \
         patch("modules.tools.attiva_ottimizzazione_rete") as mock_no, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("net")
    mock_no.assert_not_called()


def test_badge_win_gaming_toggle_e_streaming_chat(gui_app):
    app, root, _ = gui_app

    # Attivazione Win Gaming dal badge
    with patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": False, "mpo_disabilitato": False, "msi_riepilogo": "GPU MSI: 1/1"}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.attiva_win_gaming_tuning", return_value="Win Gaming attivato ●.") as mock_on, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("win_gaming")
    mock_on.assert_called_once()

    # Ripristino Win Gaming dal badge
    with patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True, "mpo_disabilitato": False, "msi_riepilogo": "GPU MSI: 1/1"}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.ripristina_win_gaming_tuning", return_value="Win Gaming ripristinato ○.") as mock_off, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("win_gaming")
    mock_off.assert_called_once()

    # Helper streaming chat
    app.pulisci_console()
    app._inizia_risposta_stream("Ciao ")
    app._accoda_chunk_stream("streaming!")
    app._termina_risposta_stream()
    assert "Agent: Ciao streaming!" in app.chat_area.get("1.0", tk.END)
    assert str(app.send_btn.cget("state")) == "normal"


def test_badge_ports_toggle(gui_app):
    app, _root, _ = gui_app
    scan_attive = {
        "ok": True,
        "sicuri_attivi": [{"instance_id": r"ACPI\PNP0501\0", "nome": "COM1", "categoria": "Porta seriale COM"}],
        "disabilitati_gestiti": [],
        "testo": "Scansione OK: COM1 attivo",
    }
    with patch("modules.tools.scansiona_porte_inutilizzate", return_value=scan_attive), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.disabilita_porte_inutilizzate", return_value="Porte disabilitate ●.") as m_dis, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("ports")
    m_dis.assert_called_once()

    # Annullamento su target attivi
    with patch("modules.tools.scansiona_porte_inutilizzate", return_value=scan_attive), \
         patch.object(app, "_chiedi_conferma_utente", return_value=False), \
         patch("modules.tools.disabilita_porte_inutilizzate") as m_dis_no, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("ports")
    m_dis_no.assert_not_called()

    # Ripristino da badge quando esistono solo disabilitati_gestiti
    scan_gestiti = {
        "ok": True,
        "sicuri_attivi": [],
        "disabilitati_gestiti": [{"instance_id": r"ACPI\PNP0501\0", "nome": "COM1"}],
        "testo": "Scansione OK: 1 gestito",
    }
    with patch("modules.tools.scansiona_porte_inutilizzate", return_value=scan_gestiti), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.tools.ripristina_porte_inutilizzate", return_value="Porte ripristinate ○.") as m_res, \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        app._toggle_gaming_badge("ports")
    m_res.assert_called_once()

    # Nessun target attivo né gestito
    scan_pulito = {"ok": True, "sicuri_attivi": [], "disabilitati_gestiti": [], "testo": "Pulito"}
    with patch("modules.tools.scansiona_porte_inutilizzate", return_value=scan_pulito), \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        msg_idle, uac_idle = app._toggle_badge_ports(True)
    assert "nessuna porta" in msg_idle.lower()
    assert uac_idle is False


def test_gui_admin_zero_uac_e_bonifica_lhm(gui_app):
    app, root, _ = gui_app

    # 1. Gaming Mode da Admin -> applica Servizi BG e Net Tuning senza popup di conferma
    with patch("config.settings.GAMING_INCLUDE_SERVICES", True), \
         patch("config.settings.GAMING_INCLUDE_NET_TUNING", True), \
         patch("config.settings.GAMING_INCLUDE_WIN_TUNING", True), \
         patch("config.settings.GAMING_INCLUDE_DEFENDER_CAP", False), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming OK", "colore": "#81c784"}), \
         patch("modules.tools.attiva_modalita_prestazioni", return_value="Perf OK"), \
         patch("modules.tools.pulisci_file_temporanei", return_value="Temp OK"), \
         patch("modules.tools.riduci_working_set_background", return_value={"messaggio": ""}), \
         patch("modules.tools.diagnostica_pre_partita", return_value={
             "ok": True, "avvisi": [], "testo": "Check-up OK", "consiglia_dldsr": None,
             "dldsr_attivo": True, "risoluzioni_dldsr": ["3413x1440"],
             "vbs_hvci_attivo": False, "hdd_rilevati": [], "launcher_opzionali_attivi": [],
             "standby_alta": False,
         }), \
         patch("modules.tools.servizi_gaming_attivi", return_value=["WSearch"]), \
         patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True}), \
         patch("modules.tools.stato_defender_scan_tuning", return_value={"attivo": False}), \
         patch.object(app, "_chiedi_conferma_utente") as mock_ask, \
         patch("modules.tools.esegui_batch_uac_gaming", return_value={"eseguito": True, "messaggio": "Batch Admin OK"}) as mock_batch:
        app.azione_gaming_locale()
        root.update()
    mock_ask.assert_not_called()
    mock_batch.assert_called_once_with(
        servizi=["WSearch"], abilita_hags_flag=False, pulisci_standby=False, ottimizza_rete=True
    )

    # 2. Balance Mode con sia servizi che Net Tuning -> usa batch unico di ripristino
    with patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Balance", "colore": "#9e9e9e"}), \
         patch("modules.tools.ripristina_modalita_bilanciata", return_value="Bil OK"), \
         patch("modules.tools.ha_servizi_gaming_in_pausa", return_value=True), \
         patch("modules.tools.ha_ottimizzazione_rete_attiva", return_value=True), \
         patch("modules.tools.ha_win_gaming_tuning_attivo", return_value=False), \
         patch("modules.tools.ha_defender_scan_tuning_attivo", return_value=False), \
         patch("modules.tools.esegui_batch_ripristino_gaming", return_value={"eseguito": True, "messaggio": "Ripristino Batch OK"}) as mock_rest:
        app.azione_bilanciato_locale()
        root.update()
    mock_rest.assert_called_once_with(riavvia_servizi=True, ripristina_rete=True)
    assert "Ripristino Batch OK" in app.chat_area.get("1.0", tk.END)

    # 3. _carica_info_hw da Admin -> chiama bonifica_task_lhm e mostra stato Admin nel footer
    mock_agent = MagicMock()
    mock_agent.errore_init = None
    with patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools.info_versioni_sistema", return_value={"windows": "Win11", "driver_gpu": "621.40"}), \
         patch("modules.tools.monitora_gpu", return_value={"gpu": "RTX"}), \
         patch("modules.tools.info_cpu_nome", return_value="Ryzen"), \
         patch("modules.agent_win11.GeminiAgent", return_value=mock_agent), \
         patch("modules.tools.piano_energetico_attivo", return_value={"modalita": "bilanciato"}), \
         patch("modules.tools.info_banchi_ram", return_value={"banchi": []}), \
         patch("modules.installer.bonifica_task_lhm", return_value=(True, "Bonifica LHM test OK")) as mock_bon, \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "sicuro": True}):
        app._carica_info_hw()
        root.update()
    mock_bon.assert_called_once()
    assert "Admin (Zero UAC)" in app.lbl_footer.cget("text")
    assert "Bonifica LHM test OK" in app.chat_area.get("1.0", tk.END)
    assert app.btn_admin is not None
    assert app.btn_admin.cget("bg") == "#1b5e20"
    assert app.btn_admin.cget("bg") == app.send_btn.cget("bg")
    assert "Admin" in app.btn_admin.cget("text")

    # 3b. Click su Admin quando già Admin vs Standard + stato spento in Utente Standard
    with patch("modules.tools.e_amministratore", return_value=True):
        assert app._on_click_admin() is True
    assert "già in esecuzione con privilegi di Amministratore" in app.chat_area.get("1.0", tk.END)
    app._aggiorna_stato_btn_admin(False)
    root.update()
    assert app.btn_admin.cget("bg") == "#2d2d30"

    # 4. riavvia_come_admin: annullato e confermato
    with patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert app.riavvia_come_admin() is False
    assert "annullato" in app.chat_area.get("1.0", tk.END).lower()

    with patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac, \
         patch.object(app.root, "destroy") as mock_destroy:
        assert app.riavvia_come_admin() is True
    mock_uac.assert_called_once()
    mock_destroy.assert_called_once()


def test_gui_profilo_gaming_settings_e_batch_admin(gui_app):
    from config import settings as cfg
    app, root, _ = gui_app

    # 1. SettingsDialog espone le 6 nuove checkbox del Profilo Gaming Mode
    dlg = app.apri_settings()
    dlg.withdraw()
    dlg.update_idletasks()
    expected_keys = {
        "START_MINIMIZED",
        "GAMING_INCLUDE_SERVICES",
        "GAMING_INCLUDE_NET_TUNING",
        "GAMING_INCLUDE_WIN_TUNING",
        "GAMING_INCLUDE_DEFENDER_CAP",
        "GAMING_CLOSE_BACKGROUND_APPS",
        "GAMING_AUTO_GAME_BOOST",
    }
    assert expected_keys.issubset(set(dlg.bool_vars.keys()))
    assert "PSU_WATTAGE" in dlg.entries
    dlg.bool_vars["GAMING_INCLUDE_SERVICES"].set(False)
    dlg.bool_vars["GAMING_INCLUDE_DEFENDER_CAP"].set(True)
    with patch.object(cfg, "salva_user_settings", return_value=(True, "ok")) as mock_save:
        dlg.salva()
    saved_dict = mock_save.call_args[0][0]
    assert saved_dict["GAMING_INCLUDE_SERVICES"] is False
    assert saved_dict["GAMING_INCLUDE_DEFENDER_CAP"] is True

    # 2. azione_gaming_locale da Admin rispetta GAMING_INCLUDE_SERVICES=False e GAMING_INCLUDE_WIN_TUNING=True
    with patch.object(cfg, "GAMING_INCLUDE_SERVICES", False), \
         patch.object(cfg, "GAMING_INCLUDE_NET_TUNING", True), \
         patch.object(cfg, "GAMING_INCLUDE_WIN_TUNING", True), \
         patch.object(cfg, "GAMING_INCLUDE_DEFENDER_CAP", False), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "Gaming OK", "colore": "#81c784"}), \
         patch("modules.tools.attiva_modalita_prestazioni", return_value="Perf OK"), \
         patch("modules.tools.pulisci_file_temporanei", return_value="Temp OK"), \
         patch("modules.tools.riduci_working_set_background", return_value={"messaggio": ""}), \
         patch("modules.tools.diagnostica_pre_partita", return_value={
             "ok": True, "avvisi": [], "testo": "Check-up OK", "consiglia_dldsr": None,
             "dldsr_attivo": True, "risoluzioni_dldsr": [],
             "vbs_hvci_attivo": False, "hdd_rilevati": [], "launcher_opzionali_attivi": [],
             "standby_alta": False,
         }), \
         patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": False}), \
         patch("modules.tools.esegui_batch_uac_gaming", return_value={"eseguito": True, "messaggio": "Batch Profilo OK"}) as mock_b:
        app.azione_gaming_locale()
        root.update()
    mock_b.assert_called_once_with(
        servizi=[], abilita_hags_flag=False, pulisci_standby=False, ottimizza_rete=True, attiva_win_tuning=True
    )


def test_gui_non_admin_chiede_bonifica_lhm_uac(gui_app):
    from config import settings as cfg

    app, root, _ = gui_app
    with (
        patch("modules.tools.e_amministratore", return_value=False),
        patch("modules.tools.info_banchi_ram", return_value={"banchi": []}),
        patch("modules.tools.info_versioni_sistema", return_value={"windows": "Windows 11", "driver_gpu": "560.00"}),
        patch("modules.tools.monitora_gpu", return_value={"gpu": "RTX 3070"}),
        patch("modules.tools.info_cpu_nome", return_value="Ryzen"),
        patch("modules.tools.piano_energetico_attivo", return_value={"modalita": "gaming"}),
        patch("modules.tools.stato_ottimizzazioni_gaming", return_value={"testo_barra": "OK", "colore": "#81c784", "badges": {}}),
        patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "sicuro": True}),
        patch("modules.installer.ha_task_lhm_da_bonificare", return_value=["LibreHardwareMonitor_Auto", "PC_Agent_AI_LHM_AutoStart"]),
        patch("modules.installer.bonifica_task_lhm", return_value=(True, "Bonifica LHM avviata con UAC")) as mock_bon,
        patch("modules.agent_win11.GeminiAgent", return_value=MagicMock(errore_init=None)),
        patch.object(app, "_chiedi_conferma_utente", return_value=True) as mock_confirm,
    ):
        app._carica_info_hw()
        root.update()

    mock_confirm.assert_called_once()
    assert "LibreHardwareMonitor_Auto" in mock_confirm.call_args[0][1]
    mock_bon.assert_called_once_with(cfg.BASE_DIR, consenti_uac=True)
    log_txt = app.chat_area.get("1.0", tk.END)
    assert "Bonifica LHM avviata con UAC" in log_txt


def test_gui_ottimizzazioni_diff_streaming_placeholder_e_azione_unica(gui_app):
    from modules.agent_win11 import SettingsDialog as ReexportedSettings
    from modules.settings_dialog import SettingsDialog as DirectSettings

    assert ReexportedSettings is DirectSettings
    app, root, _ = gui_app

    # 1. _chiedi_conferma_utente con 2 argomenti (titolo + messaggio)
    with patch("modules.agent_win11.messagebox.askyesno", return_value=True) as m_box:
        assert app._chiedi_conferma_utente("Titolo Test", "Corpo Test") is True
        m_box.assert_called_once()
        assert m_box.call_args[0] == ("Titolo Test", "Corpo Test")

    # 2. _RichTelemetryRow diff skip (nessuna chiamata inutile se testo/colore identici)
    app.lbl_cpu.set_segments([("CPU: 10%", "#81c784")], summary_fg="#81c784")
    with patch.object(app.lbl_cpu, "_render") as m_render:
        app.lbl_cpu.set_segments([("CPU: 10%", "#81c784")], summary_fg="#81c784")
        m_render.assert_not_called()

    # 3. Rimozione placeholder streaming ("Elaborazione in corso...") all'arrivo della risposta
    app.pulisci_console()
    app.entry.insert(0, "ciao")
    with patch("threading.Thread"):
        app.invia_messaggio()
    assert "Elaborazione in corso..." in app.chat_area.get("1.0", tk.END)
    app._inizia_risposta_stream("Ecco ")
    app._accoda_chunk_stream("fatto")
    app._termina_risposta_stream()
    chat_txt = app.chat_area.get("1.0", tk.END)
    assert "Elaborazione in corso..." not in chat_txt
    assert "Agent: Ecco fatto" in chat_txt

    # 4. Guardia anti doppio-click su azioni locali + esecuzione runner
    with app._azioni_lock:
        app._azioni_attive.add("mode")
    assert app._avvia_azione_unica("mode", lambda: None) is False
    with app._azioni_lock:
        app._azioni_attive.discard("mode")
    eseguito = []
    with patch("threading.Thread", side_effect=lambda target, daemon=True: type("T", (), {"start": lambda self: target()})()):
        assert app._avvia_azione_unica("test_op", lambda: eseguito.append(1)) is True
    assert eseguito == [1]
    assert "test_op" not in app._azioni_attive

    # 5. Streaming coalescing in _chiama_gemini + placeholder cleanup
    from modules.ai_agent import GeminiAgent as RealGeminiAgent
    fake_stream_agent = MagicMock(spec=RealGeminiAgent)

    def _fake_stream(txt, on_chunk=None, on_retry=None):
        on_chunk("Uno ")
        on_chunk("Due")
        return "Uno Due"

    fake_stream_agent.invia_stream.side_effect = _fake_stream
    app.agent = fake_stream_agent
    app.pulisci_console()
    app._chiama_gemini("domanda stream")
    root.update()
    assert "Agent: Uno Due" in app.chat_area.get("1.0", tk.END)
    app.agent = None

    # 6. Badge helpers (dldsr, physx, vbs, lhm, hags)
    with patch("modules.tools.apri_pannello_nvidia", return_value=True), \
         patch("modules.tools.apri_isolamento_core_windows", return_value=True), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": False}), \
         patch("modules.tools.blocca_lhm_da_lan", return_value="LHM Bloccato"), \
         patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("modules.tools.abilita_hags", return_value="HAGS ON"), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch.object(app, "_aggiorna_barra_gaming_async"):
        for b in ("dldsr", "physx", "vbs", "lhm", "hags"):
            app._toggle_gaming_badge(b)
        root.update()
    txt_b = app.chat_area.get("1.0", tk.END)
    assert "LHM Bloccato" in txt_b and "HAGS ON" in txt_b


def test_eleva_avvio_admin_se_necessario():
    from modules import agent_win11

    with patch("modules.tools.e_amministratore", return_value=True), \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        assert agent_win11.eleva_avvio_admin_se_necessario([]) is False
        mock_uac.assert_not_called()

    with patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        assert agent_win11.eleva_avvio_admin_se_necessario(["--no-admin-auto"]) is False
        mock_uac.assert_not_called()

    with patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        assert agent_win11.eleva_avvio_admin_se_necessario(["--minimized"]) is True
        args_uac = mock_uac.call_args[0]
        assert args_uac[1] == "runas"
        assert "--minimized" in args_uac[3]
        assert "--no-admin-auto" in args_uac[3]

    with patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert agent_win11.eleva_avvio_admin_se_necessario([]) is False


def test_gui_controlla_aggiornamento_python_avvio(gui_app):
    app, root, _ = gui_app

    # 1. Nessun aggiornamento -> silenzioso
    app.pulisci_console()
    with patch("modules.installer.verifica_aggiornamento_python", return_value={
        "controllato": True, "aggiornamento_disponibile": False,
        "versione_corrente": "3.15.3", "ultima_versione": "3.15.3",
        "installer_url": "", "pagina_url": "https://www.python.org/downloads/windows/",
    }), patch.object(app, "_chiedi_conferma_utente") as mock_ask:
        app._controlla_aggiornamento_python_avvio()
        root.update()
    mock_ask.assert_not_called()

    # 2. Aggiornamento disponibile e confermato -> installa, aggiorna .venv e chiude per riavvio
    update_info = {
        "controllato": True, "aggiornamento_disponibile": True,
        "versione_corrente": "3.12.10", "ultima_versione": "3.15.3",
        "installer_url": "https://www.python.org/ftp/python/3.15.3/python-3.15.3-amd64.exe",
        "pagina_url": "https://www.python.org/downloads/release/python-3153/",
    }
    with patch("modules.installer.verifica_aggiornamento_python", return_value=update_info), \
         patch("modules.installer.trova_python_installato", side_effect=[None, r"C:\Python315\python.exe"]), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.installer.scarica_e_avvia_installer_python", return_value=(True, "Python 3.15.3 installato ●")) as mock_dl, \
         patch("modules.installer.avvia_upgrade_venv_esterno", return_value=(True, "Upgrade .venv avviato ●")) as mock_up, \
         patch.object(app, "_chiudi_per_auto_aggiornamento"):
        app._controlla_aggiornamento_python_avvio()
        root.update()
    mock_dl.assert_called_once_with(update_info["installer_url"], versione="3.15.3", attendi=True)
    mock_up.assert_called_once()
    txt = app.chat_area.get("1.0", tk.END)
    assert "3.12.10" in txt and "3.15.3" in txt and "Upgrade .venv avviato" in txt

    # 2b. Python nuovo gia installato su sistema -> salta download e aggiorna .venv direttamente
    app.pulisci_console()
    with patch("modules.installer.verifica_aggiornamento_python", return_value=update_info), \
         patch("modules.installer.trova_python_installato", return_value=r"C:\Python315\python.exe"), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.installer.scarica_e_avvia_installer_python") as mock_dl_skip, \
         patch("modules.installer.avvia_upgrade_venv_esterno", return_value=(True, "Upgrade diretto ●")) as mock_up2, \
         patch.object(app, "_chiudi_per_auto_aggiornamento"):
        app._controlla_aggiornamento_python_avvio()
        root.update()
    mock_dl_skip.assert_not_called()
    mock_up2.assert_called_once()

    # 3. Confermato ma download/install fallito -> apre pagina ufficiale nel browser
    with patch("modules.installer.verifica_aggiornamento_python", return_value=update_info), \
         patch("modules.installer.trova_python_installato", return_value=None), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True), \
         patch("modules.installer.scarica_e_avvia_installer_python", return_value=(False, "Errore rete")), \
         patch("webbrowser.open") as mock_web:
        app._controlla_aggiornamento_python_avvio()
        root.update()
    mock_web.assert_called_once_with(update_info["pagina_url"])

    # 4. Rifiutato dall'utente -> registra avviso in console senza scaricare
    app.pulisci_console()
    with patch("modules.installer.verifica_aggiornamento_python", return_value=update_info), \
         patch("modules.installer.trova_python_installato", return_value=None), \
         patch.object(app, "_chiedi_conferma_utente", return_value=False), \
         patch("modules.installer.scarica_e_avvia_installer_python") as mock_dl_no:
        app._controlla_aggiornamento_python_avvio()
        root.update()
    mock_dl_no.assert_not_called()
    assert "rimandato" in app.chat_area.get("1.0", tk.END).lower()

    # 5. Finestra minimizzata in tray -> avvisa in console senza popup modale
    app._window_minimized = True
    try:
        with patch("modules.installer.verifica_aggiornamento_python", return_value=update_info), \
             patch.object(app, "_chiedi_conferma_utente") as mock_ask_min:
            app._controlla_aggiornamento_python_avvio()
            root.update()
        mock_ask_min.assert_not_called()
    finally:
        app._window_minimized = False


def test_istanza_singola_mutex_e_risveglio_finestra(gui_app):
    import ctypes
    import os
    from modules import agent_win11, tray

    app, _, _ = gui_app
    test_mutex = f"Local\\PC_Agent_AI_Pytest_Mutex_{os.getpid()}"
    agent_win11.rilascia_istanza_singola()

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    holder = kernel32.CreateMutexW(None, False, test_mutex)
    try:
        # Un altro processo detiene gia il mutex -> acquisizione rifiutata
        assert agent_win11.acquisisci_istanza_singola(test_mutex) is False
    finally:
        if holder:
            kernel32.CloseHandle(holder)

    try:
        # Rilasciato dall'altro holder -> acquisizione riuscita, poi rilascio completo
        assert agent_win11.acquisisci_istanza_singola(test_mutex) is True
        agent_win11.rilascia_istanza_singola()

        # Risveglio finestra esistente: prima via tray IPC, poi fallback finestra principale
        with patch("ctypes.windll.user32.FindWindowW", return_value=777), \
             patch("ctypes.windll.user32.PostMessageW") as mock_post:
            assert agent_win11.risveglia_istanza_esistente() is True
        mock_post.assert_called_once_with(777, tray.WM_SHOW_EXISTING, 0, 0)

        with patch("ctypes.windll.user32.FindWindowW", side_effect=[0, 888]), \
             patch("ctypes.windll.user32.ShowWindow") as mock_show, \
             patch("ctypes.windll.user32.SetForegroundWindow") as mock_fg:
            assert agent_win11.risveglia_istanza_esistente() is True
        mock_show.assert_called_once_with(888, 9)
        mock_fg.assert_called_once_with(888)

        # Seconda istanza all'avvio: risveglia esistente e chiude subito senza prompt UAC
        with patch.object(agent_win11, "acquisisci_istanza_singola", return_value=False), \
             patch.object(agent_win11, "risveglia_istanza_esistente", return_value=True) as mock_wake, \
             patch.object(agent_win11, "eleva_avvio_admin_se_necessario") as mock_uac:
            assert agent_win11.avvia_applicazione_principale([]) == 0
        mock_wake.assert_called_once()
        mock_uac.assert_not_called()

        # riavvia_come_admin rilascia il mutex prima di UAC e lo riacquisisce se annullato
        with patch.object(agent_win11, "_SINGLE_INSTANCE_MUTEX_NAME", test_mutex):
            assert agent_win11.acquisisci_istanza_singola(test_mutex) is True
            with patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
                assert app.riavvia_come_admin() is False
            assert agent_win11._SINGLE_INSTANCE_HANDLE is not None
    finally:
        agent_win11.rilascia_istanza_singola()

    # Tray WM_SHOW_EXISTING constants coerenti
    assert tray.WM_SHOW_EXISTING == tray.WM_USER + 21
    assert tray.TRAY_WINDOW_TITLE == "PCAgentAITray_IPC_Window"


def test_gui_startup_storage_avanzato_hw_audit_e_restore_point(gui_app):
    from config import settings as cfg

    app, root, _ = gui_app
    app.pulisci_console()

    # 1. StartUp App: cartelle Startup + task pianificati + backup ripristinabili
    with patch("modules.tools.elenca_app_avvio", return_value={
        "utente_corrente": {"OneDrive": "x"},
        "sistema": {},
        "sistema_wow64": {"LegacyTool": "y"},
        "cartelle_startup": {"[Utente] Tool.lnk": "%USERPROFILE%\\Tool.lnk"},
        "task_pianificati": [{"nome": "AdobeUpdateTask", "stato": "Ready", "azione": "updater.exe"}],
        "backup_ripristinabili": 2,
    }):
        app.azione_avvio_locale()
        root.update()
    txt_avvio = app.chat_area.get("1.0", tk.END)
    assert "[Utente] Tool.lnk" in txt_avvio
    assert "AdobeUpdateTask" in txt_avvio
    assert "2 voci ripristinabili" in txt_avvio

    # 2. Storage avanzato: preview + conferma opt-in
    app.pulisci_console()
    with patch("modules.tools.monitora_archiviazione", return_value=[{"unita": "C:\\", "usati_gb": 100, "totali_gb": 250, "percent": 40.0, "liberi_gb": 150}]), \
         patch("modules.tools.stato_salute_dischi", return_value={}), \
         patch("modules.tools.analizza_spazio_disco", return_value={"cartelle_analizzate": []}), \
         patch("modules.tools.analizza_cache_pulibili_c", return_value={"totale_mb": 2.0, "cartelle": []}), \
         patch("modules.tools.analizza_storage_avanzato", return_value={
             "totale_mb": 240.0, "totale_sistema_mb": 200.0, "totale_dev_mb": 40.0,
             "cartelle": [{"id": "win_update", "nome": "Windows Update Cache", "mb": 200.0, "percorso": "C:\\Windows\\SoftwareDistribution\\Download"}],
             "winsxs_disponibile": True,
         }), \
         patch("modules.tools.stato_ibernazione", return_value={"abilitata": False, "hiberfil_presente": False, "hiberfil_gb": 0.0}), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True) as m_conf_adv, \
         patch("modules.tools.pulisci_storage_avanzato", return_value={"messaggio": "Storage Avanzato Pulito OK"}) as m_clean_adv:
        app.azione_dischi_locale()
        root.update()
    m_conf_adv.assert_called_once()
    m_clean_adv.assert_called_once()
    assert "Storage Avanzato Pulito OK" in app.chat_area.get("1.0", tk.END)

    # 3. RAM Detail: XMP + BIOS + Device Manager errors
    app.pulisci_console()
    with patch("modules.tools.info_banchi_ram", return_value={
        "totale_gb": 16, "tipo": "DDR4", "frequenza_mhz": 2133, "modalita_canale": "Dual Channel",
        "banchi": [{"slot": "ChA-0", "bank": "B0", "gb": 8, "tipo": "DDR4", "frequenza_mhz": 2133, "speed_nominale_mhz": 3200, "voltaggio": "1.20V", "part_number": "CMK"}],
    }), \
         patch("modules.tools.leggi_info_bios", return_value={"produttore": "AMI", "versione": "F10", "data_rilascio": "01/01/2021", "scheda_madre": "Gigabyte B550", "eta_anni": 4.0, "bios_datato": True}), \
         patch("modules.tools.scansiona_errori_gestione_dispositivi", return_value=[{"nome": "USB Controller", "codice_errore": 28, "descrizione_errore": "Driver non installati"}]):
        app.azione_ram_locale()
        root.update()
    txt_ram = app.chat_area.get("1.0", tk.END)
    assert "XMP/EXPO" in txt_ram
    assert "Gigabyte B550" in txt_ram
    assert "USB Controller" in txt_ram

    # 4. SettingsDialog (preset rapidi + checkbox) + Punto di Ripristino pre-tuning in Gaming Mode
    dlg = app.apri_settings()
    dlg.withdraw()
    dlg.update_idletasks()
    assert "GAMING_CREATE_RESTORE_POINT" in dlg.bool_vars
    assert "ISLC_PURGE_IGNORE_FREE_RAM" in dlg.bool_vars
    assert "ISLC_STANDBY_THRESHOLD_MB" in dlg.entries
    assert "ISLC_FREE_THRESHOLD_MB" in dlg.entries
    assert {"Competitivo", "Bilanciato", "Leggero"}.issubset(set(dlg.preset_buttons.keys()))
    assert dlg.applica_preset_gaming("Competitivo") is True
    assert dlg.bool_vars["GAMING_INCLUDE_DEFENDER_CAP"].get() is True
    assert dlg.applica_preset_gaming("Leggero") is True
    assert dlg.bool_vars["GAMING_INCLUDE_SERVICES"].get() is False
    assert dlg.bool_vars["GAMING_CLOSE_BACKGROUND_APPS"].get() is False
    dlg.destroy()

    app.pulisci_console()
    with patch.object(cfg, "GAMING_CREATE_RESTORE_POINT", True), \
         patch("modules.tools.ha_punto_ripristino_recente", return_value=False), \
         patch("modules.tools.crea_punto_ripristino", return_value={"ok": True, "messaggio": "Punto Ripristino Pre-Gaming OK"}) as m_rp_gui, \
         patch("modules.tools.pausa_servizi_gaming", return_value="Servizi OK"):
        app._esegui_azioni_elevate_gaming({
            "servizi": ["WSearch"],
            "hags": False,
            "standby": False,
            "net_tuning": False,
            "win_tuning": False,
            "defender_cap": False,
        })
        root.update()
    m_rp_gui.assert_called_once_with("PC Agent AI - Gaming Mode")
    assert "Punto Ripristino Pre-Gaming OK" in app.chat_area.get("1.0", tk.END)


def test_gui_gpu_ddu_button_e_flusso(gui_app):
    app, root, _ = gui_app
    assert app.btn_gpu_ddu.cget("text") == "GPU DDU"

    app.pulisci_console()
    fake_scan = {
        "ok": True,
        "pacchetti_vecchi": [{"published_name": "oem18.inf"}],
        "cache_shader": {"totale_mb": 45.2},
        "blocco_wu": {"attivo": False},
        "riepilogo": "Driver Store Display: 2 pacchetti (1 vecchio: oem18.inf).",
    }
    with patch("modules.tools.scansiona_driver_gpu_store", return_value=fake_scan), \
         patch.object(app, "_chiedi_conferma_utente", return_value=True) as m_conf, \
         patch("modules.tools.pulisci_driver_vecchi_gpu", return_value={"ok": True, "messaggio": "Pulizia GPU DDU OK"}) as m_clean:
        app.azione_gpu_ddu_locale()
        root.update()

    m_conf.assert_called_once()
    m_clean.assert_called_once_with(modalita="solo_vecchi", includi_cache_shader=True, blocca_wu=True)
    txt = app.chat_area.get("1.0", tk.END)
    assert "oem18.inf" in txt
    assert "Pulizia GPU DDU OK" in txt


def test_gui_ascii_banner_e_dashboard(gui_app):
    from modules import ascii_ui
    app, root, _ = gui_app
    assert not hasattr(app, "btn_ascii")
    assert ascii_ui.mini_barra_crt(50.0, width=6) == "[███░░░]"
    segs = ascii_ui.mini_barra_crt_segmenti(50.0, "#4ade80", width=6)
    assert "".join(t for t, _ in segs) == "[███░░░]"
    batt_segs = ascii_ui.mini_batteria_carica_crt_segmenti(50.0, "#4ade80", width=6)
    assert "".join(t for t, _ in batt_segs) == "[⚡███░░░]▌"
    assert app._psu_battery_canvas is not None
    assert len(app._psu_battery_canvas.find_all()) >= 3
    app._aggiorna_batteria_psu(10.0, "#4ade80")
    x1_low, _, x2_low, _ = app._psu_battery_canvas.coords(app._psu_battery_canvas.find_all()[2])
    app._aggiorna_batteria_psu(90.0, "#ff5252")
    x1_hi, _, x2_hi, _ = app._psu_battery_canvas.coords(app._psu_battery_canvas.find_all()[2])
    assert (x2_low - x1_low) > (x2_hi - x1_hi)
    assert app.btn_settings.cget("fg") == "#9e9e9e"
    assert ascii_ui.indicatore_temp_crt(45.0, 70, 90) == "[COOL]"
    assert ascii_ui.indicatore_temp_crt(75.0, 70, 90) == "[WARM]"
    assert ascii_ui.indicatore_temp_crt(92.0, 70, 90) == "[HOT!]"
    assert [ascii_ui.rotore_ventola_crt(i, "40%") for i in range(4)] == ["[|]", "[/]", "[-]", "[\\]"]
    assert ascii_ui.rotore_ventola_crt(1, "0%") == "[·]"
    assert ascii_ui.simbolo_fulmine_crt() == "[⚡]"
    assert ascii_ui.simbolo_telemetria_crt("cpu") == "≡[▣]≡"
    assert ascii_ui.simbolo_telemetria_crt("ram") == "[▤]"
    assert ascii_ui.simbolo_telemetria_crt("disk") == "[⛁]"
    assert ascii_ui.simbolo_telemetria_crt("net") == "[⇄]"

    # Verifica animazione Red Alert Pip-Boy circoscritta ai soli segmenti critici (#ff5252)
    app.lbl_cpu.set_segments([("CPU: 95%", "#ff5252")], summary_fg="#ff5252")
    app._aggiorna_stato_red_alert()
    assert app._tele_frame.cget("highlightbackground") == "#2b4a33"

    # Verifica oscilloscopio CRT a onda nello spazio vuoto dell'ultima riga badge
    app._aggiorna_onda_crt_slot(13)
    assert app._crt_wave_canvas is not None
    assert app._crt_wave_canvas.grid_info()["column"] == 1
    assert app._crt_wave_canvas.grid_info()["columnspan"] == 2
    app._nascondi_tooltip_badge()
    assert app._crt_wave_canvas is not None
    app._aggiorna_onda_crt_slot(9)
    assert app._crt_wave_after_id is None
    app._tick_red_alert()
    assert app.lbl_cpu._labels[0].cget("fg") == "#8c2424"
    assert app._tele_frame.cget("highlightbackground") == "#2b4a33"
    app._tick_red_alert()
    assert app.lbl_cpu._labels[0].cget("fg") == "#ff5252"
    app.lbl_cpu.set_segments([("CPU: 20%", "#4ade80")], summary_fg="#4ade80")
    app._aggiorna_stato_red_alert()
    assert app._tele_frame.cget("highlightbackground") == "#2b4a33"

    # Verifica oscilloscopio CRT a onda nello spazio vuoto dell'ultima riga badge
    app._aggiorna_onda_crt_slot(13)
    assert app._crt_wave_canvas is not None
    assert app._crt_wave_canvas.grid_info()["column"] == 1
    assert app._crt_wave_canvas.grid_info()["columnspan"] == 2
    app._nascondi_tooltip_badge()
    assert app._crt_wave_canvas is not None
    app._aggiorna_onda_crt_slot(9)
    assert app._crt_wave_after_id is None

    app.pulisci_console()
    assert app.chat_area.get("1.0", tk.END).strip() == ""

    with patch("psutil.cpu_percent", return_value=42.0), \
         patch("psutil.virtual_memory", return_value=SimpleNamespace(percent=61.0)), \
         patch("psutil.disk_usage", return_value=SimpleNamespace(percent=55.0)):
        app.mostra_dashboard_ascii()
        root.update()

    txt = app.chat_area.get("1.0", tk.END)
    assert "ASCII TELEMETRY SNAPSHOT" in txt
    assert "42%" in txt
    assert "61%" in txt
    assert "55%" in txt


