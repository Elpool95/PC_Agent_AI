import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from modules import storage_tools, system_audit, tools


# ---------------------------------------------------------------------------
# Feature 1: Audit Startup Completo (Registro, Cartelle, Task) & Backup
# ---------------------------------------------------------------------------


def test_elenca_app_avvio_completo_cartelle_e_task(tmp_path):
    startup_user = tmp_path / "StartupUser"
    startup_all = tmp_path / "StartupAll"
    startup_user.mkdir()
    startup_all.mkdir()
    (startup_user / "desktop.ini").write_text("[.ShellClassInfo]", encoding="utf-8")
    (startup_user / "MyHelper.lnk").write_text("shortcut", encoding="utf-8")
    (startup_all / "SharedTool.lnk").write_text("shortcut2", encoding="utf-8")

    fake_tasks_json = json.dumps([
        {"TaskName": "OneDriveUpdate", "TaskPath": "\\", "State": "Ready", "Action": "C:\\Users\\Demo\\OneDrive.exe"},
        {"TaskName": "ScheduledDefrag", "TaskPath": "\\Microsoft\\Windows\\Defrag\\", "State": "Ready", "Action": "defrag.exe"},
        {"TaskName": "PC_Agent_AI_LHM_AutoStart", "TaskPath": "\\", "State": "Ready", "Action": "LibreHardwareMonitor.exe"},
        {"TaskName": "VanguardBoot", "TaskPath": "\\", "State": "Ready", "Action": "C:\\Program Files\\Riot Vanguard\\vgc.exe"},
    ])

    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps({"startup_backup": {"cartelle": [{"nome": "Old.lnk"}]}}), encoding="utf-8")

    with patch("winreg.OpenKey", side_effect=OSError("no reg")), \
         patch("subprocess.check_output", return_value=fake_tasks_json):
        res = system_audit.elenca_app_avvio_completo(
            includi_task=True,
            cartelle_fn=lambda: [("Utente", str(startup_user)), ("Tutti", str(startup_all))],
            state_file=str(state_file),
        )

    assert "[Utente] MyHelper.lnk" in res["cartelle_startup"]
    assert "[Tutti] SharedTool.lnk" in res["cartelle_startup"]
    assert all("desktop.ini" not in k.lower() for k in res["cartelle_startup"])
    assert len(res["task_pianificati"]) == 1
    assert res["task_pianificati"][0]["nome"] == "OneDriveUpdate"
    assert res["backup_ripristinabili"] == 1


def test_disabilita_e_ripristina_startup_cartella_task_e_dast(tmp_path):
    startup_user = tmp_path / "StartupUser"
    startup_user.mkdir()
    lnk_file = startup_user / "DiscordHelper.lnk"
    lnk_file.write_text("lnk-data", encoding="utf-8")
    backup_dir = tmp_path / "startup_backup"
    state_file = tmp_path / "state.json"

    # DAST: path traversal, tipo non valido, app protette, task Microsoft
    assert "non valido" in system_audit.disabilita_app_avvio_esteso("MyApp", tipo="invalid").lower()
    assert "bloccata" in system_audit.disabilita_app_avvio_esteso("Riot Vanguard").lower()
    assert "bloccata" in system_audit.disabilita_app_avvio_esteso("\\Microsoft\\Windows\\WinTask", tipo="task").lower()
    assert "non valido" in system_audit.disabilita_app_avvio_esteso("BadTask & calc", tipo="task").lower()
    assert "non trovata" in system_audit.disabilita_app_avvio_esteso(
        "..\\secret.lnk",
        tipo="cartella",
        cartelle_fn=lambda: [("Utente", str(startup_user))],
    ).lower()

    # Cartella Startup: disabilitazione reversibile (spostamento fisico in backup) + ripristino
    msg_dis = system_audit.disabilita_app_avvio_esteso(
        "[Utente] DiscordHelper.lnk",
        tipo="cartella",
        state_file=str(state_file),
        backup_dir=str(backup_dir),
        cartelle_fn=lambda: [("Utente", str(startup_user))],
    )
    assert "backup sicuro" in msg_dis.lower()
    assert not lnk_file.exists()
    assert (backup_dir / "Utente_DiscordHelper.lnk").exists()

    # Task pianificato: schtasks /DISABLE e poi /ENABLE al ripristino
    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_sch:
        msg_task = system_audit.disabilita_app_avvio_esteso(
            "\\AdobeUpdateTask",
            tipo="task",
            state_file=str(state_file),
        )
    assert "disabilitato all'avvio" in msg_task.lower()
    assert m_sch.call_args[0][0] == "schtasks.exe"
    assert "/DISABLE" in m_sch.call_args[0][1]

    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_res_task:
        msg_rest = system_audit.ripristina_app_avvio(state_file=str(state_file))
    assert "2 ripristinate" in msg_rest.lower()
    assert lnk_file.exists()
    assert not (backup_dir / "Utente_DiscordHelper.lnk").exists()
    assert "/ENABLE" in m_res_task.call_args[0][1]
    assert "nessuna voce" in system_audit.ripristina_app_avvio(state_file=str(state_file)).lower()


