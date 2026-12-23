# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Test unitari per le funzionalità ispirate a WinUtil 2026 (Winget, Export/Import Settings, Win11 Tweaks, Ibernazione)."""

import json
import os
from unittest.mock import MagicMock, patch

import pytest

from config import settings as cfg
from modules import gui_actions, process_tools, storage_tools, win_gaming_tuning, winget_tools

pytestmark = pytest.mark.regression


@pytest.mark.smoke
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


@pytest.mark.sanity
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


@pytest.mark.smoke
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


def test_winget_esegui_e_aggiorna_copertura():
    from types import SimpleNamespace
    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="OK", stderr="")):
        rc, out = winget_tools._esegui_winget(["--version"])
        assert rc == 0
        assert out == "OK"
        assert "completato" in winget_tools.aggiorna_app_winget("all").lower()
        assert "aggiornato" in winget_tools.aggiorna_app_winget("7zip.7zip").lower()

    with patch("modules.winget_tools.winget_disponibile", return_value=False):
        assert winget_tools.aggiorna_app_winget("all").startswith("winget non")
        assert winget_tools.elenca_bloatware_installato() == []


def test_ux_win11_menu_classico_e_ram_fallback():
    with patch("modules.win_gaming_tuning.os.name", "posix"):
        assert "solo su Windows" in win_gaming_tuning.imposta_taskbar_end_task(True)
        assert "solo su Windows" in win_gaming_tuning.imposta_menu_classico_win11(True)
        assert win_gaming_tuning._leggi_menu_classico_attivo() is False

    fake_gui = MagicMock()
    fake_gui.root.after.side_effect = lambda _ms, fn, *a: fn(*a)
    with patch("modules.gui_actions.tools.info_banchi_ram", return_value={"totale_gb": 16, "tipo": "DDR4", "frequenza_mhz": 3200, "modalita_canale": "Dual Channel", "banchi": []}), \
         patch("modules.gui_actions.psutil.swap_memory", side_effect=RuntimeError("PDH disabled")), \
         patch("modules.gui_actions.tools.leggi_info_bios", return_value={}), \
         patch("modules.gui_actions.tools.scansiona_errori_gestione_dispositivi", return_value=[]):
        gui_actions.azione_ram_locale(fake_gui)
        fake_gui.aggiungi_testo.assert_called_once()


def test_process_tools_pid_e_nome_mock():
    from types import SimpleNamespace
    fake_proc = MagicMock()
    fake_proc.name.return_value = "notepad.exe"
    fake_ps = MagicMock()
    fake_ps.NoSuchProcess = Exception
    fake_ps.AccessDenied = PermissionError
    fake_ps.Process.return_value = fake_proc
    assert "terminato" in process_tools.termina_processo("99999", psutil_mod=fake_ps).lower()

    fake_p_iter = MagicMock()
    fake_p_iter.info = {"pid": 12345, "name": "notepad.exe"}
    fake_ps.process_iter.return_value = [fake_p_iter]
    assert "terminati 1" in process_tools.termina_processo("notepad", psutil_mod=fake_ps).lower()


def test_settings_dialog_export_import(tmp_path):
    import tkinter as tk
    from modules.settings_dialog import SettingsDialog
    root = tk.Tk()
    root.withdraw()
    try:
        dlg = SettingsDialog(root)
        dest = tmp_path / "prof.json"
        with patch("modules.settings_dialog.filedialog.asksaveasfilename", return_value=str(dest)):
            dlg.esporta_profilo()
        assert dest.is_file()
        with patch("modules.settings_dialog.filedialog.askopenfilename", return_value=str(dest)):
            dlg.importa_profilo()
        assert "importato" in dlg.lbl_errore.cget("text").lower()
        dlg.destroy()
    finally:
        root.destroy()


