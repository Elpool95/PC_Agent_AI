import json
import subprocess
import tkinter as tk
from unittest.mock import MagicMock, patch

import pytest

from modules import windows_events
from modules.agent_win11 import PCAgentGUI
from modules.event_viewer_dialog import EventViewerDialog


def test_normalizzazione_parametri_allowlist_e_dast():
    # Input malevoli/malformati devono ricadere su valori sicuri in allowlist
    reg_lbl, logs = windows_events._normalizza_registro("System; calc.exe & whoami")
    assert reg_lbl == "System"
    assert logs == ("System",)

    lvl_lbl, lvls = windows_events._normalizza_livello("1; Remove-Item C:\\")
    assert lvl_lbl == "Critical,Error"
    assert lvls == (1, 2)

    assert windows_events._normalizza_ore(-50) == 1
    assert windows_events._normalizza_ore(99999) == 720
    assert windows_events._normalizza_ore("abc") == 24

    assert windows_events._normalizza_limite(0) == 1
    assert windows_events._normalizza_limite(5000) == 200
    assert windows_events._normalizza_limite(None) == 80

    assert windows_events._normalizza_categoria("..\\..\\etc\\passwd") == "tutti"
    assert windows_events._normalizza_categoria("power_sleep") == "power_sleep"


def test_leggi_eventi_windows_nominale_e_filtro_categoria():
    sample_events = [
        {
            "TimeCreated": "/Date(1766480000000)/",
            "Level": 1,
            "LevelDisplayName": "Critical",
            "LogName": "System",
            "ProviderName": "Microsoft-Windows-Kernel-Power",
            "Id": 41,
            "Message": "Riavvio inatteso del sistema.",
        },
        {
            "TimeCreated": "2026-12-23T09:00:00",
            "Level": 2,
            "LevelDisplayName": "Error",
            "LogName": "System",
            "ProviderName": "nvlddmkm",
            "Id": 4101,
            "Message": "Il driver video ha smesso di rispondere.",
        },
        {
            "TimeCreated": "2026-12-23T08:00:00",
            "Level": 3,
            "LevelDisplayName": "Warning",
            "LogName": "System",
            "ProviderName": "Disk",
            "Id": 153,
            "Message": "Operazione IO ripetuta sul disco.",
        },
    ]
    fake_proc = MagicMock(stdout=json.dumps(sample_events), stderr="", returncode=0)
    with patch("subprocess.run", return_value=fake_proc) as mock_run:
        res = windows_events.leggi_eventi_windows(
            registro="System", livello="All", ore=24, categoria="power_sleep", limite=50
        )

    assert res["ok"] is True
    assert len(res["eventi"]) == 2
    assert res["conteggi"]["Critical"] == 1
    assert res["conteggi"]["Error"] == 1
    assert mock_run.call_args.kwargs.get("shell", False) is False


def test_leggi_eventi_windows_singolo_dict_e_output_vuoto():
    single_event = {
        "TimeCreated": "2026-12-23T09:10:00",
        "Level": 2,
        "LogName": "Application",
        "ProviderName": "Application Error",
        "Id": 1000,
        "Message": "",
    }
    with patch("subprocess.run", return_value=MagicMock(stdout=json.dumps(single_event))):
        res = windows_events.leggi_eventi_windows(registro="Application", categoria="app_crash")
    assert res["ok"] is True
    assert len(res["eventi"]) == 1
    assert "Nessun dettaglio" in res["eventi"][0]["message"]

    with patch("subprocess.run", return_value=MagicMock(stdout="   ")):
        res_empty = windows_events.leggi_eventi_windows()
    assert res_empty["ok"] is True
    assert res_empty["eventi"] == []


def test_leggi_eventi_windows_errori_subprocess_e_json():
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("powershell.exe", 15)):
        res_timeout = windows_events.leggi_eventi_windows()
    assert res_timeout["ok"] is False
    assert "Impossibile interrogare" in res_timeout["errore"]

    with patch("subprocess.run", return_value=MagicMock(stdout="{not valid json")):
        res_json = windows_events.leggi_eventi_windows()
    assert res_json["ok"] is False
    assert "non valida" in res_json["errore"]


