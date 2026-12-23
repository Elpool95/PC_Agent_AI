# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import base64
import io
import json
import os
import tkinter as tk
from types import SimpleNamespace
import zipfile
from unittest.mock import MagicMock, patch

import pytest

from modules import installer


class _FakeHTTPResponse:
    def __init__(self, data: bytes, url: str = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.4/LibreHardwareMonitor-net472.zip", status: int = 200):
        self._buf = io.BytesIO(data)
        self._url = url
        self.status = status
        self.headers = {"Content-Length": str(len(data))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _crea_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_is_trusted_https_url_allowlist():
    assert installer._is_trusted_https_url(
        "https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest"
    )
    assert installer._is_trusted_https_url(
        "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.4/LHM.zip"
    )
    assert installer._is_trusted_https_url("https://objects.githubusercontent.com/file.zip")
    # DAST: URL non HTTPS, domini esterni o input malformati bloccati
    assert not installer._is_trusted_https_url("http://github.com/file.zip")
    assert not installer._is_trusted_https_url("https://evil.example.com/LHM.zip")
    assert not installer._is_trusted_https_url("file:///C:/Windows/System32/cmd.exe")
    assert not installer._is_trusted_https_url("")
    assert not installer._is_trusted_https_url("not a url")


def test_trova_lhm_locale_esistente(tmp_path):
    lhm_exe = tmp_path / "tools" / "LibreHardwareMonitor" / "LibreHardwareMonitor.exe"
    lhm_exe.parent.mkdir(parents=True)
    lhm_exe.write_bytes(b"MZ")

    trovato = installer.trova_libre_hardware_monitor(base_dir=str(tmp_path))
    assert trovato == str(lhm_exe)


def test_trova_lhm_non_presente_e_attivo(tmp_path):
    with (
        patch.dict(os.environ, {"ProgramFiles": str(tmp_path / "pf"), "ProgramFiles(x86)": str(tmp_path / "pf86"), "LOCALAPPDATA": str(tmp_path / "local"), "SystemDrive": str(tmp_path / "sys")}, clear=False),
        patch("shutil.which", return_value=None),
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
    ):
        assert installer.trova_libre_hardware_monitor(base_dir=str(tmp_path)) is None

    with (
        patch.dict(os.environ, {"ProgramFiles": str(tmp_path / "pf"), "ProgramFiles(x86)": str(tmp_path / "pf86"), "LOCALAPPDATA": str(tmp_path / "local"), "SystemDrive": str(tmp_path / "sys")}, clear=False),
        patch("shutil.which", return_value=None),
        patch.object(installer, "_lhm_web_server_attivo", return_value=True),
    ):
        assert "8085" in installer.trova_libre_hardware_monitor(base_dir=str(tmp_path))

    with (
        patch.dict(os.environ, {"ProgramFiles": str(tmp_path / "pf"), "ProgramFiles(x86)": str(tmp_path / "pf86"), "LOCALAPPDATA": str(tmp_path / "local"), "SystemDrive": str(tmp_path / "sys")}, clear=False),
        patch("shutil.which", return_value=None),
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=True),
    ):
        assert "esecuzione" in installer.trova_libre_hardware_monitor(base_dir=str(tmp_path))


def test_estrai_zip_sicuro_blocca_zip_slip(tmp_path):
    malicious_zip = tmp_path / "evil.zip"
    malicious_zip.write_bytes(_crea_zip_bytes({"../../evil.exe": b"bad"}))

    with pytest.raises(ValueError, match="Percorso non sicuro"):
        installer._estrai_zip_sicuro(str(malicious_zip), str(tmp_path / "out"))


def test_scarica_lhm_successo_e_progress(tmp_path):
    release_json = json.dumps({
        "tag_name": "v0.9.4",
        "assets": [
            {
                "name": "LibreHardwareMonitor-net472.zip",
                "browser_download_url": "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.4/LibreHardwareMonitor-net472.zip",
            }
        ],
    }).encode("utf-8")
    zip_bytes = _crea_zip_bytes({
        "LibreHardwareMonitor.exe": b"MZ_FAKE_EXE",
        "LibreHardwareMonitorLib.dll": b"DLL",
    })

    progress_vals = []
    responses = [
        _FakeHTTPResponse(release_json, url=installer.LHM_GITHUB_API_LATEST),
        _FakeHTTPResponse(zip_bytes),
    ]

    with patch("urllib.request.urlopen", side_effect=responses):
        res = installer.scarica_libre_hardware_monitor(
            dest_dir=str(tmp_path / "lhm"),
            on_progress=progress_vals.append,
        )

    assert res["ok"] is True
    assert res["version"] == "v0.9.4"
    assert res["path"].endswith("LibreHardwareMonitor.exe")
    assert os.path.isfile(res["path"])
    assert 100 in progress_vals


def test_scarica_lhm_blocca_redirect_non_attendibile(tmp_path):
    release_json = json.dumps({
        "tag_name": "v0.9.4",
        "assets": [
            {
                "name": "LibreHardwareMonitor.zip",
                "browser_download_url": "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.4/LibreHardwareMonitor.zip",
            }
        ],
    }).encode("utf-8")
    responses = [
        _FakeHTTPResponse(release_json, url=installer.LHM_GITHUB_API_LATEST),
        _FakeHTTPResponse(b"fake", url="https://malicious.example.org/payload.zip"),
    ]

    with patch("urllib.request.urlopen", side_effect=responses):
        res = installer.scarica_libre_hardware_monitor(dest_dir=str(tmp_path / "lhm"))

    assert res["ok"] is False
    assert "non attendibile" in res["messaggio"]


def test_scarica_lhm_errore_rete_controllato(tmp_path):
    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        res = installer.scarica_libre_hardware_monitor(dest_dir=str(tmp_path / "lhm"))
    assert res["ok"] is False
    assert "Impossibile interrogare GitHub" in res["messaggio"]


def test_step_verifica_lhm_gia_installato_vs_download_vs_offline(tmp_path):
    logs = []
    with patch.object(installer, "trova_libre_hardware_monitor", return_value="C:\\LHM\\LibreHardwareMonitor.exe"):
        stato, msg = installer.step_verifica_lhm(str(tmp_path), log_cb=logs.append)
    assert stato == "ok"
    assert "già presente" in msg

    with (
        patch.object(installer, "trova_libre_hardware_monitor", return_value=None),
        patch.object(installer, "scarica_libre_hardware_monitor", return_value={"ok": True, "path": "x", "version": "v1", "messaggio": "ok"}),
        patch.object(installer, "configura_lhm_config", return_value=(True, "cfg ok")),
        patch.object(installer, "registra_avvio_automatico_lhm", return_value=(True, "auto ok")),
        patch.object(installer, "avvia_libre_hardware_monitor", return_value=(True, "run ok")),
    ):
        stato, _ = installer.step_verifica_lhm(str(tmp_path), log_cb=logs.append)
    assert stato == "ok"

    with (
        patch.object(installer, "trova_libre_hardware_monitor", return_value=None),
        patch.object(installer, "scarica_libre_hardware_monitor", return_value={"ok": False, "path": None, "version": None, "messaggio": "offline"}),
    ):
        stato, msg = installer.step_verifica_lhm(str(tmp_path), log_cb=logs.append)
    assert stato == "warn"
    assert "opzionale" in msg


def test_steps_venv_deps_env_shortcut(tmp_path):
    # .env creation
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / ".env.example").write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    ok, _ = installer.step_configura_env(str(tmp_path))
    assert ok is True
    assert (cfg_dir / ".env").is_file()
    # Seconda chiamata: già presente
    ok2, msg2 = installer.step_configura_env(str(tmp_path))
    assert ok2 is True and "già configurato" in msg2

    # .venv già presente
    venv_py = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"")
    ok_v, msg_v = installer.step_crea_venv(str(tmp_path))
    assert ok_v is True and "già presente" in msg_v

    # Dipendenze
    (tmp_path / "requirements.txt").write_text("psutil\n", encoding="utf-8")
    mock_ok = MagicMock(returncode=0, stdout="", stderr="")
    with patch("subprocess.run", return_value=mock_ok):
        ok_d, _ = installer.step_installa_dipendenze(str(tmp_path))
        stato_lnk, _ = installer.step_crea_collegamento_desktop(str(tmp_path))
    assert ok_d is True
    assert stato_lnk == "ok"