def test_process_tools_analizza_sistema_e_errori():
    from types import SimpleNamespace
    p1 = MagicMock()
    p1.info = {"pid": 100, "ppid": 4, "name": "game.exe", "cpu_percent": 40.0, "memory_info": SimpleNamespace(rss=512 * 1024 * 1024)}
    p1.cpu_percent.return_value = 40.0
    p1.memory_info.return_value = SimpleNamespace(rss=512 * 1024 * 1024)

    p2 = MagicMock()
    p2.info = {"pid": 101, "ppid": 100, "name": "helper.exe", "cpu_percent": 5.0, "memory_info": SimpleNamespace(rss=64 * 1024 * 1024)}
    p2.cpu_percent.return_value = 5.0
    p2.memory_info.return_value = SimpleNamespace(rss=64 * 1024 * 1024)

    fake_ps = MagicMock()
    fake_ps.NoSuchProcess = Exception
    fake_ps.AccessDenied = PermissionError
    fake_ps.cpu_count.return_value = 4
    fake_ps.cpu_percent.return_value = 25.0
    fake_ps.virtual_memory.return_value = SimpleNamespace(percent=50.0, used=8 * (1024 ** 3), total=16 * (1024 ** 3))
    fake_ps.process_iter.return_value = [p1, p2]

    res = process_tools.analizza_sistema(limite=5, psutil_mod=fake_ps)
    assert res["cpu_percent"] == 25.0
    assert len(res["top_processi_cpu"]) == 2
    assert res["top_processi_ram"][0]["name"] == "game.exe"


def test_winget_error_paths_e_gui_actions_extra():
    import subprocess
    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools.subprocess.run", side_effect=subprocess.TimeoutExpired("winget", 30)):
        rc, msg = winget_tools._esegui_winget(["upgrade"])
        assert rc == -2
        assert "timeout" in msg.lower()

    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools.subprocess.run", side_effect=OSError("fail")):
        rc2, msg2 = winget_tools._esegui_winget(["upgrade"])
        assert rc2 == -3
        assert "errore" in msg2.lower()

    fake_gui = MagicMock()
    fake_gui.root.after.side_effect = lambda _ms, fn, *a: fn(*a)
    fake_gui._chiedi_conferma_utente.return_value = True
    with patch("modules.gui_actions.tools.pulisci_storage_avanzato", return_value={"messaggio": "OK"}) as m_adv:
        gui_actions.chiedi_pulizia_storage_avanzato(fake_gui, {"totale_mb": 200.0, "cartelle": [{"nome": "Temp", "mb": 200.0}]})
        m_adv.assert_called_once()