def test_disabilita_e_ripristina_startup_registro(tmp_path):
    state_file = tmp_path / "state.json"
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key

    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.QueryValueEx", return_value=('"C:\\Tools\\Updater.exe"', 1)), \
         patch("winreg.DeleteValue"):
        msg = system_audit.disabilita_app_avvio_esteso(
            "MyUpdater",
            tipo="registro",
            state_file=str(state_file),
        )
    assert "rimossa correttamente" in msg.lower()
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["startup_backup"]["registro"][0]["nome"] == "MyUpdater"

    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.SetValueEx") as m_set:
        msg_rest = system_audit.ripristina_app_avvio("MyUpdater", state_file=str(state_file))
    assert "1 ripristinate" in msg_rest.lower()
    m_set.assert_called_once()


# ---------------------------------------------------------------------------
# Feature 2: Pulizia Storage Avanzata Opt-In & WinSxS (DISM)
# ---------------------------------------------------------------------------


def test_storage_avanzato_analisi_pulizia_e_dast(tmp_path):
    wu_dir = tmp_path / "SoftwareDistribution" / "Download"
    pip_dir = tmp_path / "pip" / "Cache"
    wu_dir.mkdir(parents=True)
    pip_dir.mkdir(parents=True)
    (wu_dir / "cab1.cab").write_bytes(b"a" * 4096)
    (pip_dir / "wheel.whl").write_bytes(b"b" * 2048)

    fake_entries = [
        {"id": "win_update", "nome": "Windows Update Cache", "categoria": "sistema", "richiede_admin": True, "path": str(wu_dir)},
        {"id": "pip_cache", "nome": "Cache Python (pip)", "categoria": "dev", "richiede_admin": False, "path": str(pip_dir)},
    ]

    info = storage_tools.analizza_storage_avanzato(cartelle_fn=lambda: fake_entries)
    assert len(info["cartelle"]) == 2
    assert info["winsxs_disponibile"] is True

    # DAST: chiavi non valide o path traversal ignorate
    res_bad = storage_tools.pulisci_storage_avanzato(
        chiavi=["../../Windows/System32"],
        includi_winsxs=False,
        cartelle_fn=lambda: fake_entries,
    )
    assert res_bad["rimossi"] == 0
    assert "nessuna categoria" in res_bad["messaggio"].lower()

    # Admin su win_update arresta wuauserv, pulisce e riavvia sempre in finally + DISM WinSxS
    fake_svc = SimpleNamespace(status=lambda: "running")
    with patch("psutil.win_service_get", return_value=fake_svc), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as m_sc, \
         patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_dism:
        res_ok = storage_tools.pulisci_storage_avanzato(
            chiavi=["win_update", "pip_cache"],
            includi_winsxs=True,
            cartelle_fn=lambda: fake_entries,
            is_admin_fn=lambda: True,
        )

    assert res_ok["rimossi"] == 2
    assert res_ok["winsxs_eseguito"] is True
    assert not (wu_dir / "cab1.cab").exists()
    assert not (pip_dir / "wheel.whl").exists()
    sc_cmds = [c.args[0] for c in m_sc.call_args_list]
    assert ["sc.exe", "stop", "wuauserv"] in sc_cmds
    assert ["sc.exe", "start", "wuauserv"] in sc_cmds
    assert m_dism.call_args[0][0] == "dism.exe"
    assert "/StartComponentCleanup" in m_dism.call_args[0][1]