def test_esegui_cli_successo(tmp_path):
    with (
        patch.object(installer, "step_crea_venv", return_value=(True, "ok")),
        patch.object(installer, "step_installa_dipendenze", return_value=(True, "ok")),
        patch.object(installer, "step_verifica_lhm", return_value=("ok", "ok")),
        patch.object(installer, "step_configura_env", return_value=(True, "ok")),
        patch.object(installer, "step_crea_collegamento_desktop", return_value=("ok", "ok")),
    ):
        assert installer.esegui_cli(str(tmp_path)) == 0


@pytest.fixture(scope="module")
def tk_root():
    import gc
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


def test_installer_gui_layout_e_avanzamento(tk_root, tmp_path):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    try:
        gui = installer.InstallerGUI(win, base_dir=str(tmp_path), auto_start=False)
        win.update_idletasks()

        # Tutti i 5 step devono essere presenti nella UI
        assert set(gui.step_labels.keys()) == {"venv", "deps", "lhm", "env", "shortcut"}
        assert gui.lbl_percentuale.cget("text") == "0%"
        assert gui.btn_chiudi.master.pack_info()["side"] == "bottom"

        # Verifica aggiornamento progress bar e stati step
        gui._aggiorna_progresso_ui(65, "[3/5] Download LibreHardwareMonitor (32%)...")
        gui._aggiorna_step_ui("venv", "ok")
        gui._aggiorna_step_ui("lhm", "running")
        gui._scrivi_log_ui("Test log installazione")
        win.update_idletasks()

        assert gui.lbl_percentuale.cget("text") == "65%"
        assert gui.progress["value"] == 65
        assert gui.step_labels["venv"][0].cget("text") == "✓"
        assert gui.step_labels["lhm"][0].cget("text") == "⏳"
        assert "Test log installazione" in gui.txt_log.get("1.0", tk.END)
    finally:
        win.destroy()


def test_installer_gui_pipeline_completa(tk_root, tmp_path):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    try:
        gui = installer.InstallerGUI(win, base_dir=str(tmp_path), auto_start=False)
        # Esegue root.after(0, ...) in modo sincrono per il test
        gui.root.after = lambda _delay, fn, *args: fn(*args)

        with (
            patch.object(installer, "step_crea_venv", return_value=(True, "venv ok")),
            patch.object(installer, "step_installa_dipendenze", return_value=(True, "deps ok")),
            patch.object(installer, "step_verifica_lhm", return_value=("ok", "lhm ok")),
            patch.object(installer, "step_configura_env", return_value=(True, "env ok")),
            patch.object(installer, "step_crea_collegamento_desktop", return_value=("ok", "lnk ok")),
        ):
            gui._esegui_pipeline()

        assert gui._install_ok is True
        assert gui.lbl_percentuale.cget("text") == "100%"
        assert str(gui.btn_avvia.cget("state")) == "normal"
        assert str(gui.btn_chiudi.cget("state")) == "normal"
    finally:
        win.destroy()


def test_installer_gui_errore_pipeline_e_avvio_app(tk_root, tmp_path):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    try:
        gui = installer.InstallerGUI(win, base_dir=str(tmp_path), auto_start=False)
        gui.root.after = lambda _delay, fn, *args: fn(*args)

        with patch.object(installer, "step_crea_venv", return_value=(False, "errore venv")):
            gui._esegui_pipeline()

        assert gui._install_ok is False
        assert "errore venv" in gui.lbl_stato.cget("text")
        assert str(gui.btn_avvia.cget("state")) == "disabled"
        assert str(gui.btn_chiudi.cget("state")) == "normal"

        with patch("subprocess.Popen") as mock_popen:
            gui._avvia_applicazione()
            mock_popen.assert_called_once()
    finally:
        if win.winfo_exists():
            win.destroy()


def test_installer_errori_step_e_main_cli(tmp_path):
    # Creazione venv fallita
    mock_fail = MagicMock(returncode=1, stdout="", stderr="venv fail")
    with patch("subprocess.run", return_value=mock_fail):
        ok_v, msg_v = installer.step_crea_venv(str(tmp_path), python_exe="python")
    assert ok_v is False and "venv fail" in msg_v

    # Dipendenze senza venv
    ok_d, msg_d = installer.step_installa_dipendenze(str(tmp_path))
    assert ok_d is False and "non trovato" in msg_d

    # main --cli
    with patch.object(installer, "esegui_cli", return_value=0) as mock_cli:
        assert installer.main(["--cli"]) == 0
        mock_cli.assert_called_once()


