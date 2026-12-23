# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Test unitari per le funzionalità ispirate a WinUtil 2026 (Winget, Export/Import Settings, Win11 Tweaks, Ibernazione)."""

import json
import os
from unittest.mock import MagicMock, patch

from config import settings as cfg
from modules import gui_actions, process_tools, storage_tools, win_gaming_tuning, winget_tools


def test_export_import_user_settings_json(tmp_path):
    dest = tmp_path / "profile.json"
    ok_exp, msg_exp = cfg.esporta_user_settings_json(str(dest), {"CPU_WARN": 68, "GAMING_DISABLE_MOUSE_ACCEL": True})
    assert ok_exp is True
    assert "profile.json" in msg_exp

    raw = json.loads(dest.read_text(encoding="utf-8"))
    assert raw["app"] == "PC Agent AI"
    assert "GEMINI_API_KEY" not in json.dumps(raw)
    assert raw["settings"]["CPU_WARN"] == 68
    assert raw["settings"]["GAMING_DISABLE_MOUSE_ACCEL"] is True

    ok_imp, puliti, _ = cfg.importa_user_settings_json(str(dest))
    assert ok_imp is True
    assert puliti["CPU_WARN"] == 68
    assert puliti["GAMING_DISABLE_MOUSE_ACCEL"] is True


def test_import_user_settings_invalid_file(tmp_path):
    ok, _, msg = cfg.importa_user_settings_json(str(tmp_path / "missing.json"))
    assert ok is False
    assert "non trovato" in msg.lower()

    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    ok2, _, msg2 = cfg.importa_user_settings_json(str(bad))
    assert ok2 is False
    assert "non valido" in msg2.lower()


def test_winget_upgrade_and_security_validation():
    sample_out = (
        "Name                         Id                          Version   Available  Source\n"
        "-----------------------------------------------------------------------------------\n"
        "Microsoft .NET Runtime 8.0   Microsoft.DotNet.Runtime.8  8.0.10    8.0.11     winget\n"
        "7-Zip                        7zip.7zip                   24.08     24.09      winget\n"
    )
    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools._esegui_winget", return_value=(0, sample_out)):
        res = winget_tools.elenca_aggiornamenti_winget()
        assert res["disponibile"] is True
        assert res["totale"] == 2
        assert res["runtime_gaming"] == 1

    # Blocca tentativi di command injection nell'ID pacchetto
    with patch("modules.winget_tools.winget_disponibile", return_value=True):
        err = winget_tools.aggiorna_app_winget("7zip.7zip & calc.exe")
        assert "non valido" in err.lower()


def test_winget_debloat_allowlist_enforcement():
    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools._esegui_winget") as mock_run:
        res_block = winget_tools.rimuovi_bloatware_winget("Microsoft.WindowsStore_8wekyb3d8bbwe")
        assert "bloccata" in res_block.lower()
        mock_run.assert_not_called()

        mock_run.return_value = (0, "Successfully uninstalled")
        res_ok = winget_tools.rimuovi_bloatware_winget("Microsoft.BingNews_8wekyb3d8bbwe")
        assert "rimosso" in res_ok.lower()
        mock_run.assert_called_once()


def test_winget_list_bloatware():
    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools._esegui_winget", return_value=(0, "Microsoft.BingNews_8wekyb3d8bbwe\n7zip.7zip")):
        found = winget_tools.elenca_bloatware_installato()
        assert len(found) == 1
        assert found[0]["id"] == "Microsoft.BingNews_8wekyb3d8bbwe"


def test_mouse_accel_toggle_and_ux_tweaks():
    mock_user32 = MagicMock()
    mock_user32.SystemParametersInfoW.return_value = 1
    with patch("modules.win_gaming_tuning.os.name", "nt"), \
         patch("modules.win_gaming_tuning.ctypes.windll", create=True) as mock_windll, \
         patch("modules.win_gaming_tuning.leggi_accelerazione_mouse_windows", return_value=True):
        mock_windll.user32 = mock_user32
        ok, prev = win_gaming_tuning.imposta_accelerazione_mouse_windows(False)
        assert ok is True
        assert prev is True

    with patch("modules.win_gaming_tuning.os.name", "nt"), \
         patch("modules.win_gaming_tuning._scrivi_hkcu_dword") as mock_write:
        msg = win_gaming_tuning.imposta_taskbar_end_task(True)
        assert "attivato" in msg.lower()
        mock_write.assert_called_once()


def test_hibernation_status_and_toggle():
    with patch("modules.storage_tools.os.path.exists", return_value=True), \
         patch("modules.storage_tools.os.path.getsize", return_value=8 * (1024 ** 3)):
        st = storage_tools.stato_ibernazione()
        assert st["hiberfil_presente"] is True
        assert st["hiberfil_gb"] == 8.0

    with patch("modules.storage_tools.stato_ibernazione", return_value={"hiberfil_gb": 8.0}), \
         patch("modules.storage_tools._esegui_fsutil_batch", return_value=(True, False, "")):
        msg = storage_tools.imposta_ibernazione(False)
        assert "disattivata" in msg.lower()
        assert "8.00 gb" in msg.lower()


def test_process_tools_security_guard():
    res_meta = process_tools.termina_processo("notepad.exe & calc")
    assert "valido" in res_meta.lower()
    res_sys = process_tools.termina_processo("svchost.exe")
    assert "bloccata" in res_sys.lower()


def test_gui_actions_winget_and_hiberfil():
    fake_gui = MagicMock()
    fake_gui.dischi_info_hw = None
    fake_gui.root.after.side_effect = lambda _ms, fn, *a: fn(*a)
    fake_gui._chiedi_conferma_utente.return_value = True

    with patch("modules.gui_actions.tools.winget_disponibile", return_value=True), \
         patch("modules.gui_actions.tools.elenca_aggiornamenti_winget", return_value={
             "disponibile": True, "totale": 1, "runtime_gaming": 1,
             "aggiornamenti": [{"nome": ".NET 8", "id": "Microsoft.DotNet.Runtime.8", "versione": "8.0.10", "disponibile": "8.0.11", "runtime_gaming": True}],
         }), \
         patch("modules.gui_actions.tools.elenca_bloatware_installato", return_value=[]), \
         patch("modules.gui_actions.tools.aggiorna_app_winget", return_value="Aggiornamento ok") as mock_up:
        gui_actions.azione_winget_locale(fake_gui)
        mock_up.assert_called_once_with("all")

    with patch("modules.gui_actions.tools.monitora_archiviazione", return_value=[{"unita": "C:\\", "usati_gb": 50, "totali_gb": 100, "liberi_gb": 50, "percent": 50}]), \
         patch("modules.gui_actions.tools.stato_salute_dischi", return_value={}), \
         patch("modules.gui_actions.tools.analizza_cache_pulibili_c", return_value={"totale_mb": 0, "cartelle": []}), \
         patch("modules.gui_actions.tools.analizza_spazio_disco", return_value={"cartelle_analizzate": []}), \
         patch("modules.gui_actions.tools.analizza_storage_avanzato", return_value={"totale_mb": 0, "cartelle": []}), \
         patch("modules.gui_actions.tools.stato_ibernazione", return_value={"abilitata": True, "hiberfil_presente": True, "hiberfil_gb": 6.5}), \
         patch("modules.gui_actions.tools.imposta_ibernazione", return_value="Ibernazione disattivata") as mock_hib:
        gui_actions.azione_dischi_locale(fake_gui)
        mock_hib.assert_called_once_with(False)