def test_diagnostica_sospensione_rileva_anomalia_timeout_e_eventi():
    def fake_powercfg(args):
        joined = " ".join(args)
        if "/getactivescheme" in joined:
            return "GUID combinazione risparmio energia: 381b4222-f694-41f0-9685-ff5bb260df2e  (Bilanciato)"
        if "VIDEOIDLE" in joined:
            return "Impostazione alimentazione CA corrente: 0x00000384\nImpostazione alimentazione CC corrente: 0x0000012c"
        if "STANDBYIDLE" in joined:
            return "Impostazione alimentazione CA corrente: 0x00000384\nImpostazione alimentazione CC corrente: 0x0000012c"
        if "/lastwake" in joined:
            return "Conteggio cronologia riattivazioni - 1\nOrigine riattivazione - Pulsante alimentazione"
        return "DISPLAY:\nNessuno."

    fake_events = {
        "ok": True,
        "errore": "",
        "eventi": [
            {"time": "2026-12-23 09:00:00", "level": "Critical", "log_name": "System", "provider": "Microsoft-Windows-Kernel-Power", "id": 41, "message": "Reboot"},
            {"time": "2026-12-23 08:30:00", "level": "Warning", "log_name": "System", "provider": "Display", "id": 4101, "message": "TDR"},
        ],
        "conteggi": {"Critical": 1, "Error": 0, "Warning": 1},
    }

    with patch("modules.windows_events._esegui_powercfg", side_effect=fake_powercfg), patch(
        "modules.windows_events.leggi_eventi_windows", return_value=fake_events
    ):
        diag = windows_events.ottieni_diagnostica_sospensione()
        report = windows_events.formatta_report_sospensione(diag)

    assert diag["piano_energetico"] == "Bilanciato"
    assert diag["schermo_ac"] == "15 min"
    assert diag["sospensione_ac"] == "15 min"
    assert len(diag["avvisi"]) == 3
    assert "AVVISI RILEVATI:" in report
    assert "Kernel-Power ID 41" in report
    assert "Display ID 4101" in report


def test_tool_wrappers_windows_events():
    with patch(
        "modules.windows_events.leggi_eventi_windows",
        return_value={"ok": True, "eventi": [], "conteggi": {}, "filtri": {"registro": "System", "livello": "Critical,Error", "ore": 24, "categoria": "tutti"}},
    ):
        out = windows_events.tool_leggi_errori_windows()
    assert "Nessun evento trovato" in out

    with patch(
        "modules.windows_events.ottieni_diagnostica_sospensione",
        return_value={
            "piano_energetico": "Bilanciato",
            "schermo_ac": "10 min",
            "schermo_dc": "5 min",
            "sospensione_ac": "Mai (0 s)",
            "sospensione_dc": "15 min",
            "avvisi": [],
            "lastwake": "N/D",
            "eventi": [],
        },
    ):
        diag_out = windows_events.tool_diagnostica_sospensione_schermo()
    assert "DIAGNOSTICA SOSPENSIONE & SCHERMO" in diag_out


@pytest.fixture(scope="module")
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


def test_event_viewer_dialog_ui_and_filters(tk_root):
    asked_prompts = []
    dlg = EventViewerDialog(tk_root, on_ask_ai=lambda p: asked_prompts.append(p), auto_load=False)
    dlg.withdraw()
    tk_root.update_idletasks()

    sample_res = {
        "ok": True,
        "errore": "",
        "conteggi": {"Critical": 1, "Error": 1, "Warning": 0},
        "eventi": [
            {
                "time": "2026-12-23 09:15:00",
                "level": "Critical",
                "log_name": "System",
                "provider": "Microsoft-Windows-Kernel-Power",
                "id": 41,
                "message": "Kernel-Power errore critico",
            },
            {
                "time": "2026-12-23 09:10:00",
                "level": "Error",
                "log_name": "System",
                "provider": "Disk",
                "id": 11,
                "message": "Errore controller disco",
            },
        ],
    }
    dlg._on_eventi_caricati(sample_res)
    assert len(dlg.tree.get_children()) == 2
    assert "Critical: 1" in dlg.lbl_stato.cget("text")

    # Filtro testo locale
    dlg.var_cerca.set("Kernel-Power")
    tk_root.update_idletasks()
    children = dlg.tree.get_children()
    assert len(children) == 1

    # Selezione evento -> popola dettaglio -> Analizza con AI
    dlg.tree.selection_set(children[0])
    dlg._su_selezione_evento()
    assert "Kernel-Power errore critico" in dlg._ultimo_report_testo
    dlg.chiedi_ad_ai()
    assert len(asked_prompts) == 1
    assert "Kernel-Power errore critico" in asked_prompts[0]

    dlg.destroy()


def test_gui_win_errors_button_integration(tk_root):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    with patch("threading.Thread"):
        app = PCAgentGUI(win, enable_tray=False)
    win.update_idletasks()

    assert app.btn_win_errors.cget("text") == "Win Errors"
    with patch("modules.event_viewer_dialog.EventViewerDialog.aggiorna_eventi"):
        dlg1 = app.apri_event_viewer()
        dlg1.withdraw()
        assert int(dlg1.entry_cerca.grid_info()["row"]) == 1
        assert int(dlg1.entry_cerca.grid_info()["columnspan"]) == 3
        assert int(dlg1.btn_aggiorna.grid_info()["row"]) == 1
        assert int(dlg1.btn_aggiorna.grid_info()["columnspan"]) == 2
        assert int(dlg1.btn_diag_sleep.grid_info()["row"]) == 1
        assert int(dlg1.btn_diag_sleep.grid_info()["columnspan"]) == 2
        assert dlg1._detail_vbar.cget("style") == "WinErr.Vertical.TScrollbar"
        dlg2 = app.apri_event_viewer()
        assert dlg1 is dlg2
        dlg1.destroy()
    app._cancella_timer_e_risorse()
    win.destroy()