def test_configura_lhm_config_crea_e_aggiorna(tmp_path):
    lhm_dir = tmp_path / "tools" / "LibreHardwareMonitor"
    lhm_dir.mkdir(parents=True)
    exe_path = lhm_dir / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")
    cfg_path = lhm_dir / "LibreHardwareMonitor.config"

    # 1. Creazione da zero
    ok, msg = installer.configura_lhm_config(str(exe_path))
    assert ok is True
    assert "creata" in msg.lower()
    content = cfg_path.read_text(encoding="utf-8")
    assert 'key="runWebServerMenuItem" value="true"' in content
    assert 'key="listenerIp" value="127.0.0.1"' in content
    assert 'key="listenerPort" value="8085"' in content
    assert 'key="startMinMenuItem" value="true"' in content
    assert 'key="cpuMenuItem" value="true"' in content
    assert 'key="mainboardMenuItem" value="true"' in content
    assert 'key="hddMenuItem" value="true"' in content
    assert 'key="throttleAtaUpdateMenuItem" value="true"' in content
    assert 'key="gpuMenuItem" value="false"' in content
    assert 'key="ramMenuItem" value="false"' in content
    assert 'key="nicMenuItem" value="false"' in content

    # 2. Aggiornamento preservando impostazioni custom esistenti
    cfg_path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<configuration>\n  <appSettings>\n"
        '    <add key="customUserKey" value="keepMe" />\n'
        '    <add key="listenerIp" value="0.0.0.0" />\n'
        '    <add key="runWebServerMenuItem" value="false" />\n'
        "  </appSettings>\n</configuration>\n",
        encoding="utf-8",
    )
    ok2, msg2 = installer.configura_lhm_config(str(exe_path))
    assert ok2 is True
    assert "aggiornata" in msg2.lower()
    updated = cfg_path.read_text(encoding="utf-8")
    assert 'key="customUserKey" value="keepMe"' in updated
    assert 'key="listenerIp" value="127.0.0.1"' in updated
    assert 'key="runWebServerMenuItem" value="true"' in updated
    assert 'key="listenerPort" value="8085"' in updated

    # 3. DAST: percorso non valido
    ok_bad, _ = installer.configura_lhm_config("")
    assert ok_bad is False


def test_avvia_libre_hardware_monitor_stati(tmp_path):
    # Già attivo su 8085
    with patch.object(installer, "_lhm_web_server_attivo", return_value=True):
        ok, msg = installer.avvia_libre_hardware_monitor(str(tmp_path))
    assert ok is True and "8085" in msg

    # Non installato
    with (
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
        patch.object(installer, "trova_libre_hardware_monitor", return_value=None),
    ):
        ok_none, msg_none = installer.avvia_libre_hardware_monitor(str(tmp_path))
    assert ok_none is False and "non trovato" in msg_none.lower()

    # Installato localmente -> avvio zero-click via task pianificato (senza UAC)
    lhm_dir = tmp_path / "tools" / "LibreHardwareMonitor"
    lhm_dir.mkdir(parents=True)
    exe_path = lhm_dir / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")

    with (
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
        patch.object(installer, "trova_libre_hardware_monitor", return_value=str(exe_path)),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=True),
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_schtasks,
    ):
        ok_task, msg_task = installer.avvia_libre_hardware_monitor(str(tmp_path), silenzioso=True)
    assert ok_task is True
    assert "senza uac" in msg_task.lower()
    assert mock_schtasks.call_args[0][0] == ["schtasks", "/Run", "/TN", installer.LHM_AUTOSTART_TASK_NAME]

    # Silenzioso senza task registrato -> non apre UAC
    with (
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
        patch.object(installer, "trova_libre_hardware_monitor", return_value=str(exe_path)),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
    ):
        ok_sil, _ = installer.avvia_libre_hardware_monitor(str(tmp_path), silenzioso=True)
    assert ok_sil is False

    # Installato localmente senza task -> configura e avvia con UAC minimizzato (modalità interattiva)
    with (
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
        patch.object(installer, "trova_libre_hardware_monitor", return_value=str(exe_path)),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac,
    ):
        ok_run, msg_run = installer.avvia_libre_hardware_monitor(str(tmp_path), silenzioso=False)
    assert ok_run is True
    assert "minimizzato" in msg_run.lower()
    assert (lhm_dir / "LibreHardwareMonitor.config").is_file()
    assert mock_uac.call_args[0][1] == "runas"
    assert mock_uac.call_args[0][2] == str(exe_path)
    assert mock_uac.call_args[0][5] == 7

    # UAC annullato
    with (
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
        patch.object(installer, "trova_libre_hardware_monitor", return_value=str(exe_path)),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=5),
    ):
        ok_cancel, msg_cancel = installer.avvia_libre_hardware_monitor(str(tmp_path), silenzioso=False)
    assert ok_cancel is False and "annullato" in msg_cancel.lower()


def test_registra_avvio_automatico_lhm(tmp_path):
    # DAST: eseguibile inesistente
    ok_bad, _ = installer.registra_avvio_automatico_lhm(str(tmp_path / "missing.exe"))
    assert ok_bad is False

    exe_path = tmp_path / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")

    # Già registrato
    with patch.object(installer, "_task_avvio_lhm_esiste", return_value=True):
        ok_exists, msg_exists = installer.registra_avvio_automatico_lhm(str(exe_path))
    assert ok_exists is True and "già registrato" in msg_exists.lower()

    # Verifica XML task on-demand (nessun trigger ONLOGON, HighestAvailable, IgnoreNew)
    xml_out = installer._genera_xml_task_lhm_ondemand(str(exe_path))
    assert "<Triggers />" in xml_out
    assert "LogonTrigger" not in xml_out
    assert "<RunLevel>HighestAvailable</RunLevel>" in xml_out
    assert "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in xml_out
    assert str(exe_path) in xml_out

    # Registrazione da Admin (subprocess schtasks /Create /XML)
    with (
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=1),
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_create,
    ):
        ok_adm, msg_adm = installer.registra_avvio_automatico_lhm(str(exe_path))
    assert ok_adm is True and "registrato" in msg_adm.lower()
    cmd = mock_create.call_args[0][0]
    assert "/XML" in cmd and "/SC" not in cmd
    # Il file XML temporaneo viene rimosso nel ramo admin
    xml_idx = cmd.index("/XML") + 1
    assert not os.path.exists(cmd[xml_idx])

    # Registrazione da utente standard (UAC una tantum + avvio immediato)
    with (
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=0),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac,
    ):
        ok_uac, _ = installer.registra_avvio_automatico_lhm(str(exe_path))
    assert ok_uac is True
    assert mock_uac.call_args[0][2] == "schtasks.exe"
    assert "/XML" in mock_uac.call_args[0][3]

    with (
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=0),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac_run,
    ):
        ok_uac2, _ = installer.registra_avvio_automatico_lhm(str(exe_path), avvia_subito=True)
    assert ok_uac2 is True
    assert mock_uac_run.call_args[0][2] == "cmd.exe"
    assert "/XML" in mock_uac_run.call_args[0][3]
    assert "/Run /TN" in mock_uac_run.call_args[0][3]