def test_storage_avanzato_e_winsxs_copertura(tmp_path):
    from types import SimpleNamespace
    cache_dir = tmp_path / "pip_cache"
    cache_dir.mkdir()
    (cache_dir / "pkg.whl").write_bytes(b"x" * 1024)
    voci = [{"id": "pip_cache", "nome": "pip cache", "path": str(cache_dir), "categoria": "dev"}]

    with patch("modules.storage_tools._cartelle_storage_avanzato", return_value=voci):
        adv = storage_tools.analizza_storage_avanzato()
        assert len(adv["cartelle"]) == 1
        res_clean = storage_tools.pulisci_storage_avanzato(chiavi=["pip_cache"])
        assert "pulizia" in res_clean["messaggio"].lower()

    with patch("modules.storage_tools.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="OK", stderr="")):
        res_dism = storage_tools.pulisci_winsxs_dism(is_admin_fn=lambda: True)
        assert res_dism["ok"] is True


def test_ai_agent_winget_e_hibernation_wrappers():
    from modules.ai_agent import GeminiAgent
    ag = GeminiAgent(confirm_callback=lambda _m: True, hw_info={"cpu": "Test", "gpu": "Test", "windows": "Win11"}, lazy=True)
    tools_map = {getattr(fn, "__name__", ""): fn for fn in ag._costruisci_tools()}

    with patch("modules.tools.elenca_aggiornamenti_winget", return_value={"totale": 1}), \
         patch("modules.tools.elenca_bloatware_installato", return_value=[]), \
         patch("modules.tools.aggiorna_app_winget", return_value="OK_UP"), \
         patch("modules.tools.rimuovi_bloatware_winget", return_value="OK_RM"):
        assert tools_map["gestisci_app_winget"]("lista_aggiornamenti") == {"totale": 1}
        assert tools_map["gestisci_app_winget"]("lista_bloatware") == []
        assert tools_map["gestisci_app_winget"]("aggiorna", "7zip.7zip") == "OK_UP"
        assert tools_map["gestisci_app_winget"]("rimuovi_bloatware", "Microsoft.BingNews_8wekyb3d8bbwe") == "OK_RM"

    with patch("modules.tools.stato_ibernazione", return_value={"abilitata": False}), \
         patch("modules.tools.imposta_ibernazione", return_value="HIB_OFF"):
        assert tools_map["ottimizza_disco"]("C", "hibernation_status") == {"abilitata": False}
        assert tools_map["ottimizza_disco"]("C", "hibernation_off") == "HIB_OFF"


def test_copertura_facciate_tools_e_gui_ddu():
    from modules import tools
    fake_gui = MagicMock()
    fake_gui.root.after.side_effect = lambda _ms, fn, *a: fn(*a)
    fake_gui._chiedi_conferma_utente.return_value = True

    with patch("modules.gui_actions.tools.scansiona_driver_gpu_store", return_value={
        "riepilogo": "Scan OK",
        "pacchetti_vecchi": [{"published_name": "oem1.inf"}],
        "cache_shader": {"totale_mb": 12.0},
        "blocco_wu": {"attivo": False},
    }), patch("modules.gui_actions.tools.pulisci_driver_vecchi_gpu", return_value={"messaggio": "DDU OK"}) as m_ddu:
        gui_actions.azione_gpu_ddu_locale(fake_gui)
        m_ddu.assert_called_once()

    with patch("modules.winget_tools.winget_disponibile", return_value=False), \
         patch("modules.storage_tools.stato_ibernazione", return_value={"abilitata": False, "hiberfil_presente": False, "hiberfil_gb": 0.0}), \
         patch("modules.storage_tools.imposta_ibernazione", return_value="HIB_OK"):
        assert tools.winget_disponibile() is False
        assert tools.elenca_aggiornamenti_winget()["disponibile"] is False
        assert "non" in tools.aggiorna_app_winget("all").lower()
        assert tools.elenca_bloatware_installato() == []
        assert "bloccata" in tools.rimuovi_bloatware_winget("evil").lower()
        assert tools.stato_ibernazione()["abilitata"] is False
        assert tools.imposta_ibernazione(False) == "HIB_OK"

    voci_reali = storage_tools._cartelle_storage_avanzato()
    assert isinstance(voci_reali, list)

    # Copertura ramo pulizia cache C: > 50 MB e ramo Winget con bloatware rilevato
    fake_gui2 = MagicMock()
    fake_gui2.dischi_info_hw = None
    fake_gui2.root.after.side_effect = lambda _ms, fn, *a: fn(*a)
    fake_gui2._chiedi_conferma_utente.return_value = True
    with patch("modules.gui_actions.tools.monitora_archiviazione", return_value=[{"unita": "C:\\", "usati_gb": 50, "totali_gb": 100, "liberi_gb": 50, "percent": 50}]), \
         patch("modules.gui_actions.tools.stato_salute_dischi", return_value={}), \
         patch("modules.gui_actions.tools.analizza_cache_pulibili_c", return_value={"totale_mb": 120.0, "cartelle": [{"nome": "DX", "mb": 120.0, "percorso": "C:\\DX"}]}), \
         patch("modules.gui_actions.tools.analizza_spazio_disco", return_value={"cartelle_analizzate": []}), \
         patch("modules.gui_actions.tools.analizza_storage_avanzato", return_value={"totale_mb": 0.0, "cartelle": []}), \
         patch("modules.gui_actions.tools.stato_ibernazione", return_value={"abilitata": False, "hiberfil_presente": False, "hiberfil_gb": 0.0}), \
         patch("modules.gui_actions.tools.pulisci_cache_mirata_c", return_value={"messaggio": "Cache pulita OK"}) as m_clean_c:
        gui_actions.azione_dischi_locale(fake_gui2)
        m_clean_c.assert_called_once()

    with patch("modules.gui_actions.tools.winget_disponibile", return_value=True), \
         patch("modules.gui_actions.tools.elenca_aggiornamenti_winget", return_value={"disponibile": True, "totale": 0, "runtime_gaming": 0, "aggiornamenti": []}), \
         patch("modules.gui_actions.tools.elenca_bloatware_installato", return_value=[{"id": "Microsoft.BingNews_8wekyb3d8bbwe", "nome": "Microsoft News"}]):
        gui_actions.azione_winget_locale(fake_gui2)

    with patch("modules.storage_tools.pulisci_winsxs_dism", return_value={"ok": True, "messaggio": "WinSxS OK"}):
        res_ws = storage_tools.pulisci_storage_avanzato(chiavi=[], includi_winsxs=True, cartelle_fn=lambda: [])
        assert "WinSxS OK" in res_ws["messaggio"]

    # Copertura pulisci_file_temporanei e mappa_dischi_fisici
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, "dummy.tmp"), "wb") as f:
            f.write(b"123")
        with patch("modules.storage_tools.tempfile.gettempdir", return_value=td), \
             patch("modules.storage_tools.os.environ.get", return_value=td):
            msg_tmp = storage_tools.pulisci_file_temporanei()
            assert isinstance(msg_tmp, str) and len(msg_tmp) > 0

    with patch("modules.storage_tools.subprocess.check_output", return_value='[{"Letter":"C","Drive":"PhysicalDrive0"}]'):
        mappa = storage_tools.mappa_dischi_fisici(["C"])
        assert isinstance(mappa, dict)

    sal = storage_tools.stato_salute_dischi(
        mappa_info={"C": {"modello": "NVMe", "tipo": "SSD", "bus": "NVMe", "health_win": "Healthy"}},
        dischi_lhm={},
    )
    assert sal["C"]["etichetta"]

    with patch("modules.storage_tools.psutil.disk_usage", return_value=MagicMock(total=100*(1024**3), used=40*(1024**3), free=60*(1024**3), percent=40.0)):
        analisi = storage_tools.analizza_spazio_disco("C:", cache_mb={"C:\\Temp": 10.0})
        assert "cartelle_analizzate" in analisi

    from modules import power_tuning
    assert power_tuning.classifica_modalita_piano("Prestazioni eccellenti") == "gaming"
    assert power_tuning.classifica_modalita_piano("Bilanciato") == "bilanciato"
    assert power_tuning.classifica_modalita_piano("Risparmio") == "altro"
    mock_sub = MagicMock()
    mock_sub.CREATE_NO_WINDOW = 0x08000000
    mock_sub.check_output.return_value = "GUID combinazione risparmio energia: e9a42b02-d5df-448d-aa00-03f14749eb61  (Prestazioni eccellenti)"
    assert power_tuning.trova_o_crea_prestazioni_eccellenti(subprocess_mod=mock_sub) == "e9a42b02-d5df-448d-aa00-03f14749eb61"
    mock_sub.check_output.return_value = "GUID combinazione risparmio energia: 381b4222-f694-41f0-9685-ff5bb260df2e  (Bilanciato)"
    pe = power_tuning.piano_energetico_attivo(subprocess_mod=mock_sub, ctypes_mod=None)
    assert pe["modalita"] in ("bilanciato", "gaming", "altro")

    from modules import gpu_driver_cleaner
    with patch("modules.gpu_driver_cleaner._leggi_reg_valore", side_effect=[1, 0]):
        st_wu = gpu_driver_cleaner.stato_blocco_driver_wu()
        assert st_wu["attivo"] is True
    with patch("modules.gpu_driver_cleaner.stato_blocco_driver_wu", return_value={"attivo": True}):
        assert "già" in gpu_driver_cleaner.imposta_blocco_driver_wu(True).lower()
    with patch("modules.gpu_driver_cleaner._leggi_reg_valore", return_value=None):
        st_wu2 = gpu_driver_cleaner.stato_blocco_driver_wu()
        assert st_wu2["attivo"] is False
        with tempfile.TemporaryDirectory() as td_wu:
            res_unblock = gpu_driver_cleaner.imposta_blocco_driver_wu(
                False,
                state_file=os.path.join(td_wu, "gs.json"),
                is_admin_fn=lambda: True,
                esegui_elevato_fn=lambda *_a, **_kw: (True, False, ""),
            )
            assert isinstance(res_unblock, str) and len(res_unblock) > 0
            res_block = gpu_driver_cleaner.imposta_blocco_driver_wu(
                True,
                state_file=os.path.join(td_wu, "gs.json"),
                is_admin_fn=lambda: True,
                esegui_elevato_fn=lambda *_a, **_kw: (True, False, ""),
            )
            assert isinstance(res_block, str) and len(res_block) > 0

    from modules import islc_memory
    assert islc_memory.leggi_timer_resolution_ms() is None or isinstance(islc_memory.leggi_timer_resolution_ms(), float)
    islc_memory.ferma_guardiano_islc()


