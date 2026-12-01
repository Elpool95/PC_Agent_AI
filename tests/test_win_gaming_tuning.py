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
        assert "OverlayTestMode" in cmd_on

        msg_off = wgt.ripristina_win_gaming_tuning()
        assert "ripristinato" in msg_off.lower()
        cmd_off = mock_uac.call_args[0][3]
        assert cmd_off.count('"') == 2
        assert "CPMINCORES 5" in cmd_off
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