def test_helper_lhm_stato_e_task():
    with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b"{}", status=200)):
        assert installer._lhm_web_server_attivo() is True
    with patch("urllib.request.urlopen", side_effect=OSError("down")):
        assert installer._lhm_web_server_attivo() is False

    with patch("subprocess.run", return_value=MagicMock(stdout="LibreHardwareMonitor.exe   1234 Console")):
        assert installer._lhm_processo_attivo() is True
    with patch("subprocess.run", side_effect=OSError("fail")):
        assert installer._lhm_processo_attivo() is False

    with patch("subprocess.run", return_value=MagicMock(returncode=0)):
        assert installer._task_avvio_lhm_esiste() is True
    with patch("subprocess.run", return_value=MagicMock(returncode=1)):
        assert installer._task_avvio_lhm_esiste() is False


def test_chiudi_libre_hardware_monitor_stati():
    # Già non in esecuzione
    with patch.object(installer, "_lhm_processo_attivo", return_value=False):
        ok, msg = installer.chiudi_libre_hardware_monitor()
    assert ok is True
    assert "non è in esecuzione" in msg.lower()

    # Chiusura via attività pianificata (senza UAC)
    with (
        patch.object(installer, "_lhm_processo_attivo", side_effect=[True, False]),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=True),
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run,
    ):
        ok_task, msg_task = installer.chiudi_libre_hardware_monitor(silenzioso=True)
    assert ok_task is True
    assert "attività pianificata" in msg_task.lower()
    assert mock_run.call_args[0][0][:3] == ["schtasks", "/End", "/TN"]

    # Chiusura diretta via taskkill /T /F
    with (
        patch.object(installer, "_lhm_processo_attivo", return_value=True),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_kill,
    ):
        ok_kill, msg_kill = installer.chiudi_libre_hardware_monitor(silenzioso=True)
    assert ok_kill is True
    assert "correttamente" in msg_kill.lower()
    assert mock_kill.call_args[0][0] == ["taskkill", "/IM", "LibreHardwareMonitor.exe", "/T", "/F"]

    # Modalità silenziosa quando taskkill non ha privilegi
    with (
        patch.object(installer, "_lhm_processo_attivo", return_value=True),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("subprocess.run", return_value=MagicMock(returncode=1)),
    ):
        ok_sil, msg_sil = installer.chiudi_libre_hardware_monitor(silenzioso=True)
    assert ok_sil is False
    assert "privilegi" in msg_sil.lower()

    # Fallback UAC confermato
    with (
        patch.object(installer, "_lhm_processo_attivo", return_value=True),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("subprocess.run", return_value=MagicMock(returncode=1)),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac,
    ):
        ok_uac, msg_uac = installer.chiudi_libre_hardware_monitor(silenzioso=False)
    assert ok_uac is True
    assert "elevati" in msg_uac.lower()
    assert mock_uac.call_args[0][1] == "runas"
    assert mock_uac.call_args[0][2] == "taskkill.exe"

    # Fallback UAC annullato
    with (
        patch.object(installer, "_lhm_processo_attivo", return_value=True),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=False),
        patch("subprocess.run", return_value=MagicMock(returncode=1)),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=5),
    ):
        ok_cancel, msg_cancel = installer.chiudi_libre_hardware_monitor(silenzioso=False)
    assert ok_cancel is False
    assert "annullata" in msg_cancel.lower()

    # Gestione eccezioni nei vari step di chiusura
    with (
        patch.object(installer, "_lhm_processo_attivo", return_value=True),
        patch.object(installer, "_task_avvio_lhm_esiste", return_value=True),
        patch("subprocess.run", side_effect=OSError("boom")),
        patch("ctypes.windll.shell32.ShellExecuteW", side_effect=OSError("uac_err")),
    ):
        ok_exc, msg_exc = installer.chiudi_libre_hardware_monitor(silenzioso=False)
    assert ok_exc is False
    assert "errore" in msg_exc.lower()


def test_trova_task_lhm_preesistente_evita_duplicati(tmp_path):
    exe_path = tmp_path / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")

    fake_csv = (
        '"HostName","TaskName","Next Run Time","Status","Task To Run"\n'
        '"PC","\\LibreHardwareMonitor_Auto","N/A","Ready","C:\\Apps\\LibreHardwareMonitor.exe"\n'
    )

    def _fake_run(cmd, **_kwargs):
        if "/TN" in cmd:
            return MagicMock(returncode=1, stdout="")
        return MagicMock(returncode=0, stdout=fake_csv)

    with patch("subprocess.run", side_effect=_fake_run):
        assert installer._trova_task_avvio_lhm_esistente() == "LibreHardwareMonitor_Auto"

    # registra_avvio_automatico_lhm NON deve creare un secondo task se ne esiste già uno
    with patch.object(installer, "_trova_task_avvio_lhm_esistente", return_value="LibreHardwareMonitor_Auto"), \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        ok, msg = installer.registra_avvio_automatico_lhm(str(exe_path), avvia_subito=False)
    assert ok is True
    assert "LibreHardwareMonitor_Auto" in msg
    mock_uac.assert_not_called()


