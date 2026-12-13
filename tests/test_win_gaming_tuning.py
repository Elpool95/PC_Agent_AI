# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

from unittest.mock import patch

from modules import win_gaming_tuning as wgt


def test_stato_mmcss_games_e_core_parking():
    def _fake_reg(_hive, _subkey, nome):
        return {
            "GPU Priority": 8,
            "Priority": 6,
            "Scheduling Category": "High",
            "SFIO Priority": "High",
        }.get(nome)

    fake_powercfg = "Indice impostazione alimentazione CA corrente: 0x00000064\n"
    with patch.object(wgt, "_leggi_reg_valore", side_effect=_fake_reg), \
         patch("subprocess.check_output", return_value=fake_powercfg):
        st = wgt.stato_mmcss_games_e_core_parking()

    assert st["mmcss_attivo"] is True
    assert st["core_parking_off"] is True
    assert st["cpmincores_ac"] == 100
    assert st["attivo"] is True


def test_stato_gamedvr_e_mpo():
    def _fake_reg(_hive, _subkey, nome):
        return {
            "GameDVR_Enabled": 0,
            "AppCaptureEnabled": 0,
            "OverlayTestMode": 5,
        }.get(nome)

    with patch.object(wgt, "_leggi_reg_valore", side_effect=_fake_reg):
        st = wgt.stato_gamedvr_e_mpo()

    assert st["gamedvr_off"] is True
    assert st["mpo_disabilitato"] is True


def test_pulizia_descrizione_pci_e_stato_aggregato():
    assert wgt._pulizia_descrizione_pci("@oem12.inf,%nvidia%;NVIDIA GeForce RTX 3070") == "NVIDIA GeForce RTX 3070"
    assert wgt._pulizia_descrizione_pci("") == "Dispositivo PCI"

    with patch.object(wgt, "stato_mmcss_games_e_core_parking", return_value={
        "attivo": True, "mmcss_attivo": True, "core_parking_off": True, "cpmincores_ac": 100,
        "gpu_priority": 8, "priority": 6, "scheduling_category": "High", "sfio_priority": "High",
    }), patch.object(wgt, "stato_gamedvr_e_mpo", return_value={
        "gamedvr_off": True, "gamedvr_enabled": 0, "app_capture_enabled": 0,
        "mpo_disabilitato": False, "overlay_test_mode": None,
    }), patch.object(wgt, "stato_msi_mode_dispositivi", return_value={
        "gpu": [{"nome": "RTX 3070", "msi_attivo": True, "msi_valore": 1, "pci_id": "VEN_10DE"}],
        "nic": [{"nome": "Realtek GbE", "msi_attivo": True, "msi_valore": 1, "pci_id": "VEN_10EC"}],
        "tutti_ottimizzati": True,
        "riepilogo": "GPU MSI: 1/1 | NIC MSI: 1/1",
    }):
        agg = wgt.stato_win_gaming_tuning()

    assert agg["attivo"] is True
    assert agg["msi_ottimizzato"] is True
    assert "GPU MSI: 1/1" in agg["msi_riepilogo"]