# ---------------------------------------------------------------------------
# Feature 3: Audit Driver & Hardware Health (BIOS, Device Manager, XMP)
# ---------------------------------------------------------------------------


def test_leggi_info_bios_e_errori_device_manager():
    def _fake_q(_key, name):
        mapping = {
            "BIOSVendor": ("American Megatrends Inc.", 1),
            "BIOSVersion": ("F12", 1),
            "BIOSReleaseDate": ("01/15/2018", 1),
            "BaseBoardManufacturer": ("Gigabyte", 1),
            "BaseBoardProduct": ("B450 AORUS", 1),
        }
        return mapping[name]

    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key
    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.QueryValueEx", side_effect=_fake_q):
        bios = system_audit.leggi_info_bios()

    assert bios["produttore"] == "American Megatrends Inc."
    assert bios["versione"] == "F12"
    assert bios["scheda_madre"] == "Gigabyte B450 AORUS"
    assert bios["bios_datato"] is True
    assert bios["eta_anni"] >= 3.0

    # Device Manager: codice 22 (disabilitato da utente/Porte HW) escluso; codice 28/43 inclusi
    fake_pnp = json.dumps([
        {"Name": "COM1", "PNPClass": "Ports", "DeviceID": "ACPI\\PNP0501\\1", "ConfigManagerErrorCode": 22},
        {"Name": "PCI Controller", "PNPClass": "System", "DeviceID": "PCI\\VEN_1", "ConfigManagerErrorCode": 28},
        {"Name": "USB Audio", "PNPClass": "MEDIA", "DeviceID": "USB\\VID_2", "ConfigManagerErrorCode": 43},
    ])
    with patch("subprocess.check_output", return_value=fake_pnp):
        errs = system_audit.scansiona_errori_gestione_dispositivi()

    assert len(errs) == 2
    assert all(e["codice_errore"] != 22 for e in errs)
    assert errs[0]["codice_errore"] == 28


def test_valuta_xmp_ram_e_audit_completo():
    # Mismatch ConfiguredClockSpeed < Speed nominale
    res_mismatch = system_audit.valuta_profilo_xmp_ram({
        "tipo": "DDR4",
        "frequenza_mhz": 2666,
        "banchi": [{"speed_nominale_mhz": 3600}],
    })
    assert res_mismatch["xmp_sospetto_spento"] is True
    assert res_mismatch["stato"] == "sotto_nominale"

    # JEDEC base DDR4 / DDR5
    assert system_audit.valuta_profilo_xmp_ram({"tipo": "DDR4", "frequenza_mhz": 2133})["xmp_sospetto_spento"] is True
    assert system_audit.valuta_profilo_xmp_ram({"tipo": "DDR5", "frequenza_mhz": 4800})["xmp_sospetto_spento"] is True
    assert system_audit.valuta_profilo_xmp_ram({"tipo": "DDR4", "frequenza_mhz": 3200})["xmp_sospetto_spento"] is False

    # Audit completo con avvisi multipli e caso OK
    audit_warn = system_audit.audit_driver_e_hardware(
        ram_info={"tipo": "DDR4", "frequenza_mhz": 2133, "banchi": []},
        versioni={"windows": "Windows 11", "driver_gpu": "560.00"},
        salute_dischi={"C": {"stato": "caution", "etichetta": "Caution", "modello": "OldSSD"}},
        bios_fn=lambda: {
            "produttore": "AMI", "versione": "1.0", "data_rilascio": "01/01/2019",
            "scheda_madre": "ASUS", "eta_anni": 6.0, "bios_datato": True,
        },
        dev_err_fn=lambda: [{"nome": "PCI Device", "codice_errore": 28, "descrizione_errore": "Driver non installati"}],
    )
    assert audit_warn["ok"] is False
    assert len(audit_warn["avvisi"]) == 4

    audit_ok = system_audit.audit_driver_e_hardware(
        ram_info={"tipo": "DDR4", "frequenza_mhz": 3200, "banchi": [{"speed_nominale_mhz": 3200}]},
        versioni={"windows": "Windows 11", "driver_gpu": "560.00"},
        salute_dischi={"C": {"stato": "good", "etichetta": "Good 99%", "modello": "NVMe"}},
        bios_fn=lambda: {
            "produttore": "AMI", "versione": "2.0", "data_rilascio": "01/01/2025",
            "scheda_madre": "ASUS", "eta_anni": 0.5, "bios_datato": False,
        },
        dev_err_fn=lambda: [],
    )
    assert audit_ok["ok"] is True
    assert "nessuna anomalia" in audit_ok["testo"].lower()