def test_bonifica_task_lhm_non_admin_e_admin(tmp_path):
    exe_path = tmp_path / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")

    # 1. Utente non Admin -> ritorna (False, "") senza toccare schtasks
    with patch.object(installer, "_e_amministratore", return_value=False), \
         patch("subprocess.run") as mock_run:
        ok_na, msg_na = installer.bonifica_task_lhm(str(tmp_path), exe_path=str(exe_path))
    assert (ok_na, msg_na) == (False, "")
    mock_run.assert_not_called()

    # 2. Admin con task duplicati e LogonTrigger -> rimuove tutti, chiude doppi processi e registra on-demand
    with patch.object(installer, "_e_amministratore", return_value=True), \
         patch.object(installer, "_elenca_task_lhm", return_value=["LibreHardwareMonitor_Auto", installer.LHM_AUTOSTART_TASK_NAME]), \
         patch.object(installer, "_task_ha_trigger_avvio", return_value=True), \
         patch.object(installer, "_conta_processi_lhm", return_value=2), \
         patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run, \
         patch.object(installer, "registra_avvio_automatico_lhm", return_value=(True, "ok")) as mock_reg:
        ok_adm, msg_adm = installer.bonifica_task_lhm(str(tmp_path), exe_path=str(exe_path))
    assert ok_adm is True
    assert "bonifica lhm completata" in msg_adm.lower()
    assert "LibreHardwareMonitor_Auto" in msg_adm
    cmds = [call.args[0] for call in mock_run.call_args_list]
    assert ["schtasks", "/Delete", "/TN", "LibreHardwareMonitor_Auto", "/F"] in cmds
    assert ["schtasks", "/Delete", "/TN", installer.LHM_AUTOSTART_TASK_NAME, "/F"] in cmds
    assert ["taskkill", "/IM", "LibreHardwareMonitor.exe", "/T", "/F"] in cmds
    mock_reg.assert_called_once_with(str(exe_path), avvia_subito=False)

    # 3. Admin con 1 solo task nostro già senza LogonTrigger -> idempotente, nessuna modifica
    with patch.object(installer, "_e_amministratore", return_value=True), \
         patch.object(installer, "_elenca_task_lhm", return_value=[installer.LHM_AUTOSTART_TASK_NAME]), \
         patch.object(installer, "_task_ha_trigger_avvio", return_value=False), \
         patch("subprocess.run") as mock_idle, \
         patch.object(installer, "registra_avvio_automatico_lhm") as mock_reg_idle:
        ok_idle, msg_idle = installer.bonifica_task_lhm(str(tmp_path), exe_path=str(exe_path))
    assert (ok_idle, msg_idle) == (True, "")
    mock_idle.assert_not_called()
    mock_reg_idle.assert_not_called()


def test_avvia_libre_hardware_monitor_admin_senza_task(tmp_path):
    exe_path = tmp_path / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")

    with (
        patch.object(installer, "_lhm_web_server_attivo", return_value=False),
        patch.object(installer, "_lhm_processo_attivo", return_value=False),
        patch.object(installer, "trova_libre_hardware_monitor", return_value=str(exe_path)),
        patch.object(installer, "_trova_task_avvio_lhm_esistente", return_value=None),
        patch.object(installer, "_e_amministratore", return_value=True),
        patch("subprocess.Popen") as mock_popen,
        patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac,
    ):
        ok, msg = installer.avvia_libre_hardware_monitor(str(tmp_path), silenzioso=False)
    assert ok is True
    assert "admin" in msg.lower()
    mock_popen.assert_called_once()
    assert mock_popen.call_args[0][0] == [str(exe_path)]
    mock_uac.assert_not_called()


def test_elenca_task_lhm_veloce_e_percorso_winget_configurabile(tmp_path):
    # solo_noti=True interroga solo i nomi noti (niente CSV /V)
    def _fake_query(cmd, **_kwargs):
        if "/TN" in cmd and "LibreHardwareMonitor_Auto" in cmd:
            return MagicMock(returncode=0)
        return MagicMock(returncode=1)

    with patch("subprocess.run", side_effect=_fake_query) as mock_q:
        trovati = installer._elenca_task_lhm(solo_noti=True)
    assert trovati == ["LibreHardwareMonitor_Auto"]
    assert all("/TN" in c.args[0] for c in mock_q.call_args_list)

    # _percorso_lhm_configurabile accetta sia tools/LibreHardwareMonitor sia LOCALAPPDATA (WinGet)
    local_app = tmp_path / "LocalAppData"
    winget_exe = local_app / "Microsoft" / "WinGet" / "Packages" / "LHM" / "LibreHardwareMonitor.exe"
    winget_exe.parent.mkdir(parents=True)
    winget_exe.write_bytes(b"MZ")
    pf_exe = tmp_path / "ProgramFiles" / "LibreHardwareMonitor.exe"
    pf_exe.parent.mkdir(parents=True)
    pf_exe.write_bytes(b"MZ")
    with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}):
        assert installer._percorso_lhm_configurabile(str(winget_exe), str(tmp_path)) is True
        assert installer._percorso_lhm_configurabile(str(pf_exe), str(tmp_path)) is False


def test_genera_xml_task_lhm_ondemand_contiene_userid(tmp_path):
    exe_path = tmp_path / "LibreHardwareMonitor.exe"
    with patch.dict(os.environ, {"USERDOMAIN": "MYPC", "USERNAME": "Paolo"}, clear=False):
        xml_con_user = installer._genera_xml_task_lhm_ondemand(str(exe_path))
    assert "<UserId>MYPC\\Paolo</UserId>" in xml_con_user
    assert "<Triggers />" in xml_con_user
    assert "<RunLevel>HighestAvailable</RunLevel>" in xml_con_user

    with patch.dict(os.environ, {"USERDOMAIN": "", "USERNAME": ""}, clear=False):
        xml_senza_user = installer._genera_xml_task_lhm_ondemand(str(exe_path))
    assert "<UserId>" not in xml_senza_user
    assert "<LogonType>InteractiveToken</LogonType>" in xml_senza_user