@pytest.mark.sanity
def test_winget_cve_detection_between_versions():
    # 1. Rilevamento CVE locale tra versione vulnerabile (24.08) e fix (24.09)
    cves_vuln = winget_tools.verifica_cve_pacchetto_winget(
        "7zip.7zip", "7-Zip", "24.08", "24.09", online=False
    )
    assert any(c["id"] == "CVE-2025-0411" for c in cves_vuln)

    # Nessuna CVE se la versione installata è già >= fix
    cves_safe = winget_tools.verifica_cve_pacchetto_winget(
        "7zip.7zip", "7-Zip", "24.09", "24.10", online=False
    )
    assert cves_safe == []

    # Versione "Unknown" non deve generare falsi positivi
    assert winget_tools.verifica_cve_pacchetto_winget(
        "7zip.7zip", "7-Zip", "Unknown", "24.09", online=False
    ) == []

    # 2. Mock NVD 2.0 API online su pacchetto non presente nel DB locale
    nvd_payload = json.dumps({
        "vulnerabilities": [{
            "cve": {
                "id": "CVE-2026-99999",
                "descriptions": [{"lang": "en", "value": "Test vulnerability fixed in 2.0.0"}],
                "metrics": {"cvssMetricV31": [{"cvssData": {"baseSeverity": "CRITICAL", "baseScore": 9.1}}]},
                "configurations": [{
                    "nodes": [{
                        "cpeMatch": [{
                            "vulnerable": True,
                            "versionStartIncluding": "1.0.0",
                            "versionEndExcluding": "2.0.0",
                        }]
                    }]
                }],
            }
        }]
    }).encode("utf-8")

    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False
    mock_resp.read.return_value = nvd_payload

    winget_tools._NVD_CACHE.clear()
    sample_out = (
        "Name                         Id                Version   Available  Source\n"
        "--------------------------------------------------------------------------\n"
        "DemoTool                     Vendor.DemoTool   1.5.0     2.0.0      winget\n"
        "7-Zip                        7zip.7zip         24.08     24.09      winget\n"
    )
    with patch("modules.winget_tools.winget_disponibile", return_value=True), \
         patch("modules.winget_tools._esegui_winget", return_value=(0, sample_out)), \
         patch("modules.winget_tools.urllib.request.urlopen", return_value=mock_resp):
        res = winget_tools.elenca_aggiornamenti_winget(check_cve=True)

    assert res["pacchetti_con_cve"] == 2
    assert res["cve_total"] >= 2
    demo_pkg = next(p for p in res["aggiornamenti"] if p["id"] == "Vendor.DemoTool")
    assert demo_pkg["cves"][0]["id"] == "CVE-2026-99999"
    assert demo_pkg["cves"][0]["severity"] == "CRITICAL"

    # Fallback offline NVD (URLError) e versioni non confrontabili
    winget_tools._NVD_CACHE.clear()
    assert winget_tools._parse_version_tuple("< 24.08") == ()
    assert winget_tools._compare_versions("1.0", "1.0.0") == 0
    assert winget_tools._compare_versions("1.2", "1.1") == 1
    with patch("modules.winget_tools.urllib.request.urlopen", side_effect=OSError("offline")):
        assert winget_tools._query_nvd_cves("OfflineApp") == []