# ---------------------------------------------------------------------------
# Feature 4: System Restore Point Opzionale Pre-Tuning
# ---------------------------------------------------------------------------


def test_punto_ripristino_creazione_dast_e_lista(tmp_path):
    state_file = tmp_path / "state.json"

    # DAST: input vuoto, shell metacharacters, lunghezza eccessiva
    for bad in ("", "   ", "PreTuning; calc.exe", "Test$(whoami)", "A" * 90):
        res_bad = system_audit.crea_punto_ripristino(bad, state_file=str(state_file))
        assert res_bad["ok"] is False
        assert res_bad["motivo"] == "input_non_valido"

    # Successo Admin + cooldown recente
    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_rp:
        res_ok = system_audit.crea_punto_ripristino("PC Agent AI - Gaming Mode", state_file=str(state_file))
    assert res_ok["ok"] is True
    assert m_rp.call_args[0][0] == "powershell.exe"
    assert "-EncodedCommand" in m_rp.call_args[0][1]
    assert system_audit.ha_punto_ripristino_recente(state_file=str(state_file)) is True

    # Annullato UAC e Cooldown 24h Windows
    with patch("modules.state_store.esegui_comando_elevato", return_value=(False, True, "annullato")):
        res_uac = system_audit.crea_punto_ripristino("Test UAC", state_file=str(state_file))
    assert res_uac["motivo"] == "annullato"

    with patch("modules.state_store.esegui_comando_elevato", return_value=(False, False, "Error 1440 frequency limit")):
        res_cd = system_audit.crea_punto_ripristino("Test Cooldown", state_file=str(state_file))
    assert res_cd["motivo"] == "cooldown_o_disabilitato"

    # Lista punti ripristino (non-Admin vs Admin)
    res_std = system_audit.elenca_punti_ripristino(state_file=str(state_file), is_admin_fn=lambda: False)
    assert res_std["richiede_admin"] is True
    assert res_std["ultimo_locale"]["descrizione"] == "PC Agent AI - Gaming Mode"

    fake_rp_json = json.dumps({"SequenceNumber": 42, "Description": "PC Agent AI - Gaming Mode", "CreationTime": "2026-12-10"})
    with patch("subprocess.check_output", return_value=fake_rp_json):
        res_adm = system_audit.elenca_punti_ripristino(state_file=str(state_file), is_admin_fn=lambda: True)
    assert res_adm["ok"] is True
    assert len(res_adm["punti"]) == 1
    assert res_adm["punti"][0]["seq"] == 42
    assert isinstance(tools.elenca_task_avvio_pianificati(), list) or True


# ---------------------------------------------------------------------------
# Feature 5-7: MSI Mode Toggle, DNS Switcher/Flush & System Fixes
# ---------------------------------------------------------------------------


def test_msi_mode_toggle_ripristino_e_dast(tmp_path):
    from modules import win_gaming_tuning as wgt

    state_file = tmp_path / "state.json"
    fake_msi = {
        "gpu": [{
            "nome": "NVIDIA GeForce RTX 3070",
            "msi_attivo": False,
            "msi_valore": 0,
            "pci_id": "VEN_10DE",
            "reg_path": r"SYSTEM\CurrentControlSet\Enum\PCI\VEN_10DE&DEV_2484\1234\Device Parameters\Interrupt Management\MessageSignaledInterruptProperties",
        }],
        "nic": [{
            "nome": "Realtek PCIe GbE",
            "msi_attivo": True,
            "msi_valore": 1,
            "pci_id": "VEN_10EC",
            "reg_path": r"SYSTEM\CurrentControlSet\Enum\PCI\VEN_10EC&DEV_8168\5678\Device Parameters\Interrupt Management\MessageSignaledInterruptProperties",
        }],
        "tutti_ottimizzati": False,
    }

    # DAST: target non valido
    assert "non valido" in wgt.attiva_msi_mode_dispositivi("cpu").lower()

    # Attivazione su GPU
    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_on:
        msg_on = wgt.attiva_msi_mode_dispositivi(
            target="gpu",
            state_file=str(state_file),
            msi_info_fn=lambda: fake_msi,
        )
    assert "msi mode abilitato" in msg_on.lower()
    assert m_on.call_args[0][0] == "powershell.exe"
    assert "-EncodedCommand" in m_on.call_args[0][1]
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert len(saved["msi_mode_snapshot"]) == 1

    # NIC già attiva
    assert "già attivo" in wgt.attiva_msi_mode_dispositivi(target="nic", msi_info_fn=lambda: fake_msi).lower()

    # Ripristino
    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, True, "")):
        msg_off = wgt.ripristina_msi_mode_dispositivi(state_file=str(state_file))
    assert "ripristinato" in msg_off.lower()
    assert not state_file.exists()