def test_ha_task_lhm_da_bonificare_e_bonifica_uac(tmp_path):
    exe_path = tmp_path / "LibreHardwareMonitor.exe"
    exe_path.write_bytes(b"MZ")

    with patch.object(installer, "_elenca_task_lhm", return_value=["LibreHardwareMonitor_Auto", installer.LHM_AUTOSTART_TASK_NAME]), \
         patch.object(installer, "_task_ha_trigger_avvio", side_effect=[True, False]):
        assert installer.ha_task_lhm_da_bonificare() == ["LibreHardwareMonitor_Auto", installer.LHM_AUTOSTART_TASK_NAME]

    with patch.object(installer, "_elenca_task_lhm", return_value=[installer.LHM_AUTOSTART_TASK_NAME]), \
         patch.object(installer, "_task_ha_trigger_avvio", return_value=False):
        assert installer.ha_task_lhm_da_bonificare() == []

    # 1. Utente non Admin con consenti_uac=True e UAC accettato -> PowerShell elevato elimina entrambi i task e ricrea on-demand
    with patch.object(installer, "_e_amministratore", return_value=False), \
         patch.object(installer, "ha_task_lhm_da_bonificare", return_value=["LibreHardwareMonitor_Auto", installer.LHM_AUTOSTART_TASK_NAME]), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        ok_uac, msg_uac = installer.bonifica_task_lhm(str(tmp_path), exe_path=str(exe_path), consenti_uac=True)

    assert ok_uac is True
    assert "uac" in msg_uac.lower()
    mock_uac.assert_called_once()
    args_call = mock_uac.call_args[0]
    assert args_call[1] == "runas"
    assert args_call[2] == "powershell.exe"
    encoded_cmd = args_call[3].split("-EncodedCommand ")[1]
    decoded_script = base64.b64decode(encoded_cmd).decode("utf-16-le")
    assert "schtasks.exe /Delete /TN 'LibreHardwareMonitor_Auto' /F" in decoded_script
    assert f"schtasks.exe /Delete /TN '{installer.LHM_AUTOSTART_TASK_NAME}' /F" in decoded_script
    assert "taskkill.exe /IM LibreHardwareMonitor.exe /T /F" in decoded_script
    assert f"Register-ScheduledTask -TaskName '{installer.LHM_AUTOSTART_TASK_NAME}'" in decoded_script
    assert f"Start-ScheduledTask -TaskName '{installer.LHM_AUTOSTART_TASK_NAME}'" in decoded_script

    # 2. UAC annullato dall'utente -> False con messaggio esplicativo
    with patch.object(installer, "_e_amministratore", return_value=False), \
         patch.object(installer, "ha_task_lhm_da_bonificare", return_value=["LibreHardwareMonitor_Auto"]), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        ok_cancel, msg_cancel = installer.bonifica_task_lhm(str(tmp_path), exe_path=str(exe_path), consenti_uac=True)

    assert ok_cancel is False
    assert "annullata" in msg_cancel.lower()

    # 3. Admin con schtasks /Create fallito -> esegue fallback PowerShell Register-ScheduledTask via subprocess.run
    with patch.object(installer, "_e_amministratore", return_value=True), \
         patch.object(installer, "ha_task_lhm_da_bonificare", return_value=["LibreHardwareMonitor_Auto"]), \
         patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run_fb, \
         patch.object(installer, "_conta_processi_lhm", return_value=1), \
         patch.object(installer, "registra_avvio_automatico_lhm", return_value=(False, "errore xml")):
        ok_fb, _ = installer.bonifica_task_lhm(str(tmp_path), exe_path=str(exe_path))

    assert ok_fb is True
    assert any(
        c.args[0][0] == "powershell" and "-EncodedCommand" in c.args[0]
        for c in mock_run_fb.call_args_list
    )


def test_python_version_check_e_download_ufficiale(tmp_path):
    assert installer._parse_version_tuple("Python 3.15.3") == (3, 15, 3)
    assert installer._parse_version_tuple("invalido") is None

    # Allowlist URL Python (solo HTTPS su www.python.org)
    assert installer._is_trusted_python_url("https://www.python.org/ftp/python/3.15.3/python-3.15.3-amd64.exe") is True
    assert installer._is_trusted_python_url("http://www.python.org/ftp/python/3.15.3/python-3.15.3-amd64.exe") is False
    assert installer._is_trusted_python_url("https://evil.example.com/python.exe") is False
    assert installer._is_trusted_python_url("") is False

    # Selezione ultima release stabile Python 3 (scarta pre-release)
    payload = [
        {"name": "Python 3.16.0a1", "slug": "python-3160a1", "is_published": True, "pre_release": True, "is_latest": False},
        {"name": "Python 3.14.11", "slug": "python-31411", "is_published": True, "pre_release": False, "is_latest": False},
        {"name": "Python 3.15.3", "slug": "python-3153", "is_published": True, "pre_release": False, "is_latest": True},
    ]
    fake_resp = _FakeHTTPResponse(json.dumps(payload).encode("utf-8"), url=installer.PYTHON_RELEASES_API)
    with patch("urllib.request.urlopen", return_value=fake_resp), \
         patch.dict(os.environ, {"PROCESSOR_ARCHITECTURE": "AMD64"}):
        info = installer.ottieni_ultima_versione_python()
    assert info is not None
    assert info["versione"] == "3.15.3"
    assert info["tupla"] == (3, 15, 3)
    assert info["installer_url"] == "https://www.python.org/ftp/python/3.15.3/python-3.15.3-amd64.exe"
    assert info["pagina_url"] == "https://www.python.org/downloads/release/python-3153/"

    # Confronto aggiornamento disponibile vs aggiornato vs offline
    with patch.object(installer, "ottieni_ultima_versione_python", return_value=info):
        up = installer.verifica_aggiornamento_python(versione_corrente=(3, 12, 10))
        same = installer.verifica_aggiornamento_python(versione_corrente=(3, 15, 3))
    assert up["controllato"] is True and up["aggiornamento_disponibile"] is True
    assert same["controllato"] is True and same["aggiornamento_disponibile"] is False

    with patch.object(installer, "ottieni_ultima_versione_python", return_value=None):
        off = installer.verifica_aggiornamento_python(versione_corrente=(3, 12, 10))
    assert off["controllato"] is False and off["aggiornamento_disponibile"] is False

    # Blocco URL non affidabile + blocco dimensione > 100 MB
    ok_bad, msg_bad = installer.scarica_e_avvia_installer_python("https://evil.example.com/p.exe", "3.15.3")
    assert ok_bad is False and "non valido" in msg_bad.lower()

    big_resp = _FakeHTTPResponse(b"x")
    big_resp.headers = {"Content-Length": str(installer.LHM_MAX_DOWNLOAD_BYTES + 1)}
    with patch("urllib.request.urlopen", return_value=big_resp):
        ok_big, msg_big = installer.scarica_e_avvia_installer_python(info["installer_url"], "3.15.3")
    assert ok_big is False and "100 mb" in msg_big.lower()

    # Download valido -> salva in temp e avvia con PrependPath=1 senza shell=True
    exe_resp = _FakeHTTPResponse(b"MZ_FAKE_PYTHON_INSTALLER", url=info["installer_url"])
    with patch("tempfile.gettempdir", return_value=str(tmp_path)), \
         patch("urllib.request.urlopen", return_value=exe_resp), \
         patch("subprocess.Popen") as mock_popen:
        ok_dl, msg_dl = installer.scarica_e_avvia_installer_python(info["installer_url"], "3.15.3")
    assert ok_dl is True
    assert "3.15.3" in msg_dl
    mock_popen.assert_called_once()
    popen_args = mock_popen.call_args[0][0]
    assert popen_args[0].endswith("python-3.15.3-installer.exe")
    assert "/passive" in popen_args and "PrependPath=1" in popen_args
    assert os.path.isfile(popen_args[0])