def test_winget_gui_actions_displays_cve_warning():
    from types import SimpleNamespace
    printed = []
    confs = []
    fake_gui = SimpleNamespace(
        root=SimpleNamespace(after=lambda _ms, fn, *args: fn(*args)),
        aggiungi_testo=lambda who, msg: printed.append((who, msg)),
        _chiedi_conferma_utente=lambda t, m: (confs.append((t, m)), False)[1],
    )
    up_payload = {
        "disponibile": True,
        "totale": 1,
        "runtime_gaming": 0,
        "cve_total": 1,
        "pacchetti_con_cve": 1,
        "aggiornamenti": [{
            "nome": "7-Zip",
            "id": "7zip.7zip",
            "versione": "24.08",
            "disponibile": "24.09",
            "runtime_gaming": False,
            "cves": [{"id": "CVE-2025-0411", "severity": "HIGH"}],
            "cve_count": 1,
        }],
    }
    with patch("modules.gui_actions.tools.winget_disponibile", return_value=True), \
         patch("modules.gui_actions.tools.elenca_aggiornamenti_winget", return_value=up_payload), \
         patch("modules.gui_actions.tools.elenca_bloatware_installato", return_value=[]):
        gui_actions.azione_winget_locale(fake_gui)

    assert any("[!] CVE: CVE-2025-0411 (HIGH)" in msg for _, msg in printed)
    assert any("ATTENZIONE SICUREZZA" in msg for _, msg in confs)