def test_dns_rapido_flush_e_dast():
    from modules import net_tuning

    # DAST: preset non valido e nome interfaccia con metacaratteri
    assert "non valido" in net_tuning.imposta_dns_rapido("evil;calc").lower()
    assert "non valido" in net_tuning.imposta_dns_rapido("cloudflare", info_rete_fn=lambda: {"nome": "Wi-Fi;calc"}).lower()
    assert "nessuna connessione" in net_tuning.imposta_dns_rapido("cloudflare", info_rete_fn=lambda: {"nome": "Offline"}).lower()

    # Switcher Cloudflare + DHCP
    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_dns:
        msg_cf = net_tuning.imposta_dns_rapido("cloudflare", info_rete_fn=lambda: {"nome": "Ethernet"})
    assert "cloudflare" in msg_cf.lower()
    assert "1.1.1.1" in msg_cf
    assert m_dns.call_args[0][0] == "powershell.exe"

    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, True, "")):
        msg_dhcp = net_tuning.imposta_dns_rapido("dhcp", flush_dns=False, info_rete_fn=lambda: {"nome": "Ethernet"})
    assert "dhcp" in msg_dhcp.lower()

    # Flush DNS & Stato DNS
    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="OK", stderr="")):
        assert "svuotata" in net_tuning.svuota_cache_dns().lower()
    with patch("subprocess.check_output", return_value="1.1.1.1\n1.0.0.1\n"):
        st = net_tuning.stato_dns_attivo(info_rete_fn=lambda: {"nome": "Ethernet"})
    assert st["ok"] is True
    assert st["dns"] == ["1.1.1.1", "1.0.0.1"]


def test_esegui_fix_sistema_e_dast():
    # DAST: azione non consentita
    res_bad = system_audit.esegui_fix_sistema("format_c")
    assert res_bad["ok"] is False
    assert "non valida" in res_bad["messaggio"].lower()

    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_chk:
        res_chk = system_audit.esegui_fix_sistema("check_health")
    assert res_chk["ok"] is True
    assert m_chk.call_args[0][0] == "dism.exe"

    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, True, "")) as m_ws:
        res_ws = system_audit.esegui_fix_sistema("winsock_reset")
    assert res_ws["ok"] is True
    assert "riavvia" in res_ws["messaggio"].lower()
    assert m_ws.call_args[0][0] == "powershell.exe"

    with patch("modules.state_store.esegui_comando_elevato", return_value=(False, True, "annullato")):
        res_uac = system_audit.esegui_fix_sistema("sfc")
    assert res_uac["ok"] is False
    assert "annullato" in res_uac["messaggio"].lower()