def test_install_bat_auto_download_python():
    bat_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "install.bat")
    with open(bat_path, "r", encoding="utf-8") as f:
        contenuto = f.read()
    assert "sys.version_info >= (3, 10)" in contenuto
    assert "https://www.python.org/api/v2/downloads/release/" in contenuto
    assert "PrependPath=1" in contenuto
    assert ":detect_python" in contenuto


def test_auto_upgrade_venv_e_rollback(tmp_path):
    from types import SimpleNamespace

    # 1. scarica_e_avvia_installer_python(attendi=True) usa subprocess.run e pulisce il temp
    url_exe = "https://www.python.org/ftp/python/3.15.3/python-3.15.3-amd64.exe"
    exe_resp = _FakeHTTPResponse(b"MZ_FAKE", url=url_exe)
    with patch("tempfile.gettempdir", return_value=str(tmp_path)), \
         patch("urllib.request.urlopen", return_value=exe_resp), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as mock_run:
        ok, msg = installer.scarica_e_avvia_installer_python(url_exe, "3.15.3", attendi=True)
    assert ok is True and "installato con successo" in msg.lower()
    assert "/passive" in mock_run.call_args[0][0]
    assert not os.path.exists(str(tmp_path / "python-3.15.3-installer.exe"))

    exe_fail_resp = _FakeHTTPResponse(b"MZ_FAKE", url=url_exe)
    with patch("tempfile.gettempdir", return_value=str(tmp_path)), \
         patch("urllib.request.urlopen", return_value=exe_fail_resp), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=1602)):
        ok_f, msg_f = installer.scarica_e_avvia_installer_python(url_exe, "3.15.3", attendi=True)
    assert ok_f is False and "1602" in msg_f

    # 2. Lettura pyvenv.cfg e trova_python_installato (esclude .venv e sceglie versione piu alta)
    venv_dir = tmp_path / ".venv"
    venv_dir.mkdir()
    (venv_dir / "pyvenv.cfg").write_text("home = C:\\Py312\nversion = 3.12.10\n", encoding="utf-8")
    assert installer._versione_pyvenv_cfg(str(tmp_path)) == (3, 12, 10)

    py_venv = tmp_path / ".venv" / "Scripts" / "python.exe"
    py_venv.parent.mkdir(parents=True)
    py_venv.write_text("", encoding="utf-8")
    py_312 = tmp_path / "Python312" / "python.exe"
    py_312.parent.mkdir()
    py_312.write_text("", encoding="utf-8")
    py_315 = tmp_path / "Python315" / "python.exe"
    py_315.parent.mkdir()
    py_315.write_text("", encoding="utf-8")
    (tmp_path / "Python315" / "pythonw.exe").write_text("", encoding="utf-8")

    with patch.object(installer, "_candidati_python_registry", return_value=[str(py_venv), str(py_312)]), \
         patch.object(installer, "_candidati_python_filesystem", return_value=[str(py_315)]), \
         patch.object(installer, "_versione_eseguibile_python", side_effect=lambda p: (3, 15, 3) if "315" in p else (3, 12, 10)):
        trovato = installer.trova_python_installato(versione_min=(3, 15, 0), base_dir=str(tmp_path))
    assert trovato == str(py_315)

    # 3. avvia_upgrade_venv_esterno rifiuta exe in .venv e usa pythonw.exe esterno
    ok_in, _ = installer.avvia_upgrade_venv_esterno(str(py_venv), base_dir=str(tmp_path))
    assert ok_in is False

    with patch("subprocess.Popen") as mock_up_popen:
        ok_ext, _ = installer.avvia_upgrade_venv_esterno(str(py_315), base_dir=str(tmp_path), wait_pid=1234, relaunch=True)
    assert ok_ext is True
    up_cmd = mock_up_popen.call_args[0][0]
    assert up_cmd[0].endswith("pythonw.exe")
    assert "--upgrade-venv" in up_cmd and "--wait-pid" in up_cmd and "1234" in up_cmd

    # 4. esegui_upgrade_venv: successo con backup esterno in %TEMP% rimosso + relaunch
    (venv_dir / "old_marker.txt").write_text("old", encoding="utf-8")
    fake_temp = tmp_path / "sys_temp"
    fake_temp.mkdir()

    def _fake_create_venv(cmd, **_kwargs):
        os.makedirs(venv_dir / "Scripts", exist_ok=True)
        (venv_dir / "Scripts" / "pythonw.exe").write_text("", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with patch("tempfile.gettempdir", return_value=str(fake_temp)), \
         patch("subprocess.run", side_effect=_fake_create_venv), \
         patch.object(installer, "step_installa_dipendenze", return_value=(True, "Deps OK")), \
         patch("subprocess.Popen") as mock_relaunch:
        bak_atteso = installer._percorso_backup_venv(str(tmp_path))
        ok_up, _ = installer.esegui_upgrade_venv(base_dir=str(tmp_path), wait_pid=None, relaunch=True)
    assert ok_up is True
    assert not os.path.exists(bak_atteso)
    assert not (tmp_path / ".venv.bak").exists()
    mock_relaunch.assert_called_once()

    # 5. esegui_upgrade_venv: rollback automatico se step_installa_dipendenze fallisce
    (venv_dir / "marker_ok.txt").write_text("keep", encoding="utf-8")
    with patch("tempfile.gettempdir", return_value=str(fake_temp)), \
         patch("subprocess.run", side_effect=_fake_create_venv), \
         patch.object(installer, "step_installa_dipendenze", return_value=(False, "pip offline")):
        bak_rb = installer._percorso_backup_venv(str(tmp_path))
        ok_rb, msg_rb = installer.esegui_upgrade_venv(base_dir=str(tmp_path), wait_pid=None, relaunch=True)
    assert ok_rb is False and "rollback" in msg_rb.lower()
    assert (venv_dir / "marker_ok.txt").exists()
    assert not os.path.exists(bak_rb)
    assert not (tmp_path / ".venv.bak").exists()

    # 6. Copertura helper di discovery, version check, mismatch step_crea_venv e CLI/GUI --upgrade-venv
    assert isinstance(installer._candidati_python_registry(), list)
    assert isinstance(installer._candidati_python_filesystem(), list)
    import sys
    ver_cur = installer._versione_eseguibile_python(sys.executable)
    assert ver_cur == tuple(sys.version_info[:3])
    assert installer._versione_eseguibile_python(str(tmp_path / "missing.exe")) is None

    # Mismatch pyvenv.cfg (es. 3.10 su host 3.12+) triggera ricreazione .venv
    venv_py = venv_dir / "Scripts" / "python.exe"
    venv_py.write_text("", encoding="utf-8")
    (venv_dir / "pyvenv.cfg").write_text("version = 3.10.0\n", encoding="utf-8")
    logs_venv: list[str] = []
    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as m_venv:
        ok_mm, _ = installer.step_crea_venv(str(tmp_path), python_exe=r"C:\External\python.exe", log_cb=logs_venv.append)
    assert ok_mm is True and m_venv.called
    assert any("cambio versione python" in x.lower() for x in logs_venv)

    # _pid_ancora_attivo, _attendi_chiusura_pid, _estrai_wait_pid e main --upgrade-venv fallback headless
    assert installer._pid_ancora_attivo(os.getpid()) is True
    assert installer._estrai_wait_pid(["--upgrade-venv", "--wait-pid", "4242"]) == 4242
    assert installer._estrai_wait_pid(["--upgrade-venv"]) is None
    with patch.object(installer, "_pid_ancora_attivo", side_effect=[True, False]), \
         patch("time.sleep"):
        installer._attendi_chiusura_pid(4242, timeout_sec=1.0)

    with patch("tkinter.Tk", side_effect=tk.TclError("no display")), \
         patch.object(installer, "esegui_upgrade_venv", return_value=(True, "OK")) as mock_cli_up:
        assert installer.main(["--upgrade-venv", "--wait-pid", "4242", "--no-relaunch"]) == 0
    mock_cli_up.assert_called_once()


def test_protezione_venv_bak_gitignore_e_pulizia(tmp_path):
    import stat

    repo_root = os.path.dirname(os.path.dirname(__file__))
    gitignore = (os.path.join(repo_root, ".gitignore"))
    with open(gitignore, "r", encoding="utf-8") as f:
        regole = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]
    for pattern in (".venv/", ".venv.bak/", ".venv.*/", "venv.*/", "*.bak/"):
        assert pattern in regole

    # _e_dentro_venv deve bloccare anche .venv.bak\Scripts\python.exe oltre a .venv
    bak_py = tmp_path / ".venv.bak" / "Scripts" / "python.exe"
    bak_py.parent.mkdir(parents=True)
    bak_py.write_text("", encoding="utf-8")
    ext_py = tmp_path / "Python315" / "python.exe"
    ext_py.parent.mkdir(parents=True)
    ext_py.write_text("", encoding="utf-8")
    assert installer._e_dentro_venv(str(bak_py), base_dir=str(tmp_path)) is True
    assert installer._e_dentro_venv(str(ext_py), base_dir=str(tmp_path)) is False

    # _percorso_backup_venv usa TEMP sullo stesso drive e .venv.bak su drive diversi
    with patch("tempfile.gettempdir", return_value=r"C:\Temp"):
        assert installer._percorso_backup_venv(r"C:\PC_Agent_AI").startswith(r"C:\Temp")
        assert installer._percorso_backup_venv(r"D:\PC_Agent_AI") == r"D:\PC_Agent_AI\.venv.bak"

    # _rimuovi_dir_con_retry rimuove anche file read-only
    ro_dir = tmp_path / "ro_bak" / "Scripts"
    ro_dir.mkdir(parents=True)
    ro_file = ro_dir / "python.exe"
    ro_file.write_bytes(b"MZ")
    os.chmod(ro_file, stat.S_IREAD)
    assert installer._rimuovi_dir_con_retry(str(tmp_path / "ro_bak"), tentativi=2) is True
    assert not (tmp_path / "ro_bak").exists()

    # pulisci_backup_venv_residuo rimuove .venv.bak solo se .venv\Scripts\python.exe esiste
    assert installer.pulisci_backup_venv_residuo(str(tmp_path)) is False
    assert bak_py.exists()
    venv_py = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"MZ")
    assert installer.pulisci_backup_venv_residuo(str(tmp_path)) is True
    assert not (tmp_path / ".venv.bak").exists()