def test_attiva_ripristina_win_gaming_e_toggle_mpo(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")

    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch.object(wgt, "stato_mmcss_games_e_core_parking", return_value={
             "attivo": False, "mmcss_attivo": False, "core_parking_off": False, "cpmincores_ac": 5,
             "gpu_priority": 8, "priority": 2, "scheduling_category": "Medium", "sfio_priority": "Normal",
         }), \
         patch.object(wgt, "stato_gamedvr_e_mpo", return_value={
             "gamedvr_off": False, "gamedvr_enabled": 1, "app_capture_enabled": 1,
             "mpo_disabilitato": False, "overlay_test_mode": None,
         }), \
         patch.object(wgt, "_imposta_gamedvr_hkcu") as mock_dvr, \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        msg_on = wgt.attiva_win_gaming_tuning(disabilita_mpo=True)
        assert "attivato" in msg_on.lower()
        assert "mpo off" in msg_on.lower()
        mock_dvr.assert_called_once_with(abilita=False)
        cmd_on = mock_uac.call_args[0][3]
        # Regressione: nessuna virgoletta doppia interna non escapata dentro -Command "..."
        assert cmd_on.count('"') == 2
        assert "CPMINCORES 100" in cmd_on
        assert "GPU Priority" in cmd_on
        assert "Win32PrioritySeparation" in cmd_on
        assert "SystemResponsiveness" in cmd_on
        assert "PowerThrottlingOff" in cmd_on
        assert "OverlayTestMode" in cmd_on

        msg_off = wgt.ripristina_win_gaming_tuning()
        assert "ripristinato" in msg_off.lower()
        cmd_off = mock_uac.call_args[0][3]
        assert cmd_off.count('"') == 2
        assert "CPMINCORES 5" in cmd_off
        assert "Win32PrioritySeparation" in cmd_off
        assert "SystemResponsiveness" in cmd_off
        assert "delete 'HKLM\\" in cmd_off

    # UAC annullato + eccezione + toggle_mpo_windows
    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in wgt.attiva_win_gaming_tuning().lower()
        assert "annullato" in wgt.ripristina_win_gaming_tuning().lower()
        assert "annullata" in wgt.toggle_mpo_windows(True).lower()

    with patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_mpo:
        assert "disabilitato" in wgt.toggle_mpo_windows(True).lower()
        assert mock_mpo.call_args[0][3].count('"') == 2
        assert "riabilitato" in wgt.toggle_mpo_windows(False).lower()
        assert mock_mpo.call_args[0][3].count('"') == 2


def test_stato_attiva_ripristina_ram_windows_lite(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")

    def _fake_reg_on(_hive, subkey, nome):
        if "Chrome" in str(subkey):
            return {"HighEfficiencyModeEnabled": 1, "BackgroundModeEnabled": 0}.get(nome)
        return {
            "TaskbarDa": 0,
            "GlobalUserDisabled": 1,
            "BackgroundAppGlobalToggle": 0,
            "IsDynamicSearchBoxEnabled": 0,
            "DisableSearchBoxSuggestions": 1,
            "AllowNewsAndInterests": 0,
            "StartupBoostEnabled": 0,
            "BackgroundModeEnabled": 0,
            "SleepingTabsEnabled": 1,
        }.get(nome)

    with patch.object(wgt, "_leggi_reg_valore", side_effect=_fake_reg_on):
        st = wgt.stato_ram_windows_lite()
    assert st["attivo"] is True
    assert st["widgets_off"] is True
    assert st["bg_apps_off"] is True
    assert st["search_lite"] is True
    assert st["edge_preload_off"] is True
    assert st["browser_memory_saver"] is True

    # Attivazione solo HKCU (zero UAC)
    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch.object(wgt, "_leggi_reg_valore", return_value=1), \
         patch.object(wgt, "_scrivi_hkcu_dword") as mock_hkcu, \
         patch.object(wgt, "_chiudi_bloat_ram_safe", return_value=2):
        msg_hkcu = wgt.attiva_ram_windows_lite(includi_policy_sistema=False)
    assert "zero uac" in msg_hkcu.lower()
    assert "chiusi 2" in msg_hkcu.lower()
    assert mock_hkcu.call_count >= 5

    # Attivazione completa HKCU + Policy HKLM (1 UAC) e ripristino
    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch.object(wgt, "_scrivi_hkcu_dword"), \
         patch.object(wgt, "_chiudi_bloat_ram_safe", return_value=1), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        msg_full = wgt.attiva_ram_windows_lite(includi_policy_sistema=True)
        assert "policy hklm" in msg_full.lower()
        cmd_on = mock_uac.call_args[0][3]
        assert cmd_on.count('"') == 2
        assert "AllowNewsAndInterests" in cmd_on
        assert "StartupBoostEnabled" in cmd_on
        assert "HighEfficiencyModeEnabled" in cmd_on
        assert "SleepingTabsEnabled" in cmd_on

        msg_rest = wgt.ripristina_ram_windows_lite()
        assert "ripristinato" in msg_rest.lower()
        cmd_off = mock_uac.call_args[0][3]
        assert cmd_off.count('"') == 2

    # UAC annullato su Policy HKLM
    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch.object(wgt, "_scrivi_hkcu_dword"), \
         patch.object(wgt, "_chiudi_bloat_ram_safe", return_value=0), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullate" in wgt.attiva_ram_windows_lite(includi_policy_sistema=True).lower()
        assert "annullata" in wgt.ripristina_ram_windows_lite().lower()


def test_riduci_working_set_background_protegge_processi():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    p_prot = SimpleNamespace(info={"pid": 100, "name": "vgc.exe", "memory_info": SimpleNamespace(rss=100 * 1024 * 1024)})
    p_sys = SimpleNamespace(info={"pid": 200, "name": "explorer.exe", "memory_info": SimpleNamespace(rss=200 * 1024 * 1024)})
    p_game = SimpleNamespace(info={"pid": 250, "name": "cs2.exe", "memory_info": SimpleNamespace(rss=2500 * 1024 * 1024)})
    p_bg = MagicMock()
    p_bg.info = {"pid": 300, "name": "somebgapp.exe", "memory_info": SimpleNamespace(rss=100 * 1024 * 1024)}
    p_bg.memory_info.return_value = SimpleNamespace(rss=40 * 1024 * 1024)
    p_discord = MagicMock()
    p_discord.info = {"pid": 350, "name": "Discord.exe", "memory_info": SimpleNamespace(rss=200 * 1024 * 1024)}
    p_discord.memory_info.return_value = SimpleNamespace(rss=100 * 1024 * 1024)

    with patch("psutil.process_iter", return_value=[p_prot, p_sys, p_game, p_bg, p_discord]), \
         patch("ctypes.windll.kernel32.OpenProcess", return_value=999) as mock_open, \
         patch("ctypes.windll.psapi.EmptyWorkingSet", return_value=1), \
         patch("ctypes.windll.kernel32.CloseHandle"):
        res = wgt.riduci_working_set_background(min_rss_mb=25)

    assert res["processi_ottimizzati"] == 2
    assert res["mb_recuperati"] == 160.0
    assert [c.args for c in mock_open.call_args_list] == [(0x0500, False, 300), (0x0500, False, 350)]


def test_core_parking_win32_e_stato_senza_msi():
    # Verifica lettura nativa Win32 powrprof.dll senza errori su Windows
    val_win32 = wgt._leggi_core_parking_ac_win32()
    assert val_win32 is None or (isinstance(val_win32, int) and 0 <= val_win32 <= 100)

    # Verifica che includi_msi=False salti completamente la scansione PCI del Registro
    with patch("modules.win_gaming_tuning.stato_mmcss_games_e_core_parking", return_value={
             "attivo": True, "mmcss_attivo": True, "core_parking_off": True, "cpmincores_ac": 100
         }), \
         patch("modules.win_gaming_tuning.stato_gamedvr_e_mpo", return_value={
             "gamedvr_off": True, "mpo_disabilitato": False
         }), \
         patch("modules.win_gaming_tuning.stato_msi_mode_dispositivi") as mock_msi:
        st = wgt.stato_win_gaming_tuning(includi_msi=False)
    assert st["attivo"] is True
    assert st["msi_ottimizzato"] is False
    mock_msi.assert_not_called()

    # Verifica scansione reale sola-lettura MSI Mode PCI
    msi_res = wgt.stato_msi_mode_dispositivi()
    assert isinstance(msi_res["gpu"], list)
    assert isinstance(msi_res["nic"], list)
    assert isinstance(msi_res["riepilogo"], str)


def test_game_mode_windows_attiva_e_ripristina(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    assert wgt._aggiorna_dx_global_settings("VRROptimizeEnable=1;", 1) == "VRROptimizeEnable=1;SwapEffectUpgradeEnable=1;"
    assert wgt._aggiorna_dx_global_settings("SwapEffectUpgradeEnable=0;VRROptimizeEnable=1;", 1) == "VRROptimizeEnable=1;SwapEffectUpgradeEnable=1;"

    reg_store = {
        "AutoGameModeEnabled": 0,
        "DirectXUserGlobalSettings": "VRROptimizeEnable=1;",
    }

    def _fake_read(_hive, _subkey, name):
        return reg_store.get(name)

    def _fake_write_dword(_subkey, name, val):
        if val is None:
            reg_store.pop(name, None)
        else:
            reg_store[name] = val

    def _fake_write_sz(_subkey, name, val):
        if val is None:
            reg_store.pop(name, None)
        else:
            reg_store[name] = val

    with patch("modules.win_gaming_tuning.GAMING_STATE_FILE", state_file), \
         patch("modules.win_gaming_tuning._leggi_reg_valore", side_effect=_fake_read), \
         patch("modules.win_gaming_tuning._scrivi_hkcu_dword", side_effect=_fake_write_dword), \
         patch("modules.win_gaming_tuning._scrivi_hkcu_sz", side_effect=_fake_write_sz):
        st0 = wgt.stato_game_mode_windows()
        assert st0["attivo"] is False
        assert st0["game_mode_on"] is False
        assert st0["windowed_opt_on"] is False

        msg_on = wgt.attiva_game_mode_windows()
        assert "attivati" in msg_on.lower()
        st1 = wgt.stato_game_mode_windows()
        assert st1["attivo"] is True
        assert "VRROptimizeEnable=1" in reg_store["DirectXUserGlobalSettings"]

        msg_off = wgt.ripristina_game_mode_windows()
        assert "ripristinati" in msg_off.lower()
        assert reg_store["AutoGameModeEnabled"] == 0
        assert reg_store["DirectXUserGlobalSettings"] == "VRROptimizeEnable=1;"


def test_efficiency_mode_ecoqos_e_self_trim():
    # PID sistema/non valido -> False
    assert wgt.imposta_efficiency_mode_processo(0, True) is False
    assert wgt.imposta_efficiency_mode_processo(4, True) is False

    # Verifica chiamata Win32 SetProcessInformation con ProcessPowerThrottling=4
    with patch("ctypes.windll.kernel32.OpenProcess", return_value=777) as m_open, \
         patch("ctypes.windll.kernel32.SetProcessInformation", return_value=1) as m_set, \
         patch("ctypes.windll.kernel32.CloseHandle") as m_close:
        assert wgt.imposta_efficiency_mode_processo(1234, abilita=True) is True
        assert wgt.imposta_efficiency_mode_processo(1234, abilita=False) is True
        assert m_open.call_count == 2
        assert m_set.call_count == 2
        assert m_set.call_args[0][1] == 4
        assert m_close.call_count == 2

    # Verifica auto-trim Working Set processo corrente
    with patch("ctypes.windll.kernel32.GetCurrentProcess", return_value=999), \
         patch("ctypes.windll.psapi.EmptyWorkingSet", return_value=1) as m_empty:
        assert wgt.riduci_working_set_corrente() is True
        m_empty.assert_called_once_with(999)


def test_componenti_background_uwp_mai_e_ripristino(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    pkg_phone = "Microsoft.YourPhone_8wekyb3d8bbwe"
    pkg_cross = "MicrosoftWindows.CrossDevice_cw5n1h2txyewy"
    presenti = {pkg_phone, pkg_cross, "Microsoft.SecHealthUI_8wekyb3d8bbwe"}
    reg_store: dict[tuple[str, str], int] = {}

    def _fake_read(_hive, subkey, name):
        return reg_store.get((subkey, name))

    def _fake_write(_subkey, name, val):
        if val is None:
            reg_store.pop((_subkey, name), None)
        else:
            reg_store[(_subkey, name)] = val

    with patch("modules.win_gaming_tuning.GAMING_STATE_FILE", state_file), \
         patch("modules.win_gaming_tuning._elenca_subkeys_bg_apps_hkcu", return_value=presenti), \
         patch("modules.win_gaming_tuning._leggi_reg_valore", side_effect=_fake_read), \
         patch("modules.win_gaming_tuning._scrivi_hkcu_dword", side_effect=_fake_write), \
         patch("modules.win_gaming_tuning._chiudi_bloat_ram_safe", return_value=1):
        st0 = wgt.stato_componenti_background_uwp()
        assert st0["totale_presenti"] == 2
        assert st0["tutti_su_mai"] is False

        msg_on = wgt.imposta_componenti_background_mai()
        assert "2 componenti aggiornati" in msg_on
        # SecHealthUI non deve MAI essere toccato
        assert all("SecHealthUI" not in k[0] for k in reg_store)

        st1 = wgt.stato_componenti_background_uwp()
        assert st1["tutti_su_mai"] is True
        assert len(st1["su_mai"]) == 2

        msg_off = wgt.ripristina_componenti_background_uwp()
        assert "2 componenti" in msg_off
        assert reg_store == {}
        assert wgt.stato_componenti_background_uwp()["tutti_su_mai"] is False


def test_defender_scan_tuning_attiva_e_ripristina(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")

    with patch("modules.win_gaming_tuning._leggi_reg_valore", side_effect=[None, None, None]):
        st0 = wgt.stato_defender_scan_tuning()
    assert st0["attivo"] is False
    assert st0["scan_avg_cpu_load_factor"] == 50
    assert st0["scan_only_if_idle"] is True

    with patch("modules.win_gaming_tuning._leggi_reg_valore", side_effect=[20, 1, 1]):
        st1 = wgt.stato_defender_scan_tuning()
    assert st1["attivo"] is True

    # Attivazione con clamp sicuro (5 -> 10) e snapshot salvato
    with patch("modules.win_gaming_tuning.GAMING_STATE_FILE", state_file), \
         patch("modules.win_gaming_tuning._leggi_reg_valore", side_effect=[50, 1, 0]), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as m_uac:
        msg_on = wgt.attiva_defender_scan_tuning(max_cpu_pct=5)
    assert "10%" in msg_on
    assert "-ScanAvgCPULoadFactor 10 -ScanOnlyIfIdleEnabled $true" in m_uac.call_args[0][3]

    # Ripristino dallo snapshot (torna a 50%)
    with patch("modules.win_gaming_tuning.GAMING_STATE_FILE", state_file), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as m_uac2:
        msg_off = wgt.ripristina_defender_scan_tuning()
    assert "50%" in msg_off
    assert "-ScanAvgCPULoadFactor 50 -ScanOnlyIfIdleEnabled $true" in m_uac2.call_args[0][3]

    # UAC annullato
    with patch("modules.win_gaming_tuning.GAMING_STATE_FILE", state_file), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in wgt.attiva_defender_scan_tuning().lower()
        assert "annullato" in wgt.ripristina_defender_scan_tuning().lower()


def test_win_gaming_tuning_zero_uac_quando_admin(tmp_path):
    from types import SimpleNamespace
    state_file = str(tmp_path / "gaming_state.json")

    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch.object(wgt, "_e_amministratore", return_value=True), \
         patch.object(wgt, "_leggi_reg_valore", return_value=1), \
         patch.object(wgt, "stato_gamedvr_e_mpo", return_value={
             "gamedvr_off": False, "gamedvr_enabled": 1, "app_capture_enabled": 1,
             "mpo_disabilitato": False, "overlay_test_mode": None,
         }), \
         patch.object(wgt, "_imposta_gamedvr_hkcu"), \
         patch.object(wgt, "_scrivi_hkcu_dword"), \
         patch.object(wgt, "_chiudi_bloat_ram_safe", return_value=0), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as mock_run, \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        msg_wg = wgt.attiva_win_gaming_tuning()
        msg_mpo = wgt.toggle_mpo_windows(True)
        msg_ram = wgt.attiva_ram_windows_lite(includi_policy_sistema=True)
        msg_def = wgt.attiva_defender_scan_tuning(20)

    assert "zero uac" in msg_wg.lower()
    assert "zero uac" in msg_mpo.lower()
    assert "zero uac" in msg_ram.lower()
    assert "zero uac" in msg_def.lower()
    mock_uac.assert_not_called()
    assert mock_run.call_count == 4


def test_auto_game_boost_sicuro_esclude_anticheat():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import psutil

    wgt._BOOSTED_GAME_PIDS.clear()
    fake_procs = [
        SimpleNamespace(info={"pid": 1111, "name": "cs2.exe", "exe": r"C:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"}),
        SimpleNamespace(info={"pid": 2222, "name": "vgc.exe", "exe": r"C:\Program Files\Riot Vanguard\vgc.exe"}),
        SimpleNamespace(info={"pid": 3333, "name": "steamwebhelper.exe", "exe": r"C:\Program Files (x86)\Steam\bin\cef\steamwebhelper.exe"}),
        SimpleNamespace(info={"pid": 4444, "name": "crashhandler.exe", "exe": r"C:\SteamLibrary\steamapps\common\Game\crashhandler.exe"}),
    ]
    mock_proc_obj = MagicMock()
    with patch("psutil.process_iter", return_value=fake_procs):
        trovati = wgt.rileva_processi_gioco_attivi()
    assert [g["name"] for g in trovati] == ["cs2.exe"]

    with patch("psutil.process_iter", return_value=fake_procs), \
         patch("psutil.Process", return_value=mock_proc_obj) as mock_ps_proc, \
         patch.object(wgt, "imposta_efficiency_mode_processo") as mock_eco:
        res_on = wgt.applica_boost_processi_gioco(True)
    assert res_on["nuovi"] == ["cs2.exe"]
    assert "cs2.exe" in res_on["messaggio"]
    mock_ps_proc.assert_called_once_with(1111)
    mock_proc_obj.nice.assert_called_with(psutil.HIGH_PRIORITY_CLASS)
    mock_eco.assert_called_once_with(1111, abilita=False)

    with patch("psutil.Process", return_value=mock_proc_obj):
        res_off = wgt.applica_boost_processi_gioco(False)
    assert res_off["ripristinati"] == 1
    mock_proc_obj.nice.assert_called_with(psutil.NORMAL_PRIORITY_CLASS)
    assert wgt._BOOSTED_GAME_PIDS == {}


def test_win11_timer_ignore_procthrottlemax_e_mouse_accel():
    with patch("ctypes.windll.kernel32.GetCurrentProcess", return_value=888), \
         patch("ctypes.windll.kernel32.SetProcessInformation", return_value=1) as m_set:
        assert wgt.imposta_ignore_timer_resolution_corrente(True) is True
        assert wgt.imposta_ignore_timer_resolution_corrente(False) is True
        assert m_set.call_count == 2

    max_cpu = wgt.leggi_max_processor_state_ac_win32()
    assert max_cpu is None or (isinstance(max_cpu, int) and 0 <= max_cpu <= 100)


def test_ottimizza_cpu_background_dinamico_attiva_e_ripristina():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import psutil

    wgt._DYNAMIC_THROTTLED_PIDS.clear()
    wgt._BOOSTED_GAME_PIDS.clear()
    p_game = SimpleNamespace(info={"pid": 1001, "name": "cs2.exe", "cpu_percent": 45.0, "memory_info": SimpleNamespace(rss=2 * 1024**3)})
    p_prot = SimpleNamespace(info={"pid": 1002, "name": "vgc.exe", "cpu_percent": 8.0, "memory_info": SimpleNamespace(rss=50 * 1024**2)})
    p_hog = SimpleNamespace(info={"pid": 1003, "name": "rgb_updater.exe", "cpu_percent": 6.5, "memory_info": SimpleNamespace(rss=200 * 1024**2)})

    mock_hog_proc = MagicMock()
    mock_hog_proc.nice.return_value = psutil.NORMAL_PRIORITY_CLASS

    with patch.object(wgt, "_pid_finestra_attiva", return_value=0), \
         patch("psutil.process_iter", return_value=[p_game, p_prot, p_hog]), \
         patch("psutil.Process", return_value=mock_hog_proc) as mock_ps_proc, \
         patch.object(wgt, "imposta_efficiency_mode_processo") as mock_eco:
        res_on = wgt.ottimizza_cpu_background_dinamico(True)

    assert res_on["nuovi"] == ["rgb_updater.exe"]
    assert 1003 in wgt._DYNAMIC_THROTTLED_PIDS
    mock_ps_proc.assert_called_once_with(1003)
    mock_hog_proc.nice.assert_any_call(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    mock_eco.assert_called_once_with(1003, abilita=True)

    with patch("psutil.Process", return_value=mock_hog_proc), \
         patch.object(wgt, "imposta_efficiency_mode_processo") as mock_eco_off:
        res_off = wgt.ottimizza_cpu_background_dinamico(False)

    assert res_off["ripristinati"] == 1
    assert wgt._DYNAMIC_THROTTLED_PIDS == {}
    mock_hog_proc.nice.assert_any_call(psutil.NORMAL_PRIORITY_CLASS)
    mock_eco_off.assert_called_once_with(1003, abilita=False)

    mouse_acc = wgt.leggi_accelerazione_mouse_windows()
    assert mouse_acc is None or isinstance(mouse_acc, bool)


def test_defender_low_cpu_priority_ed_esclusioni_dast(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    game_dir = tmp_path / "SteamLibrary"
    game_dir.mkdir()

    # DAST: radice disco, cartelle di sistema protette, path traversal, metacaratteri shell, cartella inesistente
    for bad in ("C:\\", "C:\\Windows", "C:\\Windows\\System32", "D:\\Games;calc", "..\\secret", str(tmp_path / "missing")):
        msg_bad = wgt.aggiungi_esclusione_defender(bad, state_file=state_file)
        assert "non valid" in msg_bad.lower() or "bloccata" in msg_bad.lower() or "radice" in msg_bad.lower() or "non trovata" in msg_bad.lower()

    # Aggiunta valida + lettura stato + rimozione
    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")) as m_add:
        msg_ok = wgt.aggiungi_esclusione_defender(str(game_dir), state_file=state_file)
    assert "aggiunta" in msg_ok.lower()
    assert "-EncodedCommand" in m_add.call_args[0][1]

    with patch("subprocess.check_output", return_value=f"{game_dir}\n"):
        st = wgt.stato_esclusioni_defender(state_file=state_file)
    assert str(game_dir) in st["esclusioni_attive"]
    assert str(game_dir) in st["aggiunte_da_agent"]

    with patch("modules.state_store.esegui_comando_elevato", return_value=(True, True, "")):
        msg_rem = wgt.rimuovi_esclusione_defender(str(game_dir), state_file=state_file)
    assert "rimossa" in msg_rem.lower()
    assert wgt.stato_esclusioni_defender(state_file=state_file)["aggiunte_da_agent"] == []

    # EnableLowCpuPriority in attiva_defender_scan_tuning
    with patch.object(wgt, "GAMING_STATE_FILE", state_file), \
         patch.object(wgt, "_leggi_reg_valore", return_value=None), \
         patch.object(wgt, "_esegui_ps_elevato", return_value=(True, False, "")) as m_ps:
        msg_def = wgt.attiva_defender_scan_tuning(15)
    assert "priorità cpu bassa" in msg_def.lower()
    assert "-EnableLowCpuPriority $true" in m_ps.call_args[0][0][0]


def test_memory_compression_snapshot_e_islc_dinamico(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from config import settings as cfg
    from modules import islc_memory

    # 1. Memory Compression: blocco su < 16 GB RAM, consentito su >= 16 GB RAM
    with patch("psutil.virtual_memory", return_value=SimpleNamespace(total=8 * 1024**3)), \
         patch("subprocess.check_output", return_value="True"):
        st_low = wgt.stato_memory_compression()
        assert st_low["attiva"] is True
        assert st_low["consiglia_disabilita"] is False
        assert "bloccata" in wgt.imposta_memory_compression(False).lower()

    state_file = str(tmp_path / "gaming_state.json")
    with patch("psutil.virtual_memory", return_value=SimpleNamespace(total=24 * 1024**3)), \
         patch("subprocess.check_output", return_value="True"), \
         patch("modules.state_store.esegui_comando_elevato", return_value=(True, False, "")):
        st_hi = wgt.stato_memory_compression()
        assert st_hi["consiglia_disabilita"] is True
        assert "disabilitata" in wgt.imposta_memory_compression(False, state_file=state_file).lower()
        assert "riattivata" in wgt.imposta_memory_compression(True, state_file=state_file).lower()

    # 2. Single-pass process snapshot (1 sola iterazione per boost + dynamic throttle)
    p_game = SimpleNamespace(info={"pid": 2001, "name": "cs2.exe", "exe": "C:\\Games\\cs2.exe", "cpu_percent": 50.0, "memory_info": SimpleNamespace(rss=2 * 1024**3)})
    with patch("psutil.process_iter", return_value=[p_game]) as m_iter:
        snap = wgt.cattura_snapshot_processi()
        assert len(snap) == 1
        m_iter.assert_called_once()

    # 3. ISLC_PURGE_IGNORE_FREE_RAM legge soglie dinamiche da config.settings
    purged = []
    stop_ev = MagicMock()
    stop_ev.wait.side_effect = [False, True]
    with patch.object(cfg, "ISLC_STANDBY_THRESHOLD_MB", 512), \
         patch.object(cfg, "ISLC_FREE_THRESHOLD_MB", 512), \
         patch.object(cfg, "ISLC_PURGE_IGNORE_FREE_RAM", True), \
         patch("threading.Event", return_value=stop_ev), \
         patch("threading.Thread") as m_th:
        m_th.side_effect = lambda target, daemon: SimpleNamespace(start=target, is_alive=lambda: True)
        ok_islc = islc_memory.avvia_guardiano_islc(
            is_admin_fn=lambda: True,
            leggi_fn=lambda: {"standby_mb": 2000, "free_mb": 12000},
            svuota_fn=lambda: purged.append(True) or True,
        )
    assert ok_islc is True
    assert purged == [True]
    islc_memory.ferma_guardiano_islc()