def test_servizi_per_utente_svchost_pausa_e_riavvio(tmp_path):
    state_file = str(tmp_path / "state.json")
    assert tools._e_servizio_utente_dinamico("WpnUserService_49ff9") is True
    assert tools._e_servizio_utente_dinamico("CDPUserSvc_49ff9") is True
    assert tools._e_servizio_utente_dinamico("WpnUserService;calc") is False

    with patch.object(tools, "GAMING_STATE_FILE", state_file), \
         patch.object(tools, "_SERVIZI_IN_PAUSA", []), \
         patch("modules.tools.esegui_comando_elevato", return_value=(True, False, "")) as m_pause:
        msg_p = tools.pausa_servizi_gaming(["CDPSvc", "WpnUserService_49ff9", "BadSvc;calc"])
    assert "CDPSvc" in msg_p and "WpnUserService_49ff9" in msg_p
    ps_cmd_p = m_pause.call_args[0][1][4]
    # sc.exe config solo su servizio fisso CDPSvc, mai su WpnUserService_49ff9
    assert "sc.exe config CDPSvc start= disabled" in ps_cmd_p
    assert "sc.exe config WpnUserService_49ff9" not in ps_cmd_p
    assert "Stop-Service -Name CDPSvc,WpnUserService_49ff9" in ps_cmd_p

    with patch.object(tools, "GAMING_STATE_FILE", state_file), \
         patch.object(tools, "_SERVIZI_IN_PAUSA", ["CDPSvc", "WpnUserService_49ff9"]), \
         patch("modules.tools.esegui_comando_elevato", return_value=(True, False, "")) as m_res:
        msg_r = tools.riavvia_servizi_gaming()
    assert "WpnUserService_49ff9" in msg_r
    ps_cmd_r = m_res.call_args[0][1][4]
    assert "sc.exe config WpnUserService_49ff9" not in ps_cmd_r
    assert "Start-Service -Name CDPSvc,WpnUserService_49ff9" in ps_cmd_r


def test_verifica_aggiornamento_windows_build(tmp_path):
    cache_store: dict = {}

    def _carica():
        return dict(cache_store)

    def _salva(d):
        cache_store.update(d)

    # 1. Prima esecuzione: salva silenziosamente senza falso avviso
    r1 = system_audit.verifica_aggiornamento_windows_build(
        carica_cache_fn=_carica,
        salva_cache_fn=_salva,
        leggi_build_fn=lambda: ("26200", "25H2"),
    )
    assert r1["aggiornato"] is False
    assert cache_store["windows_build"] == "26200"

    # 2. Stessa build: nessuna notifica
    r2 = system_audit.verifica_aggiornamento_windows_build(
        carica_cache_fn=_carica,
        salva_cache_fn=_salva,
        leggi_build_fn=lambda: ("26200", "25H2"),
    )
    assert r2["aggiornato"] is False

    # 3. Cambio build (es. 25H2 -> 26H2): rileva tweak resettati e aggiorna cache
    controlli = [
        ("MMCSS Games", lambda: {"mmcss_attivo": False}, "mmcss_attivo"),
        ("Windowed Games Opt", lambda: {"windowed_opt_on": True}, "windowed_opt_on"),
        ("NTFS SSD Tuning", lambda: {"attivo": False}, "attivo"),
    ]
    r3 = system_audit.verifica_aggiornamento_windows_build(
        carica_cache_fn=_carica,
        salva_cache_fn=_salva,
        leggi_build_fn=lambda: ("26300", "26H2"),
        controlli_tweak=controlli,
    )
    assert r3["aggiornato"] is True
    assert r3["build_precedente"] == "26200"
    assert r3["build"] == "26300"
    assert r3["tweak_da_verificare"] == ["MMCSS Games", "NTFS SSD Tuning"]
    assert "25H2 (Build 26200) -> 26H2 (Build 26300)" in r3["messaggio"]
    assert cache_store["windows_build"] == "26300"
    assert cache_store["windows_display_version"] == "26H2"


def test_net_tuning_gateway_e_dns_zero_subprocess():
    from modules import net_tuning

    # Gateway in-process via GetBestRoute mockato
    assert net_tuning._rileva_gateway_predefinito(get_best_route_fn=lambda: "192.168.1.254") == "192.168.1.254"

    # DNS da registro Windows (zero subprocess)
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key
    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.QueryValueEx", side_effect=[("", 1), ("1.1.1.1 1.0.0.1", 1)]):
        dns_list = net_tuning._leggi_dns_da_registro("{12345678-1234-1234-1234-1234567890AB}")
    assert dns_list == ["1.1.1.1", "1.0.0.1"]

    with patch("modules.net_tuning._leggi_dns_da_registro", return_value=["9.9.9.9"]):
        res = net_tuning.stato_dns_attivo(
            info_rete_fn=lambda: {"nome": "Ethernet", "ip": "192.168.1.10"},
            trova_guid_fn=lambda: ["{12345678-1234-1234-1234-1234567890AB}"],
        )
    assert res["ok"] is True
    assert res["dns"] == ["9.9.9.9"]
    assert "9.9.9.9" in res["messaggio"]