def test_upgrade_venv_gui_progress_e_rollback_error(tk_root, tmp_path):
    win = tk.Toplevel(tk_root)
    win.withdraw()
    try:
        with patch("threading.Thread"):
            gui = installer.UpgradeVenvGUI(win, base_dir=str(tmp_path), wait_pid=None, relaunch=False)
        gui.root.after = lambda _delay, fn, *args: fn(*args)
        win.update_idletasks()
        with patch.object(installer, "esegui_upgrade_venv", return_value=(False, "errore simulato")):
            gui._esegui()
            win.update_idletasks()
        assert "errore" in gui.lbl_stato.cget("text").lower()
        assert str(gui.btn_chiudi.cget("state")) == "normal"
    finally:
        if win.winfo_exists():
            win.destroy()


def test_assicura_dotnet_desktop_runtime_rilevamento_e_install(tmp_path):
    lhm_exe = tmp_path / "LibreHardwareMonitor.exe"
    lhm_exe.write_bytes(b"MZ")
    (tmp_path / "LibreHardwareMonitor.runtimeconfig.json").write_text(
        json.dumps({"runtimeOptions": {"tfm": "net10.0-windows"}}),
        encoding="utf-8",
    )
    assert installer._rileva_dotnet_major_da_lhm(str(lhm_exe)) == 10

    # Allowlist URL Microsoft
    assert installer._is_trusted_dotnet_url("https://builds.dotnet.microsoft.com/dotnet/Runtime/10.0.3/a.exe") is True
    assert installer._is_trusted_dotnet_url("http://builds.dotnet.microsoft.com/a.exe") is False
    assert installer._is_trusted_dotnet_url("https://evil.example.com/a.exe") is False

    # Rilevamento da cartella ProgramFiles\dotnet\shared\Microsoft.WindowsDesktop.App\10.0.3
    pf_dir = tmp_path / "ProgramFiles"
    (pf_dir / "dotnet" / "shared" / "Microsoft.WindowsDesktop.App" / "10.0.3").mkdir(parents=True)
    with patch.dict("os.environ", {"ProgramFiles": str(pf_dir)}):
        assert installer._dotnet_desktop_runtime_installato(10) is True
        ok, msg = installer.assicura_dotnet_desktop_runtime(10)
        assert ok is True
        assert "già installato" in msg

    # Installazione automatica tramite winget se assente
    with patch.object(installer, "_dotnet_desktop_runtime_installato", return_value=False), \
         patch("shutil.which", return_value="winget.exe"), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as m_run:
        ok_w, msg_w = installer.assicura_dotnet_desktop_runtime(10)
    assert ok_w is True
    assert "winget" in msg_w
    assert m_run.call_args[0][0][0] == "winget"

