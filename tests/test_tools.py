import ctypes
import io
import json
import os
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import psutil
import pytest
from modules import tools


class _FakeResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_trova_nvidia_smi():
    with patch("shutil.which", return_value=r"C:\Windows\System32\nvidia-smi.exe"):
        assert tools._trova_nvidia_smi().endswith("nvidia-smi.exe")
    with patch("shutil.which", return_value=None), patch("os.path.exists", return_value=False):
        assert tools._trova_nvidia_smi() == "nvidia-smi"


def test_analizza_sistema():
    p1 = SimpleNamespace(info={"pid": 10, "ppid": 4, "name": "appA.exe", "cpu_percent": 25.0, "memory_info": SimpleNamespace(rss=500 * 1024 * 1024)})
    p2 = SimpleNamespace(info={"pid": 20, "ppid": 10, "name": "appB.exe", "cpu_percent": 5.0, "memory_info": SimpleNamespace(rss=900 * 1024 * 1024)})
    p3 = SimpleNamespace(info={"pid": 0, "ppid": 0, "name": "System Idle Process", "cpu_percent": 90.0, "memory_info": None})
    fake_ram = SimpleNamespace(percent=42.0, used=10 * 1024**3, total=24 * 1024**3)
    with patch("psutil.cpu_percent", return_value=15.0), \
         patch("psutil.virtual_memory", return_value=fake_ram), \
         patch("psutil.process_iter", return_value=[p1, p2, p3]):
        res = tools.analizza_sistema()
    assert res["cpu_percent"] == 15.0
    assert res["top_processi_cpu"][0]["name"] == "appA.exe"
    assert res["top_processi_ram"][0]["name"] == "appB.exe"
    assert res["top_processi_ram"][0]["ram_mb"] == 900.0
    assert "appA.exe (10)" in res["top_processi_ram"][0]["parent"]
    assert res["top_app_ram"][0]["name"] == "appB.exe"
    assert res["top_app_ram"][0]["istanze"] == 1


def test_monitora_gpu_success_and_error():
    sample = "NVIDIA GeForce RTX 3070, 12, 41, 1024, 8192, 30.5, 45, 1725, P2\n"
    with patch("modules.tools._monitora_gpu_nvml", return_value=None), \
         patch("subprocess.check_output", return_value=sample):
        res = tools.monitora_gpu()
    assert res["gpu"] == "NVIDIA GeForce RTX 3070"
    assert res["utilizzo_num"] == 12
    assert res["temperatura_num"] == 41
    assert res["ventola_percent"] == "45%"
    assert res["clock_mhz"] == "1725 MHz"

    with patch("modules.tools._monitora_gpu_nvml", return_value=None), \
         patch("subprocess.check_output", side_effect=FileNotFoundError("no smi")):
        err = tools.monitora_gpu()
    assert "errore" in err


def test_monitora_gpu_nvml_in_process():
    fake_nvml = MagicMock()
    fake_nvml.NVML_TEMPERATURE_GPU = 0
    fake_nvml.NVML_CLOCK_GRAPHICS = 0
    fake_nvml.nvmlDeviceGetHandleByIndex.return_value = "h0"
    fake_nvml.nvmlDeviceGetName.return_value = b"NVIDIA GeForce RTX 3070"
    fake_nvml.nvmlDeviceGetUtilizationRates.return_value = SimpleNamespace(gpu=35)
    fake_nvml.nvmlDeviceGetTemperature.return_value = 54
    fake_nvml.nvmlDeviceGetMemoryInfo.return_value = SimpleNamespace(used=2048 * 1024 * 1024, total=8192 * 1024 * 1024)
    fake_nvml.nvmlDeviceGetPowerUsage.return_value = 115500
    fake_nvml.nvmlDeviceGetFanSpeed.return_value = 48
    fake_nvml.nvmlDeviceGetClockInfo.return_value = 1920
    fake_nvml.nvmlDeviceGetPerformanceState.return_value = 0

    tools._chiudi_nvml()
    with patch.dict("sys.modules", {"pynvml": fake_nvml}):
        res = tools.monitora_gpu()
    assert res["gpu"] == "NVIDIA GeForce RTX 3070"
    assert res["utilizzo_num"] == 35
    assert res["temperatura_num"] == 54
    assert res["vram_usata_mb"] == "2048"
    assert res["vram_totale_mb"] == "8192"
    assert res["consumo_watt"] == "115.50 W"
    assert res["ventola_percent"] == "48%"
    assert res["clock_mhz"] == "1920 MHz"
    assert res["pstate"] == "P0"
    tools._chiudi_nvml()


def test_leggi_sensori_cpu_and_offline():
    lhm_data = {
        "Children": [
            {
                "Text": "CPU",
                "Children": [
                    {"Text": "CPU Package", "Value": "42,5 °C"},
                    {"Text": "CPU Package", "Value": "22,1 W"},
                ],
            },
            {
                "Text": "Fans",
                "Children": [
                    {"Text": "Fan #1", "Value": "1500 RPM"},
                    {"Text": "Fan #2", "Value": "0 RPM"},
                    {"Text": "GPU Fan 1", "Value": "1200 RPM"},
                ],
            },
        ]
    }
    with patch("urllib.request.urlopen", return_value=_FakeResponse(lhm_data)):
        res = tools.leggi_sensori_cpu()
        assert res["temperatura_c"] == "42,5 °C"
        assert res["potenza_w"] == "22,1 W"
        assert res["ventole_rpm"] == ["F1: 1500 RPM"]
        assert tools.leggi_temp_cpu() == "42,5 °C"

    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        res_off = tools.leggi_sensori_cpu()
        assert "avvia LHM" in res_off["temperatura_c"]
        assert res_off["ventole_rpm"] == []


def test_dischi_helpers():
    parts = [
        SimpleNamespace(device="C:\\", mountpoint="C:\\", fstype="NTFS", opts="rw,fixed"),
        SimpleNamespace(device="D:\\", mountpoint="D:\\", fstype="NTFS", opts="rw,fixed"),
        SimpleNamespace(device="G:\\", mountpoint="G:\\", fstype="", opts="cdrom"),
    ]
    with patch("psutil.disk_partitions", return_value=parts):
        assert tools.elenca_lettere_dischi() == ["C", "D"]

    with patch("subprocess.check_output", return_value="C:PhysicalDrive0\nD:PhysicalDrive1\n"):
        assert tools.mappa_dischi_fisici() == {"C": "PhysicalDrive0", "D": "PhysicalDrive1"}
        assert tools.mappa_dischi_fisici(("C",)) == {"C": "PhysicalDrive0"}

    fake_usage = SimpleNamespace(used=100 * 1024**3, free=50 * 1024**3, total=150 * 1024**3, percent=66.7)
    with patch("psutil.disk_partitions", return_value=parts), patch("psutil.disk_usage", return_value=fake_usage):
        arch = tools.monitora_archiviazione()
    assert len(arch) == 2
    assert arch[0]["unita"] == "C:\\"


def test_info_banchi_ram_dual_and_single():
    dual_json = json.dumps([
        {"BankLabel": "BANK 0", "DeviceLocator": "ChannelA-DIMM0", "PartNumber": "CMK8G", "Capacity": 8 * 1024**3, "ConfiguredClockSpeed": 2133, "ConfiguredVoltage": 1200, "SMBIOSMemoryType": 26},
        {"BankLabel": "BANK 2", "DeviceLocator": "ChannelB-DIMM0", "PartNumber": "CMK8G", "Capacity": 8 * 1024**3, "ConfiguredClockSpeed": 2133, "ConfiguredVoltage": 1200, "SMBIOSMemoryType": 26},
    ])
    with patch("subprocess.check_output", return_value=dual_json):
        res = tools.info_banchi_ram()
    assert res["totale_gb"] == 16
    assert res["modalita_canale"] == "Dual Channel"
    assert res["tipo"] == "DDR4"
    assert res["frequenza_mhz"] == 2133

    single_json = json.dumps(
        {"BankLabel": "BANK 0", "DeviceLocator": "ChannelA-DIMM0", "PartNumber": "", "Capacity": 8 * 1024**3, "Speed": 3200, "ConfiguredVoltage": 0, "SMBIOSMemoryType": 26}
    )
    with patch("subprocess.check_output", return_value=single_json):
        res_s = tools.info_banchi_ram()
    assert res_s["modalita_canale"] == "Single Channel"
    assert res_s["banchi"][0]["voltaggio"] == "N/D"


def test_rete_and_ping_including_dast():
    stats = {
        "Loopback Pseudo-Interface 1": SimpleNamespace(isup=True, speed=1000),
        "Ethernet": SimpleNamespace(isup=True, speed=1000),
    }
    addrs = {
        "Ethernet": [SimpleNamespace(family=socket.AF_INET, address="192.168.1.50")],
    }
    with patch("psutil.net_if_stats", return_value=stats), patch("psutil.net_if_addrs", return_value=addrs):
        net = tools.info_rete_attiva()
    assert net == {"nome": "Ethernet", "ip": "192.168.1.50", "link_mbps": 1000}

    with patch("psutil.net_if_stats", return_value={}):
        assert tools.info_rete_attiva()["nome"] == "Offline"

    assert tools.formatta_velocita_rete(250_000) == "2.00 Mbps"
    assert tools.formatta_velocita_rete(12_500) == "100.0 Kbps"

    with patch("subprocess.check_output", return_value="Risposta da 1.1.1.1: byte=32 durata=14ms TTL=57"):
        assert tools.misura_ping("1.1.1.1")["stato"] == "14 ms"
    with patch("subprocess.check_output", return_value="Reply from 1.1.1.1: time<1ms"):
        assert tools.misura_ping("1.1.1.1")["stato"] == "<1 ms"
    with patch("subprocess.check_output", return_value="Richiesta scaduta."):
        assert tools.misura_ping("1.1.1.1")["stato"] == "Timeout"

    # DAST / Pentest: command injection & flag injection
    for bad in ("1.1.1.1 & calc.exe", "-t", "/?", "", "host;whoami"):
        assert tools.misura_ping(bad)["stato"] == "Host non valido"

    # Ping nativo in-process (IcmpSendEcho) senza subprocess
    with patch("modules.tools._ping_icmp_in_process", return_value={"host": "1.1.1.1", "ms": 9, "stato": "9 ms"}) as mock_icmp:
        res_icmp = tools.misura_ping("1.1.1.1")
    assert res_icmp == {"host": "1.1.1.1", "ms": 9, "stato": "9 ms"}
    mock_icmp.assert_called_once()

    # Keep-alive LHM e skip parsing dischi (includi_dischi=False usa cache)
    tools._LHM_DISCHI_CACHE = {"samsung": {"temp_num": 36}}
    fake_lhm_min = {"Children": [{"Text": "CPU Package", "Value": "41,0 °C"}]}
    with patch("modules.tools._scarica_json_lhm", return_value=fake_lhm_min):
        res_fast = tools.leggi_sensori_lhm(includi_dischi=False)
    assert res_fast["temperatura_c"] == "41,0 °C"
    assert res_fast["dischi_lhm"] == {"samsung": {"temp_num": 36}}
    tools._LHM_DISCHI_CACHE = {}


def test_piano_energetico_e_modalita(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    with patch("subprocess.check_output", return_value="GUID: 381b4222-f694-41f0-9685-ff5bb260df2e (Bilanciato)"):
        assert tools.piano_energetico_attivo()["modalita"] == "bilanciato"
    with patch("subprocess.check_output", return_value="GUID: 11111111-1111-1111-1111-111111111111 (Prestazioni eccellenti)"):
        assert tools.piano_energetico_attivo()["modalita"] == "gaming"

    fake_proc = MagicMock()
    fake_proc.info = {"name": "chrome.exe", "memory_info": SimpleNamespace(rss=512 * 1024 * 1024)}
    prot_proc = MagicMock()
    prot_proc.info = {"name": "discord.exe", "memory_info": SimpleNamespace(rss=200 * 1024 * 1024)}

    fake_vm = SimpleNamespace(used=8 * 1024**3)
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.piano_energetico_attivo", return_value={"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "nome": "Bilanciato", "modalita": "bilanciato"}), \
         patch("modules.tools._trova_o_crea_prestazioni_eccellenti", return_value="11111111-1111-1111-1111-111111111111"), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as mock_run, \
         patch("modules.tools.applica_ottimizzazioni_registro_gaming", return_value=["Windows Game Mode ON", "Notifiche Toast OFF"]), \
         patch("modules.tools.applica_fps_cap_gaming", return_value={"applicato": True, "target_fps": 72, "refresh_hz": 75, "messaggio": "Limite FPS NVIDIA (Max Frame Rate): 72 FPS (monitor principale 2560x1080 @ 75 Hz, margine -3 Hz)."}), \
         patch("modules.tools.applica_tuning_nvidia_gaming", return_value={"applicato": False, "messaggio": ""}), \
         patch("modules.tools.attiva_game_mode_windows", return_value=None), \
         patch("modules.tools.applica_boost_processi_gioco", return_value={"processi": [], "nuovi": [], "messaggio": ""}), \
         patch("modules.tools.ottimizza_cpu_background_dinamico", return_value={"nuovi": [], "totale": 0, "messaggio": ""}), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"attivo": True, "ms": 0.5, "messaggio": "Timer Resolution Windows (stile ISLC): 0.50 ms attivata (zero UAC)."}), \
         patch("modules.tools.avvia_guardiano_islc", return_value=False), \
         patch("modules.tools.imposta_priorita_processo_corrente", return_value=True) as mock_prio, \
         patch("psutil.virtual_memory", return_value=fake_vm), \
         patch("psutil.wait_procs", return_value=([], [])), \
         patch("psutil.process_iter", return_value=[fake_proc, prot_proc]):
        msg = tools.attiva_modalita_prestazioni()
    assert "Prestazioni eccellenti" in msg
    assert "USB Suspend OFF" in msg
    assert "Windows Game Mode ON" in msg
    assert "72 FPS" in msg
    assert "chrome.exe" in msg
    assert "512.0 MB" in msg
    assert "BELOW_NORMAL" in msg
    fake_proc.terminate.assert_called_once()
    prot_proc.terminate.assert_not_called()
    mock_prio.assert_called_once_with(True)
    assert mock_run.called

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("subprocess.run") as mock_run2, \
         patch("modules.tools.ripristina_ottimizzazioni_registro_gaming", return_value=4), \
         patch("modules.tools.ripristina_fps_cap_gaming", return_value=" Limite FPS NVIDIA rimosso (Disattivato)."), \
         patch("modules.tools.ripristina_tuning_nvidia_gaming", return_value=""), \
         patch("modules.tools.ripristina_game_mode_windows", return_value=None), \
         patch("modules.tools.applica_boost_processi_gioco", return_value={"processi": [], "nuovi": [], "messaggio": ""}), \
         patch("modules.tools.ottimizza_cpu_background_dinamico", return_value={"ripristinati": 0, "messaggio": ""}), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"attivo": False, "ms": 15.63, "messaggio": " Timer Resolution ripristinata (15.63 ms)."}), \
         patch("modules.tools.ferma_guardiano_islc"), \
         patch("modules.tools.imposta_priorita_processo_corrente", return_value=True) as mock_prio2:
        res_bil = tools.ripristina_modalita_bilanciata()
        assert "Bilanciato" in res_bil
        assert "4 impostazioni" in res_bil
        assert "Limite FPS NVIDIA rimosso" in res_bil
        mock_run2.assert_called_once()
        mock_prio2.assert_called_once_with(False)


def test_gaming_tuning_powercfg_and_dast():
    valid_guid = "11111111-1111-1111-1111-111111111111"
    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as mock_run:
        res = tools._ottimizza_piano_gaming(valid_guid)
    assert res == [
        "USB Suspend OFF",
        "PCIe Power Mgmt OFF",
        "Disk Standby OFF",
        "CPU Core Unpark 100%",
        "CPU Min State 100%",
        "CPU Max State 100%",
        "CPU Boost Aggressive",
        "Active Cooling",
    ]
    assert mock_run.call_count == 8

    # DAST: GUID malformato o con metacaratteri shell bloccato
    with patch("subprocess.run") as mock_bad:
        assert tools._ottimizza_piano_gaming("bad-guid & calc.exe") == []
        assert tools._ottimizza_piano_gaming("") == []
        mock_bad.assert_not_called()


def test_gaming_registro_hkcu_e_rollback(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    tools._GAMING_REG_SNAPSHOT.clear()
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key

    # 6 chiavi esistevano, 8 non esistevano (FileNotFoundError)
    query_side = [
        (1, 4), FileNotFoundError(), FileNotFoundError(), FileNotFoundError(),
        (1, 4), (1, 4), FileNotFoundError(), (1, 4), FileNotFoundError(),
        (1, 4), FileNotFoundError(), FileNotFoundError(), (1, 4), FileNotFoundError(),
    ]
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.abilita_vrr_windows", return_value=True), \
         patch("modules.tools._leggi_stato_effetti_spi", return_value={}), \
         patch("modules.tools._notifica_cambio_tema_dwm") as mock_dwm_on, \
         patch("modules.tools._imposta_animazioni_ui", return_value=True) as mock_anim, \
         patch("winreg.CreateKeyEx", return_value=mock_key), \
         patch("winreg.QueryValueEx", side_effect=query_side), \
         patch("winreg.SetValueEx") as mock_set:
        applicati = tools.applica_ottimizzazioni_registro_gaming()
    assert len(applicati) == 16
    assert "Non Disturbare ON" in applicati
    assert "Suoni Notifiche OFF" in applicati
    assert "Trasparenze DWM OFF" in applicati
    assert "Effetti Visivi Ridotti" in applicati
    assert "Animazioni Taskbar OFF" in applicati
    assert "Aero Peek OFF" in applicati
    assert "Miniature Live DWM OFF" in applicati
    assert "Animazioni, Ombre & Trasparenze UI OFF" in applicati
    assert "VRR & Windowed Opt ON" in applicati
    mock_anim.assert_called_once_with(False)
    mock_dwm_on.assert_called_once()
    assert mock_set.call_count == 14
    assert len(tools._GAMING_REG_SNAPSHOT) == 14
    assert os.path.isfile(state_file)

    # Simula chiusura e riapertura dell'app azzerando lo snapshot in RAM
    tools._GAMING_REG_SNAPSHOT.clear()

    # Rollback da disco: 6 chiavi ripristinate con SetValueEx, 8 rimosse con DeleteValue
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._notifica_cambio_tema_dwm") as mock_dwm_off, \
         patch("modules.tools._imposta_animazioni_ui", return_value=True) as mock_anim_restore, \
         patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.SetValueEx") as mock_restore_set, \
         patch("winreg.DeleteValue") as mock_restore_del:
        ripristinati = tools.ripristina_ottimizzazioni_registro_gaming()
    assert ripristinati == 14
    assert mock_restore_set.call_count == 6
    assert mock_restore_del.call_count == 8
    mock_anim_restore.assert_called_once_with(True)
    mock_dwm_off.assert_called_once()
    assert len(tools._GAMING_REG_SNAPSHOT) == 0
    assert not os.path.exists(state_file)


def test_effetti_visivi_spi_snapshot_e_ripristino(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    tools._GAMING_REG_SNAPSHOT.clear()

    # 1. Lettura stato SPI (SystemParametersInfoW) e disattivazione + ripristino fedele
    spi_calls: list[tuple[int, int]] = []

    def _fake_spi(action, ui_param, pv_param, flags):
        if action == 0x0048:
            ctypes.cast(pv_param, ctypes.POINTER(tools._ANIMATIONINFO)).contents.iMinAnimate = 1
            return 1
        if action in {g for _, g, _ in tools._SPI_BOOL_EFFECTS}:
            ctypes.cast(pv_param, ctypes.POINTER(ctypes.c_int)).contents.value = 1
            return 1
        if action == 0x0049:
            val = ctypes.cast(pv_param, ctypes.POINTER(tools._ANIMATIONINFO)).contents.iMinAnimate
            spi_calls.append((action, int(val)))
            return 1
        spi_calls.append((action, 1 if pv_param else 0))
        return 1

    with patch("ctypes.windll.user32.SystemParametersInfoW", side_effect=_fake_spi), \
         patch("ctypes.windll.user32.SendMessageTimeoutW", return_value=1) as mock_bcast:
        stato_orig = tools._leggi_stato_effetti_spi()
        assert stato_orig["min_animate"] == 1
        assert len(stato_orig) == 1 + len(tools._SPI_BOOL_EFFECTS)

        spi_calls.clear()
        assert tools._imposta_animazioni_ui(False) is True
        assert (0x0049, 0) in spi_calls
        for _, _, spi_set in tools._SPI_BOOL_EFFECTS:
            assert (spi_set, 0) in spi_calls
        assert mock_bcast.called

        # Ripristino fedele: preserva valori originariamente a 0 (es. client_anim=0, drop_shadow=0)
        spi_calls.clear()
        custom_orig = {k: (0 if k in ("min_animate", "drop_shadow", "client_anim") else 1) for k in stato_orig}
        assert tools._imposta_animazioni_ui(True, stato_originale=custom_orig) is True
        assert (0x0049, 0) in spi_calls
        assert (0x1043, 0) in spi_calls
        assert (0x1025, 0) in spi_calls
        assert (0x1003, 1) in spi_calls

    # 2. Persistenza su gaming_state.json di ui_effects_snapshot durante applica/ripristina
    snap_mock = {"min_animate": 0, "drop_shadow": 1}
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.abilita_vrr_windows", return_value=False), \
         patch("modules.tools._leggi_stato_effetti_spi", return_value=snap_mock), \
         patch("modules.tools._imposta_animazioni_ui", return_value=True) as mock_ui, \
         patch("modules.tools._notifica_cambio_tema_dwm"), \
         patch("winreg.CreateKeyEx", side_effect=OSError("skip")), \
         patch("winreg.OpenKey", side_effect=OSError("skip")):
        tools.applica_ottimizzazioni_registro_gaming()
        assert os.path.isfile(state_file)
        tools.ripristina_ottimizzazioni_registro_gaming()
    assert mock_ui.call_args_list[0].args == (False,)
    assert mock_ui.call_args_list[1].args == (True, snap_mock)
    assert not os.path.exists(state_file)


def test_priorita_processo_e_formatta_ram():
    mock_proc = MagicMock()
    with patch("psutil.Process", return_value=mock_proc):
        assert tools.imposta_priorita_processo_corrente(True) is True
        mock_proc.nice.assert_called_with(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        assert tools.imposta_priorita_processo_corrente(False) is True
        mock_proc.nice.assert_called_with(psutil.NORMAL_PRIORITY_CLASS)

    with patch("psutil.Process", side_effect=psutil.AccessDenied()):
        assert tools.imposta_priorita_processo_corrente(True) is False

    assert tools._formatta_ram_liberata(512 * 1024 * 1024) == "512.0 MB"
    assert tools._formatta_ram_liberata(2 * 1024**3) == "2.00 GB"


def test_analizza_spazio_disco_and_pulisci_temp(tmp_path):
    # DAST: path traversal and invalid drive
    assert "errore" in tools.analizza_spazio_disco("../../Windows")
    assert "errore" in tools.analizza_spazio_disco("Z:")

    # Valid drive analysis using tmp_path as TEMP
    f1 = tmp_path / "temp1.tmp"
    f1.write_text("a" * 1024, encoding="utf-8")
    d1 = tmp_path / "subdir"
    d1.mkdir()
    (d1 / "nested.tmp").write_text("b" * 2048, encoding="utf-8")

    drive = os.path.splitdrive(str(tmp_path))[0]
    with patch("tempfile.gettempdir", return_value=str(tmp_path)):
        res_disk = tools.analizza_spazio_disco(drive)
        assert res_disk["unita"] == drive.upper()
        assert isinstance(res_disk["cartelle_analizzate"], list)
        msg = tools.pulisci_file_temporanei()
    assert "rimossi 2" in msg
    assert not f1.exists() and not d1.exists()


def test_app_avvio_e_piano_eccellenti():
    import winreg
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key
    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.EnumValue", side_effect=[("MyApp", "C:\\app.exe", 1), OSError(), OSError()]):
        apps = tools.elenca_app_avvio()
    assert "MyApp" in apps["utente_corrente"]

    with patch("winreg.OpenKey", return_value=mock_key), patch("winreg.DeleteValue"):
        assert "rimossa correttamente" in tools.disabilita_app_avvio("MyApp")
    with patch("winreg.OpenKey", return_value=mock_key), patch("winreg.DeleteValue", side_effect=FileNotFoundError()):
        assert "non trovata" in tools.disabilita_app_avvio("MissingApp")

    # Rimozione HKLM diretta da Admin (zero UAC) per AdobeAAMUpdater-1.0
    def _fake_query_hklm(key_info, nome):
        hive, subkey, _sam = key_info
        if hive == winreg.HKEY_LOCAL_MACHINE and subkey == tools._STARTUP_RUN_SUBKEY and nome == "AdobeAAMUpdater-1.0":
            return ('"C:\\Program Files (x86)\\Common Files\\Adobe\\OOBE\\UpdaterStartupUtility.exe"', 1)
        raise FileNotFoundError()

    def _fake_del_hklm(key_info, nome):
        hive, subkey, _sam = key_info
        if hive == winreg.HKEY_LOCAL_MACHINE and subkey == tools._STARTUP_RUN_SUBKEY and nome == "AdobeAAMUpdater-1.0":
            return None
        raise FileNotFoundError()

    with patch("winreg.OpenKey") as m_open, \
         patch("winreg.QueryValueEx", side_effect=_fake_query_hklm), \
         patch("winreg.DeleteValue", side_effect=_fake_del_hklm):
        m_open.side_effect = lambda h, s, r=0, sam=0: MagicMock(__enter__=lambda _s: (h, s, sam), __exit__=lambda *_a: False)
        msg_hklm = tools.disabilita_app_avvio("AdobeAAMUpdater-1.0")
    assert "hklm, admin zero uac" in msg_hklm.lower()

    # Fallback UAC reg.exe quando HKLM restituisce PermissionError
    def _fake_open_perm(hive, subkey, _res=0, sam=0):
        if hive == winreg.HKEY_LOCAL_MACHINE and sam == winreg.KEY_SET_VALUE:
            raise PermissionError("access denied")
        return MagicMock(__enter__=lambda _s: (hive, subkey, sam), __exit__=lambda *_a: False)

    with patch("winreg.OpenKey", side_effect=_fake_open_perm), \
         patch("winreg.QueryValueEx", side_effect=_fake_query_hklm), \
         patch("winreg.DeleteValue", side_effect=FileNotFoundError()), \
         patch("modules.tools.esegui_comando_elevato", return_value=(True, True, "")) as m_reg:
        msg_uac = tools.disabilita_app_avvio("AdobeAAMUpdater-1.0")
    assert "1 uac" in msg_uac.lower()
    m_reg.assert_called_once()
    assert m_reg.call_args[0][0] == "reg.exe"
    assert "/v" in m_reg.call_args[0][1]

    # Guardie DAST: input vuoto, app protette (nome/comando) e metacaratteri shell
    assert "specificare" in tools.disabilita_app_avvio("").lower()
    assert "bloccata" in tools.disabilita_app_avvio("SecurityHealth").lower()
    assert "bloccata" in tools.disabilita_app_avvio("Riot Vanguard").lower()
    with patch("winreg.OpenKey", side_effect=lambda h, s, r=0, sam=0: MagicMock(__enter__=lambda _s: (h, s, sam), __exit__=lambda *_a: False)), \
         patch("winreg.QueryValueEx", return_value=('"C:\\Program Files\\Riot Vanguard\\vgtray.exe"', 1)):
        assert "bloccata" in tools.disabilita_app_avvio("CustomTray").lower()
    assert "non valido" in tools._rimuovi_startup_hklm_elevato(tools._STARTUP_RUN_SUBKEY, "BadApp & calc").lower()

    guid = "12345678-1234-1234-1234-123456789abc"
    with patch("subprocess.check_output", return_value=f"GUID: {guid} (Prestazioni eccellenti)"):
        assert tools._trova_o_crea_prestazioni_eccellenti() == guid
    with patch("subprocess.check_output", side_effect=["GUID: 0000 (Bilanciato)", f"GUID: {guid}"]):
        assert tools._trova_o_crea_prestazioni_eccellenti() == guid


def test_termina_processo_guards_and_execution():
    # Protected & system processes + metacharacters
    assert "bloccata" in tools.termina_processo("discord.exe").lower()
    assert "bloccata" in tools.termina_processo("explorer.exe").lower()
    assert "me stesso" in tools.termina_processo(str(os.getpid())).lower()
    assert "valido" in tools.termina_processo("notepad.exe & calc").lower()
    assert "valido" in tools.termina_processo("").lower()

    # Valid PID termination (mocked)
    mock_p = MagicMock()
    mock_p.name.return_value = "notepad.exe"
    with patch("psutil.Process", return_value=mock_p):
        assert "terminato correttamente" in tools.termina_processo("99999")
    mock_p.terminate.assert_called_once()

    # Valid name termination (mocked)
    p_match = MagicMock()
    p_match.info = {"pid": 88888, "name": "notepad.exe"}
    with patch("psutil.process_iter", return_value=[p_match]):
        assert "Terminati 1" in tools.termina_processo("notepad")
    p_match.terminate.assert_called_once()

    with patch("psutil.process_iter", return_value=[]):
        assert "Nessun processo attivo" in tools.termina_processo("ghost_app.exe")


def test_info_versioni_e_cpu_nome():
    assert isinstance(tools.info_cpu_nome(), str)
    with patch("subprocess.check_output", return_value="621.40\n"):
        v = tools.info_versioni_sistema()
    assert v["driver_gpu"] == "621.40"
    assert "Windows" in v["windows"]


def test_maschera_percorso_utente():
    home = os.path.expanduser("~")
    esempio = os.path.join(home, "AppData", "Local", "Temp")
    mascherato = tools.maschera_percorso_utente(esempio)
    assert mascherato.startswith("%USERPROFILE%")
    assert home.lower() not in mascherato.lower()
    assert tools.maschera_percorso_utente("") == ""


def test_stato_sicurezza_lhm_e_blocco_lan():
    conn_lan = SimpleNamespace(laddr=SimpleNamespace(ip="::", port=8085), status=psutil.CONN_LISTEN)
    conn_local = SimpleNamespace(laddr=SimpleNamespace(ip="127.0.0.1", port=8085), status=psutil.CONN_LISTEN)

    # Esposto su LAN senza regola firewall
    with patch("psutil.net_connections", return_value=[conn_lan]), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=1)):
        st = tools.stato_sicurezza_lhm()
    assert st == {"attivo": True, "esposto_lan": True, "protetto_firewall": False, "sicuro": False}

    # Esposto su LAN ma protetto da regola firewall
    with patch("psutil.net_connections", return_value=[conn_lan]), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0)):
        st_ok = tools.stato_sicurezza_lhm()
    assert st_ok["sicuro"] is True and st_ok["protetto_firewall"] is True

    # Solo localhost -> sicuro anche senza regola firewall
    with patch("psutil.net_connections", return_value=[conn_local]), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=1)):
        st_loc = tools.stato_sicurezza_lhm()
    assert st_loc["sicuro"] is True and st_loc["esposto_lan"] is False

    # Blocco LAN: già protetto
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": True}):
        assert "già protetta" in tools.blocca_lhm_da_lan()

    # Blocco LAN: UAC accettato (> 32) e annullato (<= 32)
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": False}), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42):
        assert "aggiunta" in tools.blocca_lhm_da_lan()
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": False}), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in tools.blocca_lhm_da_lan().lower()


def test_pausa_e_riavvio_servizi_gaming_and_dast(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    tools._SERVIZI_IN_PAUSA.clear()

    svc_running = SimpleNamespace(status=lambda: "running")
    svc_stopped = SimpleNamespace(status=lambda: "stopped")
    with patch("psutil.win_service_get", side_effect=lambda name: svc_running if name in ("WSearch", "DiagTrack", "UsoSvc") else svc_stopped):
        assert tools.servizi_gaming_attivi() == ["WSearch", "DiagTrack", "UsoSvc"]

    # DAST: servizi fuori allowlist o con metacaratteri shell vengono filtrati
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        res_bad = tools.pausa_servizi_gaming(["vgc", "WSearch; calc.exe"])
        assert "Nessun servizio" in res_bad
        mock_uac.assert_not_called()

    # Pausa UAC confermata (> 32), simulazione riavvio app (clear RAM), poi riavvio servizi da snapshot disco
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._leggi_start_type_servizio", side_effect=lambda s: "delayed-auto" if s == "WSearch" else "auto"), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        res_ok = tools.pausa_servizi_gaming(["WSearch", "SysMain"])
        assert "messi in pausa" in res_ok
        pause_cmd = mock_uac.call_args[0][3]
        assert "sc.exe config WSearch start= disabled" in pause_cmd
        assert "sc.exe config SysMain start= disabled" in pause_cmd
        assert "Stop-Service -Name WSearch,SysMain -Force" in pause_cmd
        tools._SERVIZI_IN_PAUSA.clear()  # simula chiusura e riapertura app
        assert tools.ha_servizi_gaming_in_pausa() is True

        res_restart = tools.riavvia_servizi_gaming()
        assert "riavviati" in res_restart
        restart_cmd = mock_uac.call_args[0][3]
        assert "sc.exe config WSearch start= delayed-auto" in restart_cmd
        assert "sc.exe config SysMain start= auto" in restart_cmd
        assert "Start-Service -Name WSearch,SysMain" in restart_cmd
        assert tools.ha_servizi_gaming_in_pausa() is False
        assert not os.path.exists(state_file)

    # Nessun servizio in pausa -> stringa vuota senza UAC
    with patch("modules.tools.GAMING_STATE_FILE", state_file):
        assert tools.riavvia_servizi_gaming() == ""

    # UAC annullata (<= 32)
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in tools.pausa_servizi_gaming(["WSearch"]).lower()
        assert tools.ha_servizi_gaming_in_pausa() is False


def test_leggi_start_type_servizio_e_fallback_riavvio(tmp_path):
    assert tools._leggi_start_type_servizio("ServizioNonValido") is None

    def _fake_query(start_val, delayed=None):
        def _qv(_key, name):
            if name == "Start":
                return (start_val, 4)
            if name == "DelayedAutostart":
                if delayed is None:
                    raise FileNotFoundError
                return (delayed, 4)
            raise FileNotFoundError
        return _qv

    fake_key = MagicMock()
    fake_key.__enter__.return_value = fake_key
    with patch("winreg.OpenKey", return_value=fake_key):
        with patch("winreg.QueryValueEx", side_effect=_fake_query(2, 1)):
            assert tools._leggi_start_type_servizio("WSearch") == "delayed-auto"
        with patch("winreg.QueryValueEx", side_effect=_fake_query(2, None)):
            assert tools._leggi_start_type_servizio("SysMain") == "auto"
        with patch("winreg.QueryValueEx", side_effect=_fake_query(3)):
            assert tools._leggi_start_type_servizio("DiagTrack") == "demand"
        with patch("winreg.QueryValueEx", side_effect=_fake_query(4)):
            assert tools._leggi_start_type_servizio("WSearch") == "disabled"

    # DAST: valore corrotto/iniettato nello snapshot viene ignorato a favore del default sicuro
    state_file = str(tmp_path / "gaming_state.json")
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._carica_gaming_state", return_value={
             "servizi_in_pausa": ["WSearch"],
             "servizi_start_type": {"WSearch": "auto; calc.exe"},
         }), \
         patch("modules.tools._salva_gaming_state"), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        res = tools.riavvia_servizi_gaming(["WSearch"])
        assert "riavviati" in res
        cmd = mock_uac.call_args[0][3]
        assert "calc.exe" not in cmd
        assert "sc.exe config WSearch start= delayed-auto" in cmd


def test_snapshot_persistente_piano_personalizzato(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    custom_guid = "99999999-8888-7777-6666-555555555555"
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.piano_energetico_attivo", return_value={"guid": custom_guid, "nome": "AMD Ryzen Balanced", "modalita": "bilanciato"}), \
         patch("modules.tools._trova_o_crea_prestazioni_eccellenti", return_value="11111111-1111-1111-1111-111111111111"), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0)), \
         patch("modules.tools.applica_ottimizzazioni_registro_gaming", return_value=[]), \
         patch("modules.tools.applica_fps_cap_gaming", return_value={"applicato": False, "target_fps": 0, "refresh_hz": 0, "messaggio": ""}), \
         patch("modules.tools.applica_tuning_nvidia_gaming", return_value={"applicato": False, "messaggio": ""}), \
         patch("modules.tools.attiva_game_mode_windows", return_value=None), \
         patch("modules.tools.applica_boost_processi_gioco", return_value={"processi": [], "nuovi": [], "messaggio": ""}), \
         patch("modules.tools.ottimizza_cpu_background_dinamico", return_value={"nuovi": [], "totale": 0, "messaggio": ""}), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"attivo": True, "ms": 0.5, "messaggio": ""}), \
         patch("modules.tools.avvia_guardiano_islc", return_value=False), \
         patch("modules.tools.imposta_priorita_processo_corrente", return_value=True), \
         patch("psutil.virtual_memory", return_value=SimpleNamespace(used=4 * 1024**3)), \
         patch("psutil.process_iter", return_value=[]):
        tools.attiva_modalita_prestazioni()

    assert os.path.isfile(state_file)

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("subprocess.run") as mock_restore_run, \
         patch("modules.tools.ripristina_ottimizzazioni_registro_gaming", return_value=0), \
         patch("modules.tools.ripristina_fps_cap_gaming", return_value=""), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"attivo": False, "ms": 15.63, "messaggio": ""}), \
         patch("modules.tools.ferma_guardiano_islc"), \
         patch("modules.tools.imposta_priorita_processo_corrente", return_value=True):
        res = tools.ripristina_modalita_bilanciata()
    assert "AMD Ryzen Balanced" in res
    mock_restore_run.assert_called_once()
    assert custom_guid in mock_restore_run.call_args[0][0]
    assert not os.path.exists(state_file)


def test_diagnostica_pre_partita_ok_e_avvisi():
    mon_dldsr_ok = {"larghezza": 2560, "altezza": 1080, "refresh_hz": 75, "risoluzioni_dldsr": ["3413x1440"], "dldsr_attivo": True}
    dischi_ssd = {"C": {"tipo": "SSD", "bus": "NVMe"}}
    dischi_hdd = {"C": {"tipo": "SSD", "bus": "NVMe"}, "D": {"tipo": "HDD", "bus": "SATA"}}
    # Caso tutto OK
    ram_ok = {"banchi": [{"gb": 8}, {"gb": 8}], "modalita_canale": "Dual Channel", "tipo": "DDR4", "frequenza_mhz": 3200}
    with patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_vrr_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"vbs_attivo": False, "hvci_attivo": False, "attivo": False}), \
         patch("modules.tools._launcher_opzionali_attivi", return_value=[]), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 400, "free_mb": 4000}), \
         patch("modules.tools.info_rete_attiva", return_value={"nome": "Ethernet", "ip": "192.168.1.2", "link_mbps": 1000}), \
         patch("modules.tools.misura_ping", return_value={"ms": 14, "stato": "14 ms"}), \
         patch("psutil.disk_usage", return_value=SimpleNamespace(percent=50.0, free=200 * 1024**3)), \
         patch("psutil.virtual_memory", return_value=SimpleNamespace(percent=50.0)), \
         patch("modules.tools.stato_ram_windows_lite", return_value={"attivo": True}), \
         patch("modules.tools.monitora_gpu", return_value={"temperatura_num": 40, "temperatura_c": "40°C", "gpu": "NVIDIA GeForce RTX 3070", "vram_totale_mb": "8192"}), \
         patch("modules.tools.leggi_sensori_cpu", return_value={"temperatura_c": "42,0 °C"}), \
         patch("modules.tools.leggi_max_processor_state_ac_win32", return_value=100), \
         patch("modules.tools.leggi_accelerazione_mouse_windows", return_value=False), \
         patch("modules.tools.info_monitor_principale", return_value=mon_dldsr_ok):
        res_ok = tools.diagnostica_pre_partita(ram_ok, dischi_ssd)
    assert res_ok["ok"] is True
    assert res_ok["consiglia_dldsr"] is None
    assert res_ok["vbs_hvci_attivo"] is False
    assert res_ok["hdd_rilevati"] == []
    assert "tutto OK" in res_ok["testo"]

    # Caso con colli di bottiglia reali (HAGS off, VRR off, PhysX Auto, VBS/HVCI attivo, HDD + WSearch, launcher secondari, Wi-Fi, ping alto, C: pieno, GPU/CPU calde, RAM Single Channel base)
    ram_slow = {"banchi": [{"gb": 8}], "modalita_canale": "Single Channel", "tipo": "DDR4", "frequenza_mhz": 2133}
    with patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("modules.tools._leggi_vrr_attivo", return_value=False), \
         patch("modules.tools._leggi_physx_auto", return_value=True), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"vbs_attivo": True, "hvci_attivo": True, "attivo": True}), \
         patch("modules.tools._stato_servizi_dettaglio", return_value={"WSearch": "running"}), \
         patch("modules.tools._launcher_opzionali_attivi", return_value=["EpicGamesLauncher.exe"]), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 2048, "free_mb": 256}), \
         patch("modules.tools.info_rete_attiva", return_value={"nome": "Wi-Fi", "ip": "192.168.1.5", "link_mbps": 300}), \
         patch("modules.tools.misura_ping", return_value={"ms": 85, "stato": "85 ms"}), \
         patch("psutil.disk_usage", return_value=SimpleNamespace(percent=95.0, free=10 * 1024**3)), \
         patch("psutil.virtual_memory", return_value=SimpleNamespace(percent=88.0)), \
         patch("modules.tools.stato_ram_windows_lite", return_value={"attivo": False}), \
         patch("modules.tools.monitora_gpu", return_value={"temperatura_num": 78, "temperatura_c": "78°C", "gpu": "NVIDIA GeForce RTX 3070", "vram_totale_mb": "8192"}), \
         patch("modules.tools.leggi_sensori_cpu", return_value={"temperatura_c": "80,5 °C"}), \
         patch("modules.tools.leggi_max_processor_state_ac_win32", return_value=100), \
         patch("modules.tools.leggi_accelerazione_mouse_windows", return_value=False), \
         patch("modules.tools.info_monitor_principale", return_value=mon_dldsr_ok):
        res_warn = tools.diagnostica_pre_partita(ram_slow, dischi_hdd)
    assert res_warn["ok"] is False
    assert len(res_warn["avvisi"]) == 15
    assert res_warn["consiglia_ram_lite"] is True
    assert res_warn["standby_alta"] is True
    assert "Standby List RAM" in res_warn["testo"]
    assert res_warn["vbs_hvci_attivo"] is True
    assert res_warn["hdd_rilevati"] == ["D"]
    assert res_warn["launcher_opzionali_attivi"] == ["EpicGamesLauncher.exe"]
    assert "HAGS" in res_warn["testo"]
    assert "VRR" in res_warn["testo"]
    assert "PhysX" in res_warn["testo"]
    assert "Isolamento core" in res_warn["testo"]
    assert "anti-cheat" in res_warn["testo"]
    assert "HDD rilevato (D:)" in res_warn["testo"]
    assert "EpicGamesLauncher.exe" in res_warn["testo"]
    assert "Wi-Fi" in res_warn["testo"]
    assert "Single Channel" in res_warn["testo"]
    assert "XMP/EXPO" in res_warn["testo"]


def test_priorita_background_gaming_e_anticheat_intatto():
    p_discord = MagicMock()
    p_discord.info = {"name": "discord.exe"}
    p_steam = MagicMock()
    p_steam.info = {"name": "steamwebhelper.exe"}
    p_vgc = MagicMock()
    p_vgc.info = {"name": "vgc.exe"}
    p_riot = MagicMock()
    p_riot.info = {"name": "riotclientux.exe"}

    with patch("psutil.process_iter", return_value=[p_discord, p_steam, p_vgc, p_riot]):
        mod = tools.imposta_priorita_background_gaming(True)
    assert mod == ["discord.exe", "steamwebhelper.exe"]
    p_discord.nice.assert_called_once_with(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p_steam.nice.assert_called_once_with(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    p_vgc.nice.assert_not_called()
    p_riot.nice.assert_not_called()

    with patch("psutil.process_iter", return_value=[p_discord, p_steam, p_vgc, p_riot]):
        restored = tools.imposta_priorita_background_gaming(False)
    assert restored == ["discord.exe", "steamwebhelper.exe"]
    p_discord.nice.assert_called_with(psutil.NORMAL_PRIORITY_CLASS)
    p_vgc.nice.assert_not_called()
    p_riot.nice.assert_not_called()


def test_vrr_windows_parse_leggi_e_abilita():
    assert tools._parse_directx_global_settings("SwapEffectUpgradeEnable=1;CustomFlag=0;") == {
        "SwapEffectUpgradeEnable": "1",
        "CustomFlag": "0",
    }

    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key

    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.QueryValueEx", return_value=("SwapEffectUpgradeEnable=1;VRROptimizeEnable=1;", 1)):
        assert tools._leggi_vrr_attivo() is True

    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.QueryValueEx", return_value=("SwapEffectUpgradeEnable=1;", 1)):
        assert tools._leggi_vrr_attivo() is False

    with patch("winreg.CreateKeyEx", return_value=mock_key), \
         patch("winreg.QueryValueEx", return_value=("CustomFlag=1;SwapEffectUpgradeEnable=1;", 1)), \
         patch("winreg.SetValueEx") as mock_set:
        assert tools.abilita_vrr_windows() is True
    scritto = mock_set.call_args[0][4]
    assert "CustomFlag=1;" in scritto
    assert "SwapEffectUpgradeEnable=1;" in scritto
    assert "VRROptimizeEnable=1;" in scritto


def test_abilita_hags():
    with patch("modules.tools._leggi_hags_attivo", return_value=True):
        assert "già attivo" in tools.abilita_hags()

    with patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        res_ok = tools.abilita_hags()
    assert "abilitato" in res_ok.lower()
    assert "riavvia" in res_ok.lower()
    mock_uac.assert_called_once()

    with patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in tools.abilita_hags().lower()


def test_fps_cap_gaming_e_ripristino_persistente(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    mon_75 = {"larghezza": 2560, "altezza": 1080, "refresh_hz": 75, "risoluzioni_dldsr": [], "dldsr_attivo": False}

    # Caso 1: nessun cap precedente -> imposta 72 FPS e su Balance rimuove ('delete')
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._nvapi_drs_frl_fps", side_effect=[(True, None), (True, 72)]) as mock_nv:
        res = tools.applica_fps_cap_gaming(mon_75)
    assert res["applicato"] is True
    assert res["target_fps"] == 72
    assert "72 FPS" in res["messaggio"]
    assert "2560x1080 @ 75 Hz" in res["messaggio"]
    assert mock_nv.call_args_list[1].args == ("set", 72)
    assert os.path.isfile(state_file)

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, None)) as mock_nv_del:
        msg_rest = tools.ripristina_fps_cap_gaming()
    assert "rimosso" in msg_rest.lower()
    mock_nv_del.assert_called_once_with("delete")
    assert not os.path.exists(state_file)

    # Caso 2: esisteva un cap precedente (es. 120 FPS) su monitor 144 Hz -> imposta 141 FPS e poi ripristina 120 FPS
    mon_144 = {"larghezza": 2560, "altezza": 1440, "refresh_hz": 144, "risoluzioni_dldsr": [], "dldsr_attivo": False}
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._nvapi_drs_frl_fps", side_effect=[(True, 120), (True, 141)]):
        res2 = tools.applica_fps_cap_gaming(mon_144)
    assert res2["applicato"] is True and res2["target_fps"] == 141

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, 120)) as mock_nv_rest:
        msg_rest2 = tools.ripristina_fps_cap_gaming()
    assert "120 FPS" in msg_rest2
    mock_nv_rest.assert_called_once_with("set", 120)

    # Caso 3: monitor non valido o GPU non NVIDIA -> degrada senza errori
    with patch("modules.tools.GAMING_STATE_FILE", state_file):
        assert tools.applica_fps_cap_gaming({"refresh_hz": 0})["applicato"] is False
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._nvapi_drs_frl_fps", return_value=(False, None)):
        assert tools.applica_fps_cap_gaming(mon_75)["applicato"] is False


def test_diagnostica_dldsr_cpu_bound_e_monitor():
    mon_no_dldsr = {"larghezza": 2560, "altezza": 1080, "refresh_hz": 75, "risoluzioni_dldsr": [], "dldsr_attivo": False}
    ram_ok = {"banchi": [{"gb": 8}, {"gb": 8}], "modalita_canale": "Dual Channel", "tipo": "DDR4", "frequenza_mhz": 3200}
    with patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_vrr_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"vbs_attivo": False, "hvci_attivo": False, "attivo": False}), \
         patch("modules.tools._launcher_opzionali_attivi", return_value=[]), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 400, "free_mb": 4000}), \
         patch("modules.tools.info_rete_attiva", return_value={"nome": "Ethernet", "ip": "192.168.1.2", "link_mbps": 1000}), \
         patch("modules.tools.misura_ping", return_value={"ms": 14, "stato": "14 ms"}), \
         patch("psutil.disk_usage", return_value=SimpleNamespace(percent=50.0, free=200 * 1024**3)), \
         patch("psutil.cpu_count", return_value=4), \
         patch("modules.tools.monitora_gpu", return_value={"temperatura_num": 40, "temperatura_c": "40°C", "gpu": "NVIDIA GeForce RTX 3070", "vram_totale_mb": "8192"}), \
         patch("modules.tools.leggi_sensori_cpu", return_value={"temperatura_c": "42,0 °C"}), \
         patch("modules.tools.info_monitor_principale", return_value=mon_no_dldsr):
        res = tools.diagnostica_pre_partita(ram_ok, {"C": {"tipo": "SSD"}})
    assert res["ok"] is False
    assert res["consiglia_dldsr"] == {"nativa": "2560x1080", "res_178": "3413x1440", "res_225": "3840x1620"}
    assert "DLDSR" in res["testo"]
    assert "3413x1440" in res["testo"]

    # Smoke test lettura reale monitor principale
    mon = tools.info_monitor_principale()
    assert {"larghezza", "altezza", "refresh_hz", "dldsr_attivo"}.issubset(mon.keys())


def test_stato_ottimizzazioni_gaming():
    # Tutto attivo (verde)
    all_stopped = {s: "stopped" for s in tools.GAMING_PAUSABLE_SERVICES}
    tot_svc = len(tools.GAMING_PAUSABLE_SERVICES)
    with patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, 72)), \
         patch("modules.tools.stato_tuning_nvidia_gaming", return_value={"disponibile": True, "low_latency_on": True, "power_max_on": True, "attivo": True}), \
         patch("modules.tools._stato_servizi_dettaglio", return_value=all_stopped), \
         patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"vbs_attivo": False, "hvci_attivo": False, "attivo": False}), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "esposto_lan": True, "protetto_firewall": True, "sicuro": True}), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True, "throttling_off": True, "nagle_off": True}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True, "parziale": True}), \
         patch("modules.tools.leggi_timer_resolution_ms", return_value=0.5), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 420, "free_mb": 4096}), \
         patch("modules.tools.stato_porte_inutilizzate_rapido", return_value={"sicuri_attivi": [], "disabilitati_gestiti": [{"instance_id": "ACPI\\PNP0501\\0"}], "totale_attivi": 0, "totale_gestiti": 1, "attivo": True}), \
         patch("modules.tools.info_monitor_principale", return_value={"dldsr_attivo": True, "risoluzioni_dldsr": ["3413x1440"]}):
        st_on = tools.stato_ottimizzazioni_gaming()
    assert "FPS Cap 72 ●" in st_on["testo_barra"]
    assert "Timer: 0.50ms ●" in st_on["testo_barra"]
    assert "Standby: 420 MB ●" in st_on["testo_barra"]
    assert f"Pausa ({tot_svc}/{tot_svc}) ●" in st_on["testo_barra"]
    assert "HAGS: ON ●" in st_on["testo_barra"]
    assert "DLDSR: ON (3413x1440) ●" in st_on["testo_barra"]
    assert "PhysX: GPU ●" in st_on["testo_barra"]
    assert "VBS/CoreIso: OFF ●" in st_on["testo_barra"]
    assert "LHM Lock: ON ●" in st_on["testo_barra"]
    assert "NV Tuning: LL+MaxP ●" in st_on["testo_barra"]
    assert "Net Tuning: OPT ●" in st_on["testo_barra"]
    assert "Win Gaming: OPT ●" in st_on["testo_barra"]
    assert "Porte HW: OPT (1) ●" in st_on["testo_barra"]
    assert len(st_on["badges"]) == 13
    assert st_on["colore"] == "#81c784"
    for b in st_on["badges"]:
        assert b["attivo"] is True
        assert b["fg"] == "#81c784"
        assert b["bg"] == "#1a2b1d"
        assert b["tooltip"]

    # Tutto spento / non ottimizzato (grigio)
    all_running = {s: "running" for s in tools.GAMING_PAUSABLE_SERVICES}
    with patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, None)), \
         patch("modules.tools.stato_tuning_nvidia_gaming", return_value={"disponibile": True, "low_latency_on": False, "power_max_on": False, "attivo": False}), \
         patch("modules.tools._stato_servizi_dettaglio", return_value=all_running), \
         patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("modules.tools._leggi_physx_auto", return_value=True), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"vbs_attivo": True, "hvci_attivo": True, "attivo": True}), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "esposto_lan": True, "protetto_firewall": False, "sicuro": False}), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False, "throttling_off": False, "nagle_off": False}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": False, "parziale": False}), \
         patch("modules.tools.leggi_timer_resolution_ms", return_value=15.63), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 2048, "free_mb": 200}), \
         patch("modules.tools.stato_porte_inutilizzate_rapido", return_value={"sicuri_attivi": [{"instance_id": "ACPI\\PNP0501\\0"}, {"instance_id": "ROOT\\KDNIC\\0000"}], "disabilitati_gestiti": [], "totale_attivi": 2, "totale_gestiti": 0, "attivo": False}), \
         patch("modules.tools.info_monitor_principale", return_value={"dldsr_attivo": False, "risoluzioni_dldsr": []}):
        st_off = tools.stato_ottimizzazioni_gaming()
    assert "FPS Cap OFF ○" in st_off["testo_barra"]
    assert "Timer: 15.63ms ○" in st_off["testo_barra"]
    assert "Standby: 2048 MB !" in st_off["testo_barra"]
    assert f"Attivi ({tot_svc}/{tot_svc}) ○" in st_off["testo_barra"]
    assert "HAGS: OFF ○" in st_off["testo_barra"]
    assert "DLDSR: OFF ○" in st_off["testo_barra"]
    assert "PhysX: Auto ○" in st_off["testo_barra"]
    assert "VBS/CoreIso: ON ○" in st_off["testo_barra"]
    assert "LHM Lock: OFF ○" in st_off["testo_barra"]
    assert "NV Tuning: OFF ○" in st_off["testo_barra"]
    assert "Net Tuning: STD ○" in st_off["testo_barra"]
    assert "Win Gaming: STD ○" in st_off["testo_barra"]
    assert "Porte HW: 2 attive ○" in st_off["testo_barra"]
    assert len(st_off["badges"]) == 13
    assert st_off["colore"] == "#9e9e9e"
    for b in st_off["badges"]:
        assert b["attivo"] is False
        assert b["fg"] == "#9e9e9e"
        assert b["bg"] == "#202020"
        assert b["tooltip"]


def test_disattiva_fps_cap_e_disabilita_hags_e_riavvia_servizi_espliciti():
    # disattiva_fps_cap_gaming successo e fallimento
    with patch("modules.tools._nvapi_drs_frl_fps", return_value=(True, None)), \
         patch("modules.tools._carica_gaming_state", return_value={"prev_nvidia_frl_fps": {"esisteva": False, "valore": None}}), \
         patch("modules.tools._salva_gaming_state") as mock_save:
        r_ok = tools.disattiva_fps_cap_gaming()
    assert r_ok["eseguito"] is True
    assert "disattivato" in r_ok["messaggio"].lower()
    mock_save.assert_called_once()

    with patch("modules.tools._nvapi_drs_frl_fps", return_value=(False, None)), \
         patch("modules.tools._carica_gaming_state", return_value={}):
        r_ko = tools.disattiva_fps_cap_gaming()
    assert r_ko["eseguito"] is False

    # disabilita_hags: già disattivo, UAC ok, UAC annullato
    with patch("modules.tools._leggi_hags_attivo", return_value=False):
        assert "già disattivo" in tools.disabilita_hags().lower()
    with patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42):
        assert "disabilitato" in tools.disabilita_hags().lower()
    with patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in tools.disabilita_hags().lower()

    # riavvia_servizi_gaming con lista esplicita e allowlist
    with patch("ctypes.windll.shell32.ShellExecuteW", return_value=42), \
         patch("modules.tools._carica_gaming_state", return_value={}), \
         patch("modules.tools._salva_gaming_state"):
        res = tools.riavvia_servizi_gaming(["WSearch", "NonEsistente"])
    assert "WSearch" in res
    assert "NonEsistente" not in res

    # sblocca_lhm_da_lan: già non attiva, UAC ok, UAC annullata
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": False}):
        assert "non è attiva" in tools.sblocca_lhm_da_lan().lower()
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": True}), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42):
        assert "rimossa" in tools.sblocca_lhm_da_lan().lower()
    with patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": True}), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in tools.sblocca_lhm_da_lan().lower()


def test_islc_timer_resolution_e_standby_list():
    # Smoke test lettura reale Timer Resolution e Standby RAM (zero UAC)
    ms = tools.leggi_timer_resolution_ms()
    assert ms is None or ms > 0
    mem = tools.leggi_memoria_standby()
    assert "standby_mb" in mem and "free_mb" in mem

    # Attivazione e ripristino Timer Resolution (mocked ntdll/winmm)
    with patch("ctypes.windll.ntdll.NtSetTimerResolution", return_value=0), \
         patch("ctypes.windll.winmm.timeBeginPeriod", return_value=0), \
         patch("ctypes.windll.winmm.timeEndPeriod", return_value=0):
        res_on = tools.imposta_timer_resolution_gaming(True)
        assert res_on["attivo"] is True
        assert "0.50 ms" in res_on["messaggio"]
        res_off = tools.imposta_timer_resolution_gaming(False)
        assert res_off["attivo"] is False
        assert "ripristinata" in res_off["messaggio"].lower()

    # Pulizia Standby List: caso Admin in-process, caso UAC accettato, caso UAC annullato
    with patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools._svuota_standby_list_in_process", return_value=True), \
         patch("modules.tools.leggi_memoria_standby", side_effect=[{"standby_mb": 1500, "free_mb": 300}, {"standby_mb": 120, "free_mb": 1680}]):
        r_adm = tools.pulisci_standby_list_ram()
    assert r_adm["eseguito"] is True
    assert "1500 MB → 120 MB" in r_adm["messaggio"]

    with patch("modules.tools.e_amministratore", return_value=False), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 1500, "free_mb": 300}), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42):
        assert tools.pulisci_standby_list_ram(consenti_uac=True)["eseguito"] is True

    with patch("modules.tools.e_amministratore", return_value=False), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 1500, "free_mb": 300}), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        r_cancel = tools.pulisci_standby_list_ram(consenti_uac=True)
    assert r_cancel["eseguito"] is False
    assert "annullata" in r_cancel["messaggio"].lower()

    with patch("modules.tools.e_amministratore", return_value=False):
        assert tools.avvia_guardiano_islc() is False


def test_vbs_hvci_e_launcher_opzionali():
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key

    # HVCI = 1, VBS = 1 -> attivo True
    with patch("winreg.OpenKey", return_value=mock_key), \
         patch("winreg.QueryValueEx", side_effect=[(1, 4), (1, 4)]):
        st = tools._leggi_stato_vbs_hvci()
    assert st == {"vbs_attivo": True, "hvci_attivo": True, "attivo": True}

    # Chiavi assenti -> False
    with patch("winreg.OpenKey", side_effect=FileNotFoundError()):
        st_off = tools._leggi_stato_vbs_hvci()
    assert st_off == {"vbs_attivo": False, "hvci_attivo": False, "attivo": False}

    # Apertura Isolamento core (successo e fallback errore)
    with patch("subprocess.Popen") as mock_popen:
        assert tools.apri_isolamento_core_windows() is True
        assert "windowsdefender://coreisolation" in mock_popen.call_args[0][0]
    with patch("subprocess.Popen", side_effect=OSError("fail")):
        assert tools.apri_isolamento_core_windows() is False

    # Rilevamento launcher secondari
    p_epic = SimpleNamespace(info={"name": "EpicGamesLauncher.exe"})
    p_steam = SimpleNamespace(info={"name": "steam.exe"})
    with patch("psutil.process_iter", return_value=[p_epic, p_steam]):
        assert tools._launcher_opzionali_attivi() == ["EpicGamesLauncher.exe"]


def test_leggi_physx_auto_dch_priority():
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key

    # Driver DCH moderno (Parameters\Global\NVTweak) = 0 -> GPU dedicata (False)
    with patch("winreg.OpenKey", return_value=mock_key) as mock_open, \
         patch("winreg.QueryValueEx", return_value=(0, 4)):
        assert tools._leggi_physx_auto() is False
    assert r"Parameters\Global\NVTweak" in mock_open.call_args_list[0].args[1]

    # Fallback a percorso legacy se DCH non esiste
    with patch("winreg.OpenKey", side_effect=[FileNotFoundError(), mock_key]), \
         patch("winreg.QueryValueEx", return_value=(1, 4)):
        assert tools._leggi_physx_auto() is True


def test_salute_e_temperatura_storage_lhm():
    lhm_payload = {
        "Children": [
            {
                "Text": "Samsung SSD 990 1TB",
                "ImageURL": "images_icon/hdd.png",
                "Children": [
                    {"Text": "Composite Temperature", "Value": "37,0 °C"},
                    {"Text": "Life", "Value": "100,0 %"},
                    {"Text": "Power On Hours", "Value": "26,000"},
                    {"Text": "Data Written", "Value": "54,0 GB"},
                ],
            },
            {
                "Text": "WDC WD2500JS-60NCB2 ",
                "ImageURL": "images_icon/hdd.png",
                "Children": [
                    {"Text": "Temperature", "Value": "52,0 °C"},
                    {"Text": "Power On Hours", "Value": "20430,000"},
                ],
            },
            {
                "Text": "Old Failing SSD",
                "ImageURL": "images_icon/hdd.png",
                "Children": [
                    {"Text": "Temperature", "Value": "45,0 °C"},
                    {"Text": "Life", "Value": "8,0 %"},
                ],
            },
        ]
    }
    estratti = tools._estrai_sensori_dischi_lhm(lhm_payload)
    assert estratti["samsung ssd 990 1tb"]["temp_num"] == 37
    assert estratti["samsung ssd 990 1tb"]["life_percent"] == 100
    assert estratti["wdc wd2500js-60ncb2"]["temp_num"] == 52

    mappa_info = {
        "E": {"drive": "PhysicalDrive4", "modello": "Samsung SSD 990 1TB", "tipo": "SSD", "bus": "NVMe", "health_win": "Healthy"},
        "D": {"drive": "PhysicalDrive2", "modello": "WDC WD2500JS-60NCB2", "tipo": "HDD", "bus": "SATA", "health_win": "Healthy"},
        "X": {"drive": "PhysicalDrive9", "modello": "Old Failing SSD", "tipo": "SSD", "bus": "SATA", "health_win": "Healthy"},
    }
    salute = tools.stato_salute_dischi(mappa_info, estratti)
    assert salute["E"]["stato"] == "Good"
    assert salute["E"]["etichetta_breve"] == "Good 100%"
    assert salute["E"]["temperatura_c"] == "37°C"
    assert salute["D"]["stato"] == "Caution"
    assert salute["D"]["temp_alta"] is True
    assert "52°C" in salute["D"]["etichetta"]
    assert salute["X"]["stato"] == "Bad"
    assert "8%" in salute["X"]["etichetta"]


def test_tuning_nvidia_low_latency_e_power_management(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    calls = []

    def _fake_drs(sid, azione, valore=None):
        calls.append((sid, azione, valore))
        if azione == "get":
            if sid == tools._NVAPI_LOW_LATENCY_ID:
                return True, None  # non impostato -> al ripristino va fatto delete
            if sid == tools._NVAPI_POWER_MIZER_ID:
                return True, 5  # Optimal Power -> al ripristino va rimesso 5
        return True, valore

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._nvapi_drs_setting", side_effect=_fake_drs):
        res = tools.applica_tuning_nvidia_gaming()
        assert res["applicato"] is True
        assert "Low Latency ON" in res["messaggio"]
        assert "Power Management Max Performance" in res["messaggio"]

        rest = tools.ripristina_tuning_nvidia_gaming()
        assert "ripristinato" in rest.lower()
        assert (tools._NVAPI_LOW_LATENCY_ID, "delete", None) in calls
        assert (tools._NVAPI_POWER_MIZER_ID, "set", 5) in calls
        assert not os.path.exists(state_file)

        # Stato e disattivazione manuale dal badge (senza snapshot)
        st_nv = tools.stato_tuning_nvidia_gaming()
        assert st_nv["disponibile"] is True
        dis = tools.disattiva_tuning_nvidia_gaming()
        assert dis["eseguito"] is True


def test_esegui_batch_uac_gaming_unificato(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    tools._SERVIZI_IN_PAUSA.clear()

    # Nessuna azione -> nessuna elevazione
    assert tools.esegui_batch_uac_gaming()["eseguito"] is False

    # Batch unico: servizi + HAGS + Standby (1 sola chiamata ShellExecuteW)
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("modules.tools._leggi_start_type_servizio", return_value="auto"), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        res = tools.esegui_batch_uac_gaming(
            servizi=["WSearch", "NonValido; calc.exe"],
            abilita_hags_flag=True,
            pulisci_standby=True,
        )
        assert res["eseguito"] is True
        assert "1 solo prompt" in res["messaggio"]
        mock_uac.assert_called_once()
        cmd = mock_uac.call_args[0][3]
        assert "sc.exe config WSearch start= disabled" in cmd
        assert "calc.exe" not in cmd
        assert "HwSchMode" in cmd
        assert "_svuota_standby_list_in_process" in cmd

    # Batch annullato in UAC
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        res_no = tools.esegui_batch_uac_gaming(abilita_hags_flag=True, pulisci_standby=True)
        assert res_no["eseguito"] is False
        assert "annullato" in res_no["messaggio"].lower()


def test_analizza_e_pulisci_cache_mirata_c(tmp_path):
    dx_dir = tmp_path / "D3DSCache"
    nv_dir = tmp_path / "DXCache"
    dx_dir.mkdir()
    nv_dir.mkdir()
    (dx_dir / "shader1.bin").write_bytes(b"x" * 2048)
    (nv_dir / "cache1.bin").write_bytes(b"y" * 4096)

    fake_dirs = [
        ("dx_shader", "DirectX Shader Cache", str(dx_dir)),
        ("nvidia_dxcache", "NVIDIA DXCache", str(nv_dir)),
    ]
    with patch("modules.tools._cartelle_cache_mirate_c", return_value=fake_dirs):
        info = tools.analizza_cache_pulibili_c()
        assert len(info["cartelle"]) == 2

        # DAST: chiave non valida ignorata
        res_bad = tools.pulisci_cache_mirata_c(["../../Windows/System32"])
        assert res_bad["rimossi"] == 0

        # Pulizia valida
        res_ok = tools.pulisci_cache_mirata_c(["dx_shader", "nvidia_dxcache"])
        assert res_ok["rimossi"] == 2
        assert not (dx_dir / "shader1.bin").exists()
        assert not (nv_dir / "cache1.bin").exists()
        assert dx_dir.exists() and nv_dir.exists()


def test_esegui_trim_ssd_validation_and_dast():
    # DAST: input vuoti, command injection, path traversal, lettere multiple
    for bad in ("", "   ", "C & calc", "C; calc.exe", "..\\..", "CD", "1:", "C:\\Windows"):
        res = tools.esegui_trim_ssd(bad)
        assert "non valida" in res.lower()

    # Unità non montata
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]):
        res_missing = tools.esegui_trim_ssd("Z:")
        assert "non è presente" in res_missing.lower()

    # Blocco su HDD meccanico
    hdd_info = {"D": {"modello": "Seagate Barracuda", "tipo": "HDD", "bus": "SATA"}}
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=hdd_info):
        res_hdd = tools.esegui_trim_ssd("d:\\")
        assert "bloccata" in res_hdd.lower()
        assert "hdd" in res_hdd.lower()


def test_esegui_trim_ssd_admin_and_uac():
    ssd_info = {"C": {"modello": "Samsung SSD 850 EVO", "tipo": "SSD", "bus": "SATA"}}

    # Caso 1: già Amministratore -> subprocess.run(["defrag", "C:", "/L", "/V"], ...)
    fake_ok = SimpleNamespace(returncode=0, stdout="Operazione completata.\nSpazio ritagliato: 100%", stderr="")
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=ssd_info), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=fake_ok) as mock_run:
        res_admin = tools.esegui_trim_ssd("c:")
        assert "completato" in res_admin.lower()
        assert "Samsung SSD 850 EVO" in res_admin
        assert mock_run.call_args[0][0] == ["defrag", "C:", "/L", "/V"]

    # Caso 2: già Amministratore ma defrag restituisce errore
    fake_err = SimpleNamespace(returncode=1, stdout="", stderr="Accesso negato")
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=ssd_info), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=fake_err):
        res_err = tools.esegui_trim_ssd("C")
        assert "errore" in res_err.lower()

    # Caso 3: Utente standard -> elevazione puntuale UAC confermata
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=ssd_info), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        res_uac = tools.esegui_trim_ssd("C")
        assert "uac confermata" in res_uac.lower()
        assert "Samsung SSD 850 EVO" in res_uac
        assert mock_uac.call_args[0][1] == "runas"
        assert mock_uac.call_args[0][2] == "defrag.exe"
        assert mock_uac.call_args[0][3] == "C: /L /V"

    # Caso 4: Utente standard -> UAC annullato
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=ssd_info), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        res_cancel = tools.esegui_trim_ssd("C")
        assert "annullata" in res_cancel.lower()


def test_ottimizza_disco_defrag_hdd_blocco_ssd_e_analisi():
    disk_map = {
        "C": {"modello": "Samsung SSD 990 1TB", "tipo": "SSD", "bus": "NVME"},
        "D": {"modello": "WDC WD2500JS", "tipo": "HDD", "bus": "SATA"},
        "E": {"modello": "Disco Esterno", "tipo": "", "bus": ""},
    }

    # 1. Deframmentazione HDD (D:) da Admin (defrag D: /D /V, zero UAC) + Standard (1 UAC)
    fake_defrag_ok = SimpleNamespace(returncode=0, stdout="Frammentazione totale = 14%\nOperazione completata.", stderr="")
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D", "E"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=fake_defrag_ok) as m_run:
        res_d = tools.ottimizza_disco("D:", "defrag")
    assert "completata" in res_d.lower()
    assert m_run.call_args[0][0] == ["defrag", "D:", "/D", "/V"]

    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as m_uac:
        res_uac = tools.ottimizza_disco("d", "defrag")
    assert "uac confermata" in res_uac.lower()
    assert m_uac.call_args[0][2] == "defrag.exe"
    assert m_uac.call_args[0][3] == "D: /D /V"

    # 2. Blocco di sicurezza su deframmentazione tradizionale verso SSD/NVMe
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map):
        res_blk = tools.ottimizza_disco("C", "defrag")
    assert "bloccata" in res_blk.lower()
    assert "ssd" in res_blk.lower()

    # 3. Modalita' auto media-aware: SSD -> /L, HDD -> /D, ignoto -> /O
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D", "E"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=fake_defrag_ok) as m_auto:
        tools.ottimizza_disco("C", "auto")
        tools.ottimizza_disco("D", "auto")
        tools.ottimizza_disco("E", "auto")
    cmds_auto = [c.args[0] for c in m_auto.call_args_list]
    assert ["defrag", "C:", "/L", "/V"] in cmds_auto
    assert ["defrag", "D:", "/D", "/V"] in cmds_auto
    assert ["defrag", "E:", "/O", "/V"] in cmds_auto

    # 4. Analisi frammentazione (Admin con parsing % vs Standard)
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=fake_defrag_ok) as m_ana:
        ana = tools.analizza_ottimizzazione_disco("D")
    assert ana["ok"] is True
    assert ana["frammentazione_pct"] == 14
    assert m_ana.call_args[0][0] == ["defrag", "D:", "/A", "/V"]

    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map), \
         patch("modules.tools.e_amministratore", return_value=False):
        ana_std = tools.analizza_ottimizzazione_disco("D")
    assert "admin" in ana_std["messaggio"].lower()

    # 5. TUTTI (Admin multi-disco + Standard /C /O /V 1 UAC) e guardie DAST
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.mappa_info_dischi_fisici", return_value=disk_map), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=fake_defrag_ok) as m_all:
        res_all = tools.ottimizza_disco("TUTTI", "auto")
    assert "trim" in res_all.lower() and "deframmentazione" in res_all.lower()
    assert len(m_all.call_args_list) == 2

    with patch("modules.tools.elenca_lettere_dischi", return_value=["C", "D"]), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as m_all_uac:
        res_all_uac = tools.ottimizza_disco("TUTTI", "auto")
    assert "uac confermata" in res_all_uac.lower()
    assert m_all_uac.call_args[0][3] == "/C /O /V"

    assert "modalità non valida" in tools.ottimizza_disco("C", "erase").lower()
    assert "non valida" in tools.ottimizza_disco("C & calc", "auto").lower()
    with patch("modules.tools.elenca_lettere_dischi", return_value=["C"]):
        assert "non è presente" in tools.ottimizza_disco("Z", "defrag").lower()


def test_ottimizzazione_rete_anti_jitter_e_dast(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    valid_guid = "{12345678-1234-5678-9ABC-1234567890AB}"

    # DAST: validazione GUID anti command-injection / path traversal
    assert tools._valida_guid_rete(valid_guid) is True
    for bad in ("", "   ", "{123}; calc.exe", "..\\..\\System32", "{12345678-1234-5678-9ABC-1234567890AB}&whoami", None):
        assert tools._valida_guid_rete(bad) is False
    assert tools._leggi_nagle_interfaccia("{bad}; calc") == (None, None)

    # Stato ottimizzazione rete (ottimizzato vs standard)
    with patch("modules.tools._leggi_mmcss_dword", side_effect=[0xFFFFFFFF, 0]), \
         patch("modules.tools._trova_guid_interfacce_rete_attive", return_value=[valid_guid]), \
         patch("modules.tools._leggi_nagle_interfaccia", return_value=(1, 1)):
        st = tools.stato_ottimizzazione_rete()
    assert st["attivo"] is True
    assert st["throttling_off"] is True
    assert st["nagle_off"] is True

    # Attivazione Net Tuning + salvataggio snapshot + ripristino
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._leggi_mmcss_dword", side_effect=[10, 20]), \
         patch("modules.tools._trova_guid_interfacce_rete_attive", return_value=[valid_guid]), \
         patch("modules.tools._leggi_nagle_interfaccia", return_value=(None, 0)), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac:
        msg_on = tools.attiva_ottimizzazione_rete()
        assert "attivato" in msg_on.lower()
        assert tools.ha_ottimizzazione_rete_attiva() is True
        cmd_on = mock_uac.call_args[0][3]
        # Regressione: nessuna virgoletta doppia interna non escapata dentro -Command "..."
        assert cmd_on.count('"') == 2
        assert "NetworkThrottlingIndex" in cmd_on
        assert "4294967295" in cmd_on
        assert "SystemResponsiveness" in cmd_on
        assert "TcpAckFrequency" in cmd_on
        assert "TCPNoDelay" in cmd_on
        assert "Disable-NetAdapterPowerManagement" in cmd_on
        assert "*EEE" in cmd_on

        msg_off = tools.ripristina_ottimizzazione_rete()
        assert "ripristinato" in msg_off.lower()
        assert tools.ha_ottimizzazione_rete_attiva() is False
        cmd_off = mock_uac.call_args[0][3]
        assert cmd_off.count('"') == 2
        assert "/d 10 /f" in cmd_off
        assert "/d 20 /f" in cmd_off
        assert "delete" in cmd_off.lower()
        assert "Enable-NetAdapterPowerManagement" in cmd_off

    # UAC annullato su attivazione e ripristino + eccezione
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._trova_guid_interfacce_rete_attive", return_value=[]), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=5):
        assert "annullata" in tools.attiva_ottimizzazione_rete().lower()
        assert "annullato" in tools.ripristina_ottimizzazione_rete().lower()

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._trova_guid_interfacce_rete_attive", return_value=[]), \
         patch("ctypes.windll.shell32.ShellExecuteW", side_effect=OSError("uac_fail")):
        assert "errore" in tools.attiva_ottimizzazione_rete().lower()
        assert "errore" in tools.ripristina_ottimizzazione_rete().lower()

    # Integrazione in esegui_batch_uac_gaming con ottimizza_rete=True
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools._leggi_mmcss_dword", side_effect=[10, 20]), \
         patch("modules.tools._trova_guid_interfacce_rete_attive", return_value=[valid_guid]), \
         patch("modules.tools._leggi_nagle_interfaccia", return_value=(None, None)), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_batch:
        rb = tools.esegui_batch_uac_gaming(ottimizza_rete=True)
        assert rb["eseguito"] is True
        assert "Net Tuning" in rb["messaggio"]
        assert tools.ha_ottimizzazione_rete_attiva() is True
        assert "NetworkThrottlingIndex" in mock_batch.call_args[0][3]


def test_analizza_processi_rete_e_diagnostica_latenza():
    # _rileva_gateway_predefinito
    fake_route = (
        "Indirizzo rete           Maschera             Gateway       Interfaccia  Metrica\n"
        "          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.50     25\n"
    )
    with patch("subprocess.check_output", return_value=fake_route):
        assert tools._rileva_gateway_predefinito() == "192.168.1.1"
    with patch("subprocess.check_output", side_effect=OSError("err")):
        assert tools._rileva_gateway_predefinito() is None

    # _ping_multiplo + DAST host injection
    bad_ping = tools._ping_multiplo("1.1.1.1 & calc.exe")
    assert bad_ping["stato"] == "Host non valido"
    assert bad_ping["packet_loss_pct"] == 100.0

    fake_ping_out = (
        "Risposta da 1.1.1.1: byte=32 durata=12ms TTL=57\n"
        "Risposta da 1.1.1.1: byte=32 durata=16ms TTL=57\n"
        "Risposta da 1.1.1.1: byte=32 durata=14ms TTL=57\n"
        "Richiesta scaduta.\n"
    )
    with patch("subprocess.check_output", return_value=fake_ping_out):
        pm = tools._ping_multiplo("1.1.1.1", count=4)
    assert pm["stato"] == "OK"
    assert pm["min_ms"] == 12
    assert pm["max_ms"] == 16
    assert pm["jitter_ms"] == 3.0
    assert pm["packet_loss_pct"] == 25.0

    # analizza_processi_rete: aggregazione + flag protetto + AccessDenied
    conns = [
        SimpleNamespace(pid=100, status="ESTABLISHED", raddr=SimpleNamespace(ip="1.1.1.1")),
        SimpleNamespace(pid=100, status="ESTABLISHED", raddr=SimpleNamespace(ip="8.8.8.8")),
        SimpleNamespace(pid=200, status="ESTABLISHED", raddr=SimpleNamespace(ip="52.1.2.3")),
        SimpleNamespace(pid=None, status="LISTEN", raddr=None),
    ]
    fake_procs = {100: MagicMock(name="p100"), 200: MagicMock(name="p200")}
    fake_procs[100].name.return_value = "chrome.exe"
    fake_procs[200].name.return_value = "discord.exe"
    with patch("psutil.net_connections", return_value=conns), \
         patch("psutil.Process", side_effect=lambda pid: fake_procs[pid]), \
         patch("modules.tools.info_rete_attiva", return_value={"interfaccia": "Ethernet"}):
        res_net = tools.analizza_processi_rete(top_n="non_valido")
    assert res_net["totale_connessioni"] == 3
    assert res_net["processi_rete"][0]["name"] == "chrome.exe"
    assert res_net["processi_rete"][0]["established"] == 2
    assert res_net["processi_rete"][0]["protetto"] is False
    assert res_net["processi_rete"][1]["name"] == "discord.exe"
    assert res_net["processi_rete"][1]["protetto"] is True

    with patch("psutil.net_connections", side_effect=psutil.AccessDenied()), \
         patch("modules.tools.info_rete_attiva", return_value={"interfaccia": "Ethernet"}):
        res_denied = tools.analizza_processi_rete()
    assert "avviso" in res_denied

    # diagnostica_latenza_rete: DAST host, problema locale, problema ISP, stabile
    assert "errore" in tools.diagnostica_latenza_rete("bad;host")

    with patch("modules.tools._rileva_gateway_predefinito", return_value="192.168.1.1"), \
         patch("modules.tools.info_rete_attiva", return_value={"interfaccia": "Wi-Fi"}), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": False}), \
         patch("modules.tools._ping_multiplo", side_effect=[
             {"avg_ms": 45.0, "jitter_ms": 22.0, "packet_loss_pct": 0.0},
             {"avg_ms": 60.0, "jitter_ms": 25.0, "packet_loss_pct": 0.0},
         ]):
        diag_loc = tools.diagnostica_latenza_rete()
    assert "locale" in diag_loc["diagnosi"].lower()

    with patch("modules.tools._rileva_gateway_predefinito", return_value="192.168.1.1"), \
         patch("modules.tools.info_rete_attiva", return_value={"interfaccia": "Ethernet"}), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}), \
         patch("modules.tools._ping_multiplo", side_effect=[
             {"avg_ms": 1.0, "jitter_ms": 0.0, "packet_loss_pct": 0.0},
             {"avg_ms": 140.0, "jitter_ms": 35.0, "packet_loss_pct": 0.0},
         ]):
        diag_isp = tools.diagnostica_latenza_rete()
    assert "isp" in diag_isp["diagnosi"].lower() or "esterno" in diag_isp["diagnosi"].lower()

    with patch("modules.tools._rileva_gateway_predefinito", return_value="192.168.1.1"), \
         patch("modules.tools.info_rete_attiva", return_value={"interfaccia": "Ethernet"}), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}), \
         patch("modules.tools._ping_multiplo", side_effect=[
             {"avg_ms": 1.0, "jitter_ms": 0.2, "packet_loss_pct": 0.0},
             {"avg_ms": 14.0, "jitter_ms": 1.5, "packet_loss_pct": 0.0},
         ]):
        diag_ok = tools.diagnostica_latenza_rete()
    assert "nella norma" in diag_ok["diagnosi"].lower()


def test_lhm_single_pass_e_firewall_winreg_e_cache_gaming():
    # 1. Single-pass LHM parsing (CPU temp, watt, ventole + dischi opzionali)
    fake_lhm = {
        "Text": "Computer",
        "Children": [
            {"Text": "CPU Package", "Value": "54,5 °C", "Children": []},
            {"Text": "CPU Package", "Value": "42,1 W", "Children": []},
            {"Text": "Fan #1", "Value": "1150 RPM", "Children": []},
            {"Text": "GPU Fan", "Value": "1800 RPM", "Children": []},
            {
                "Text": "Samsung SSD 980 PRO",
                "ImageURL": "images_icon/hdd.png",
                "Children": [
                    {"Text": "Composite Temperature", "Value": "39 °C", "Children": []},
                    {"Text": "Life", "Value": "98 %", "Children": []},
                ],
            },
        ],
    }
    res_full = tools._estrai_sensori_lhm_single_pass(fake_lhm, includi_dischi=True)
    assert res_full["temp_cpu"] == "54,5 °C"
    assert res_full["watt_pkg"] == "42,1 W"
    assert res_full["ventole"] == ["F1: 1150 RPM"]
    assert "samsung ssd 980 pro" in res_full["dischi_lhm"]
    assert res_full["dischi_lhm"]["samsung ssd 980 pro"]["temp_num"] == 39

    res_fast = tools._estrai_sensori_lhm_single_pass(fake_lhm, includi_dischi=False)
    assert res_fast["temp_cpu"] == "54,5 °C"
    assert res_fast["dischi_lhm"] == {}

    # 1b. Ventole in % da LHM Controls (escludendo header a 0 RPM e ventole GPU) + fallback soli Control
    fake_lhm_pct = {
        "Text": "Computer",
        "Children": [
            {
                "Text": "ASRock H170 Pro4",
                "Children": [
                    {
                        "Text": "Fans",
                        "Children": [
                            {"Text": "Fan #1", "Type": "Fan", "Value": "1492 RPM", "Children": []},
                            {"Text": "Fan #2", "Type": "Fan", "Value": "2547 RPM", "Children": []},
                            {"Text": "Fan #3", "Type": "Fan", "Value": "0 RPM", "Children": []},
                            {"Text": "Fan #4", "Type": "Fan", "Value": "2071 RPM", "Children": []},
                        ],
                    },
                    {
                        "Text": "Controls",
                        "Children": [
                            {"Text": "Fan #1", "Type": "Control", "Value": "64,7 %", "Children": []},
                            {"Text": "Fan #2", "Type": "Control", "Value": "29,8 %", "Children": []},
                            {"Text": "Fan #3", "Type": "Control", "Value": "64,7 %", "Children": []},
                            {"Text": "Fan #4", "Type": "Control", "Value": "100,0 %", "Children": []},
                        ],
                    },
                ],
            },
            {
                "Text": "NVIDIA GeForce RTX 3070",
                "ImageURL": "images_icon/nvidia.png",
                "Children": [
                    {"Text": "Fan #1", "Type": "Fan", "Value": "1200 RPM", "Children": []},
                    {"Text": "Fan #1", "Type": "Control", "Value": "45,0 %", "Children": []},
                ],
            },
        ],
    }
    res_pct = tools._estrai_sensori_lhm_single_pass(fake_lhm_pct, includi_dischi=False)
    assert res_pct["ventole"] == ["F1: 65%", "F2: 30%", "F4: 100%"]

    only_ctrl = {
        "Text": "Controls",
        "Children": [
            {"Text": "Fan #1", "Type": "Control", "Value": "55,2 %", "Children": []},
            {"Text": "Fan #2", "Type": "Control", "Value": "0,0 %", "Children": []},
        ],
    }
    assert tools._estrai_sensori_lhm_single_pass(only_ctrl, includi_dischi=False)["ventole"] == ["F1: 55%"]

    # 2. Lettura Firewall LHM via winreg (zero subprocess)
    fw_reg = tools._regola_firewall_lhm_da_registro()
    assert fw_reg is None or isinstance(fw_reg, bool)

    # 3. NVAPI single-session multi-get
    with patch("modules.tools._nvapi_drs_get_multi", return_value=(
        True,
        {tools._NVAPI_LOW_LATENCY_ID: 1, tools._NVAPI_POWER_MIZER_ID: 1},
    )) as mock_multi:
        st_nv = tools.stato_tuning_nvidia_gaming()
    assert st_nv["attivo"] is True
    mock_multi.assert_called_once()

    # 4. Cache TTL polling in stato_ottimizzazioni_gaming(usa_cache=True) + invalidazione
    tools.invalida_cache_stato_gaming()
    with patch("modules.tools._nvapi_drs_get_multi", return_value=(
             True,
             {tools._NVAPI_FRL_FPS_ID: 141, tools._NVAPI_LOW_LATENCY_ID: 1, tools._NVAPI_POWER_MIZER_ID: 1},
         )) as mock_nv_all, \
         patch("modules.tools._stato_servizi_dettaglio", return_value={}), \
         patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"attivo": False}), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "protetto_firewall": True}) as mock_lhm_sec, \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True}), \
         patch("modules.tools.info_monitor_principale", return_value={"dldsr_attivo": False, "risoluzioni_dldsr": []}) as mock_mon, \
         patch("modules.tools.leggi_timer_resolution_ms", return_value=0.5), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 200, "free_mb": 8000}):
        s1 = tools.stato_ottimizzazioni_gaming(usa_cache=True)
        s2 = tools.stato_ottimizzazioni_gaming(usa_cache=True)
        assert s1["fps_cap"] == 141 and s2["fps_cap"] == 141
        assert mock_nv_all.call_count == 1
        assert mock_lhm_sec.call_count == 1
        assert mock_mon.call_count == 1

        # Dopo invalidazione cache rilegge subito
        tools.invalida_cache_stato_gaming()
        tools.stato_ottimizzazioni_gaming(usa_cache=True)
        assert mock_nv_all.call_count == 2
        assert mock_lhm_sec.call_count == 2
        assert mock_mon.call_count == 2


def test_settings_ping_warn_crit_validation():
    import config.settings as settings
    ok_bad, _, err_bad = settings.valida_e_normalizza_settings({"PING_WARN_MS": 150, "PING_CRIT_MS": 100})
    assert ok_bad is False
    assert "PING_WARN_MS" in err_bad
    ok_good, puliti, _ = settings.valida_e_normalizza_settings({"PING_WARN_MS": 80, "PING_CRIT_MS": 150})
    assert ok_good is True
    assert puliti["PING_WARN_MS"] == 80
    assert puliti["PING_CRIT_MS"] == 150


def test_esegui_comando_elevato_admin_e_uac():
    # Admin -> subprocess.run senza ShellExecuteW
    with patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="OK", stderr="")) as mock_run, \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        ok, usato_uac, dettaglio = tools.esegui_comando_elevato("reg.exe", ["query", "HKLM\\SOFTWARE"], "query HKLM\\SOFTWARE")
    assert ok is True and usato_uac is False and dettaglio == "OK"
    mock_run.assert_called_once()
    assert mock_run.call_args[0][0] == ["reg.exe", "query", "HKLM\\SOFTWARE"]
    mock_uac.assert_not_called()

    # Utente standard -> ShellExecuteW senza subprocess.run
    with patch("modules.tools.e_amministratore", return_value=False), \
         patch("subprocess.run") as mock_run2, \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac2:
        ok2, usato_uac2, dettaglio2 = tools.esegui_comando_elevato("reg.exe", ["add", "x"], "add x")
    assert ok2 is True and usato_uac2 is True and dettaglio2 == ""
    mock_uac2.assert_called_once()
    mock_run2.assert_not_called()


def test_funzioni_privilegiate_tools_zero_uac_quando_admin(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    valid_guid = "{12345678-1234-5678-9ABC-1234567890AB}"
    tools._SERVIZI_IN_PAUSA.clear()

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools._leggi_start_type_servizio", return_value="auto"), \
         patch("modules.tools._svuota_standby_list_in_process", return_value=True), \
         patch("modules.tools._leggi_mmcss_dword", side_effect=[10, 20, 10, 20]), \
         patch("modules.tools._trova_guid_interfacce_rete_attive", return_value=[valid_guid]), \
         patch("modules.tools._leggi_nagle_interfaccia", return_value=(None, None)), \
         patch("modules.tools._leggi_hags_attivo", return_value=False), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"attivo": True, "esposto_lan": False, "protetto_firewall": False, "sicuro": True}), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as mock_run, \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        rb = tools.esegui_batch_uac_gaming(servizi=["WSearch"], abilita_hags_flag=True, pulisci_standby=True, ottimizza_rete=True)
        assert rb["eseguito"] is True
        assert "zero uac" in rb["messaggio"].lower()
        assert tools.ha_ottimizzazione_rete_attiva() is True

        msg_hags = tools.abilita_hags()
        assert "zero uac" in msg_hags.lower()

        msg_fw = tools.blocca_lhm_da_lan()
        assert "zero uac" in msg_fw.lower()

        msg_net = tools.attiva_ottimizzazione_rete()
        assert "zero uac" in msg_net.lower()

    mock_uac.assert_not_called()
    assert mock_run.call_count == 4


def test_esegui_batch_ripristino_gaming_admin_e_uac(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    valid_guid = "{12345678-1234-5678-9ABC-1234567890AB}"

    def _seed_state():
        tools._SERVIZI_IN_PAUSA[:] = ["WSearch"]
        tools._salva_gaming_state({
            "servizi_in_pausa": ["WSearch"],
            "servizi_start_type": {"WSearch": "auto"},
            "net_tuning_snapshot": {"NetworkThrottlingIndex": 10, "SystemResponsiveness": 20, "interfaces": {valid_guid: {}}},
        })

    # Admin -> 0 UAC
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as mock_run, \
         patch("ctypes.windll.shell32.ShellExecuteW") as mock_uac:
        _seed_state()
        res_adm = tools.esegui_batch_ripristino_gaming(riavvia_servizi=True, ripristina_rete=True)
        assert res_adm["eseguito"] is True
        assert "zero uac" in res_adm["messaggio"].lower()
        assert tools.ha_servizi_gaming_in_pausa() is False
        assert tools.ha_ottimizzazione_rete_attiva() is False
    mock_run.assert_called_once()
    mock_uac.assert_not_called()

    # Standard -> 1 solo UAC
    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=False), \
         patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_uac2:
        _seed_state()
        res_uac = tools.esegui_batch_ripristino_gaming(riavvia_servizi=True, ripristina_rete=True)
    assert res_uac["eseguito"] is True
    assert "1 solo prompt" in res_uac["messaggio"].lower()
    mock_uac2.assert_called_once()


def test_lhm_backoff_e_reset():
    from modules import lhm_sensors

    lhm_sensors.reset_lhm_backoff()
    lhm_sensors._chiudi_lhm_http()
    fake_conn = MagicMock()
    fake_conn.request.side_effect = OSError("conn refused")
    with patch("http.client.HTTPConnection", return_value=fake_conn) as mock_http:
        with pytest.raises(OSError):
            lhm_sensors._scarica_json_lhm()
        assert mock_http.call_count == 1
        # Seconda chiamata entro il backoff: non apre nemmeno la socket
        with pytest.raises(OSError, match="backoff"):
            lhm_sensors._scarica_json_lhm()
        assert mock_http.call_count == 1

    lhm_sensors.reset_lhm_backoff()
    fake_resp = MagicMock(status=200)
    fake_resp.read.return_value = b'{"Children": []}'
    fake_conn_ok = MagicMock()
    fake_conn_ok.getresponse.return_value = fake_resp
    with patch("http.client.HTTPConnection", return_value=fake_conn_ok):
        data = lhm_sensors._scarica_json_lhm()
    assert data == {"Children": []}

    # Finestra startup: usa _LHM_STARTUP_BACKOFF_SEC (0.35 s) invece di 3.0 s
    lhm_sensors._chiudi_lhm_http()
    with patch("http.client.HTTPConnection", return_value=fake_conn), \
         patch("modules.lhm_sensors.time.monotonic", return_value=100.0):
        lhm_sensors.segnala_lhm_avviato(8.0)
        with pytest.raises(OSError):
            lhm_sensors._scarica_json_lhm()
    assert lhm_sensors._LHM_FAIL_UNTIL == pytest.approx(100.35)
    lhm_sensors.reset_lhm_backoff()
    lhm_sensors._chiudi_lhm_http()


def test_pdh_standby_query_persistente_e_hw_cache(tmp_path):
    # Verifica 2 letture consecutive reali PDH (1 sola apertura query nella sessione)
    tools._chiudi_pdh_standby()
    m1 = tools.leggi_memoria_standby()
    assert "standby_mb" in m1 and "free_mb" in m1
    if tools._PDH_STATE is not None:
        st_ref = tools._PDH_STATE
        m2 = tools.leggi_memoria_standby()
        assert tools._PDH_STATE is st_ref
        assert "free_mb" in m2
    tools._chiudi_pdh_standby()

    # Cache persistente HW (RAM e Dischi)
    cache_file = str(tmp_path / "hw_cache.json")
    with patch("modules.tools.HW_CACHE_FILE", cache_file), \
         patch("modules.tools.elenca_lettere_dischi", return_value=["C"]):
        tools.salva_hw_cache({
            "ram_info": {"banchi": [{"slot_breve": "ChA-0", "gb": 8, "frequenza_mhz": 3200, "voltaggio": "1.20V", "part_number": "X"}], "totale_gb": 8, "tipo": "DDR4", "frequenza_mhz": 3200, "modalita_canale": "Single Channel"},
            "dischi_info": {"C": {"drive": "PhysicalDrive0", "modello": "NVMe", "tipo": "SSD", "bus": "NVMe", "health_win": "Healthy"}},
        })
        with patch("subprocess.check_output") as mock_ps:
            ram_c = tools.info_banchi_ram(usa_cache=True)
            disk_c = tools.mappa_info_dischi_fisici(usa_cache=True)
        mock_ps.assert_not_called()
        assert ram_c["totale_gb"] == 8
        assert disk_c["C"]["tipo"] == "SSD"


def test_batch_gaming_e_ripristino_con_win_tuning_e_defender(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    tools._SERVIZI_IN_PAUSA.clear()

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools._prepara_comandi_win_gaming", return_value=(["reg.exe add x"], {"GameDVR_Enabled": 1, "Win32PrioritySeparation": 2})), \
         patch("modules.tools._imposta_gamedvr_hkcu") as mock_dvr, \
         patch("modules.tools.stato_defender_scan_tuning", return_value={"scan_avg_cpu_load_factor": 50, "scan_only_if_idle": True}), \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as mock_run:
        res_on = tools.esegui_batch_uac_gaming(attiva_win_tuning=True, attiva_defender_cap=True)
        assert res_on["eseguito"] is True
        assert "Win Gaming Tuning" in res_on["messaggio"]
        assert "Defender Scan Cap 20%" in res_on["messaggio"]
        mock_dvr.assert_called_with(abilita=False)
        st = tools._carica_gaming_state()
        assert "win_gaming_snapshot" in st and "defender_scan_snapshot" in st

    with patch("modules.tools.GAMING_STATE_FILE", state_file), \
         patch("modules.win_gaming_tuning.GAMING_STATE_FILE", state_file), \
         patch("modules.tools.e_amministratore", return_value=True), \
         patch("modules.tools._prepara_comandi_win_gaming", return_value=(["reg.exe add y"], {"GameDVR_Enabled": 1})), \
         patch("modules.tools._imposta_gamedvr_hkcu") as mock_dvr_off, \
         patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")):
        res_off = tools.esegui_batch_ripristino_gaming(
            riavvia_servizi=False, ripristina_rete=False, ripristina_win_tuning=True, ripristina_defender_cap=True
        )
        assert res_off["eseguito"] is True
        assert "Win Gaming Tuning ripristinato" in res_off["messaggio"]
        assert "Defender Scan Cap ripristinato" in res_off["messaggio"]
        mock_dvr_off.assert_called_with(abilita=True)
        st_after = tools._carica_gaming_state()
        assert "win_gaming_snapshot" not in st_after and "defender_scan_snapshot" not in st_after
    assert mock_run.called


def test_stima_consumo_psu_calcolo_soglie_e_dedup_dischi():
    import config.settings as cfg

    ram_4 = {"banchi": [{"gb": 8}, {"gb": 4}, {"gb": 8}, {"gb": 4}]}
    # C: e D: sulla stessa PhysicalDrive0 (SSD), E: HDD su PhysicalDrive1 -> deduplicati = 1 SSD (3W) + 1 HDD (6.5W) = 9.5W
    dischi = {
        "C": {"drive": "PhysicalDrive0", "tipo": "SSD", "bus": "SATA"},
        "D": {"drive": "PhysicalDrive0", "tipo": "SSD", "bus": "SATA"},
        "E": {"drive": "PhysicalDrive1", "tipo": "HDD", "bus": "SATA"},
    }
    # CPU 25W -> VRM 2.0W; base 25W; RAM 12W; Dischi 9.5W; 3 ventole 6W -> Sys = 54.5W; GPU 60W -> Totale = 139.5W
    res_ok = tools.stima_consumo_psu(
        cpu_watt=25.0,
        gpu_watt=60.0,
        ram_info=ram_4,
        dischi_info=dischi,
        num_ventole=3,
        psu_wattage=650,
        picco_precedente_w=100.0,
    )
    assert res_ok["sys_w"] == pytest.approx(54.5)
    assert res_ok["totale_w"] == pytest.approx(139.5)
    assert res_ok["picco_w"] == pytest.approx(139.5)
    assert res_ok["stato"] == "Ottimo"
    assert res_ok["colore"] == "#81c784"
    assert res_ok["parziale"] is False

    # Soglia Alto (>= 75%) e preservazione picco precedente
    res_alto = tools.stima_consumo_psu(
        cpu_watt=100.0, gpu_watt=320.0, ram_info=ram_4, dischi_info=dischi,
        num_ventole=3, psu_wattage=600, picco_precedente_w=520.0,
    )
    assert res_alto["carico_pct"] >= 75.0
    assert res_alto["stato"] == "Alto"
    assert res_alto["colore"] == "#ffb74d"
    assert res_alto["picco_w"] == pytest.approx(520.0)

    # Soglia Critico [!] (>= 90%)
    res_crit = tools.stima_consumo_psu(
        cpu_watt=150.0, gpu_watt=350.0, ram_info=ram_4, dischi_info=dischi,
        num_ventole=3, psu_wattage=600,
    )
    assert res_crit["carico_pct"] >= 90.0
    assert res_crit["stato"] == "Critico [!]"
    assert res_crit["colore"] == "#ff5252"

    # Sensori parziali (CPU/GPU None) -> nessun crash, parziale=True
    res_part = tools.stima_consumo_psu(cpu_watt=None, gpu_watt=None)
    assert res_part["parziale"] is True
    assert res_part["cpu_w"] is None and res_part["gpu_w"] is None
    assert res_part["totale_w"] == res_part["sys_w"]

    # Validazione PSU_WATTAGE in settings (range 200-2000 W)
    assert cfg.valida_e_normalizza_settings({"PSU_WATTAGE": 150})[0] is False
    assert cfg.valida_e_normalizza_settings({"PSU_WATTAGE": 2500})[0] is False
    ok_psu, puliti_psu, _ = cfg.valida_e_normalizza_settings({"PSU_WATTAGE": 750})
    assert ok_psu is True and puliti_psu["PSU_WATTAGE"] == 750


def test_state_store_nvml_driver_powrprof_e_diagnostica_extra(tmp_path):
    from modules import lhm_sensors, state_store

    # 1. state_store atomico: salva, carica, rimuove se vuoto
    sf = str(tmp_path / "sub" / "state.json")
    assert state_store.carica_json_file(sf) == {}
    state_store.salva_json_file(sf, {"a": 1})
    assert state_store.carica_json_file(sf) == {"a": 1}
    state_store.salva_json_file(sf, {}, rimuovi_se_vuoto=True)
    assert not os.path.exists(sf)

    # 2. NVML driver version in-process & static cache
    fake_nvml = MagicMock()
    fake_nvml.nvmlDeviceGetHandleByIndex.return_value = "h0"
    fake_nvml.nvmlSystemGetDriverVersion.return_value = b"572.16"
    tools._chiudi_nvml()
    with patch.dict("sys.modules", {"pynvml": fake_nvml}):
        assert tools._leggi_driver_gpu_nvml() == "572.16"
        info_v = tools.info_versioni_sistema()
        assert info_v["driver_gpu"] == "572.16"
    tools._chiudi_nvml()

    # 3. Live settings propagation su applica_fps_cap_gaming
    import config.settings as cfg
    with patch("modules.tools.GAMING_STATE_FILE", sf), \
         patch.object(cfg, "FPS_CAP_MARGIN_HZ", 5), \
         patch.object(cfg, "FPS_CAP_MIN", 30), \
         patch("modules.tools._nvapi_drs_frl_fps", side_effect=[(True, None), (True, 139)]):
        res_fps = tools.applica_fps_cap_gaming({"larghezza": 1920, "altezza": 1080, "refresh_hz": 144})
    assert res_fps["target_fps"] == 139

    # 4. Snapshot ordering: Game Mode salvato PRIMA delle modifiche HKCU
    state_ord = str(tmp_path / "order_state.json")
    call_seq = []
    with patch("modules.tools.GAMING_STATE_FILE", state_ord), \
         patch("modules.tools._trova_o_crea_prestazioni_eccellenti", return_value="11111111-1111-1111-1111-111111111111"), \
         patch("modules.tools._ottimizza_piano_gaming", return_value=[]), \
         patch("modules.tools._imposta_piano_energetico"), \
         patch("modules.tools.attiva_game_mode_windows", side_effect=lambda: call_seq.append("gm") or "ok"), \
         patch("modules.tools.applica_ottimizzazioni_registro_gaming", side_effect=lambda: call_seq.append("reg") or []), \
         patch("modules.tools.applica_fps_cap_gaming", return_value={"applicato": False}), \
         patch("modules.tools.applica_tuning_nvidia_gaming", return_value={"applicato": False}), \
         patch("modules.tools.imposta_timer_resolution_gaming", return_value={"messaggio": ""}), \
         patch("modules.tools.avvia_guardiano_islc", return_value=False), \
         patch("modules.tools.imposta_priorita_processo_corrente", return_value=True), \
         patch("modules.tools.imposta_priorita_background_gaming", return_value=[]), \
         patch("modules.tools.applica_boost_processi_gioco", return_value={"messaggio": ""}), \
         patch.object(cfg, "GAMING_CLOSE_BACKGROUND_APPS", False), \
         patch("psutil.process_iter", return_value=[]):
        tools.attiva_modalita_prestazioni()
    assert call_seq == ["gm", "reg"]

    # 5. Diagnostica pre-partita segnala cap CPU < 100% e accelerazione mouse
    mon_ok = {"larghezza": 2560, "altezza": 1080, "refresh_hz": 75, "risoluzioni_dldsr": ["3413x1440"], "dldsr_attivo": True}
    ram_ok = {"banchi": [{"gb": 8}, {"gb": 8}], "modalita_canale": "Dual Channel", "tipo": "DDR4", "frequenza_mhz": 3200}
    with patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_vrr_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"vbs_attivo": False, "hvci_attivo": False, "attivo": False}), \
         patch("modules.tools._launcher_opzionali_attivi", return_value=[]), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 400, "free_mb": 4000}), \
         patch("modules.tools.info_rete_attiva", return_value={"nome": "Ethernet", "ip": "192.168.1.2", "link_mbps": 1000}), \
         patch("modules.tools.misura_ping", return_value={"ms": 14, "stato": "14 ms"}), \
         patch("psutil.disk_usage", return_value=SimpleNamespace(percent=50.0, free=200 * 1024**3)), \
         patch("psutil.virtual_memory", return_value=SimpleNamespace(percent=50.0)), \
         patch("modules.tools.stato_ram_windows_lite", return_value={"attivo": True}), \
         patch("modules.tools.monitora_gpu", return_value={"temperatura_num": 40, "temperatura_c": "40°C", "gpu": "NVIDIA GeForce RTX 3070", "vram_totale_mb": "8192"}), \
         patch("modules.tools.leggi_sensori_cpu", return_value={"temperatura_c": "42,0 °C"}), \
         patch("modules.tools.leggi_max_processor_state_ac_win32", return_value=99), \
         patch("modules.tools.leggi_accelerazione_mouse_windows", return_value=True), \
         patch("modules.tools.info_monitor_principale", return_value=mon_ok):
        res_adv = tools.diagnostica_pre_partita(ram_ok, {"C": {"tipo": "SSD", "bus": "NVMe"}})
    assert "99%" in res_adv["testo"]
    assert "Accelerazione mouse" in res_adv["testo"]

    # 6. LHM preserva cache dischi su errore HTTP transitorio + powrprof smoke test
    lhm_res = lhm_sensors.leggi_sensori_lhm(
        includi_dischi=False,
        scarica_fn=MagicMock(side_effect=OSError("transient")),
        dischi_cache={"samsung": {"temp_num": 38}},
    )
    assert lhm_res["dischi_lhm"] == {"samsung": {"temp_num": 38}}
    assert tools._leggi_piano_attivo_win32() is not None
    assert tools.analizza_spazio_disco("C:", cache_mb={})["unita"] == "C:"

    # 7. Native ICMP handle persistente + _ping_multiplo nativo + cleanup
    import struct
    reply_ok = struct.pack("<III", 0x01010101, 0, 11) + b"\x00" * 116
    fake_iphlp = MagicMock()
    fake_iphlp.IcmpCreateFile.return_value = 555

    def _fake_icmp_send(handle, ip, payload, plen, opt, buf, blen, timeout):
        buf.raw = reply_ok
        return 1

    fake_iphlp.IcmpSendEcho.side_effect = _fake_icmp_send
    tools._chiudi_icmp_handle()
    with patch("ctypes.windll.iphlpapi", fake_iphlp), \
         patch("socket.gethostbyname", return_value="1.1.1.1"):
        p_res = tools._ping_icmp_in_process("1.1.1.1")
        pm_nat = tools._ping_multiplo("1.1.1.1", count=3)
    assert p_res == {"host": "1.1.1.1", "ms": 11, "stato": "11 ms"}
    assert pm_nat["stato"] == "OK"
    assert pm_nat["campioni_ms"] == [11, 11, 11]
    assert pm_nat["jitter_ms"] == 0.0
    tools._chiudi_icmp_handle()

    # 8. _throttle_safe_background_apps ON e OFF
    p_chrome = MagicMock()
    p_chrome.info = {"pid": 4321, "name": "chrome.exe"}
    tools._THROTTLED_SAFE_PIDS.clear()
    with patch("psutil.process_iter", return_value=[p_chrome]), \
         patch("modules.tools.imposta_efficiency_mode_processo", return_value=True) as m_eco_bg:
        th = tools._throttle_safe_background_apps(True)
    assert th == ["chrome.exe"]
    assert 4321 in tools._THROTTLED_SAFE_PIDS
    m_eco_bg.assert_called_with(4321, abilita=True)
    with patch("psutil.Process", return_value=p_chrome), \
         patch("modules.tools.imposta_efficiency_mode_processo", return_value=True) as m_eco_off:
        tools._throttle_safe_background_apps(False)
    assert tools._THROTTLED_SAFE_PIDS == set()
    m_eco_off.assert_called_with(4321, abilita=False)

    # 9. _imposta_valore_ac_win32 / _imposta_piano_attivo_win32 con mock WinDLL
    fake_powr = MagicMock()
    fake_powr.PowerWriteACValueIndex.return_value = 0
    fake_powr.PowerSetActiveScheme.return_value = 0
    with patch("ctypes.WinDLL", return_value=fake_powr):
        g = "11111111-1111-1111-1111-111111111111"
        assert tools._imposta_valore_ac_win32(g, g, g, 100) is True
        assert tools._imposta_piano_attivo_win32(g) is True


def test_transazione_json_wuauserv_e_moduli_estratti(tmp_path):
    from config import settings as cfg
    from modules import islc_memory, net_tuning, state_store, storage_tools

    # 1. state_store.transazione_json accorpa scritture multiple e annidate in 1 solo os.replace
    target = str(tmp_path / "batch_state.json")
    real_replace = os.replace
    with patch("os.replace", side_effect=real_replace) as mock_replace:
        with state_store.transazione_json(target):
            state_store.salva_json_file(target, {"a": 1})
            with state_store.transazione_json(target):
                cur = state_store.carica_json_file(target)
                cur["b"] = 2
                state_store.salva_json_file(target, cur)
            assert mock_replace.call_count == 0
        assert mock_replace.call_count == 1
    assert state_store.carica_json_file(target) == {"a": 1, "b": 2}

    # Flusha comunque eventuali scritture già bufferizzate prima di un'eccezione (crash-safety snapshot)
    with patch("os.replace", side_effect=real_replace) as mock_replace2:
        with pytest.raises(RuntimeError):
            with state_store.transazione_json(target):
                state_store.salva_json_file(target, {"a": 999})
                raise RuntimeError("abort")
        assert mock_replace2.call_count == 1
    assert state_store.carica_json_file(target) == {"a": 999}

    # 2. wuauserv presente nei servizi gaming pausabili e start-type predefiniti
    assert "wuauserv" in cfg.GAMING_PAUSABLE_SERVICES
    assert tools._DEFAULT_SERVICE_START_TYPES["wuauserv"] == "demand"

    # 3. Smoke check dei nuovi moduli estratti islc_memory, net_tuning e storage_tools
    assert hasattr(islc_memory, "avvia_guardiano_islc")
    assert hasattr(net_tuning, "diagnostica_latenza_rete")
    assert storage_tools.maschera_percorso_utente("") == ""
    assert tools.stato_salute_dischi(mappa_info={}, dischi_lhm={}) == {}


def test_ntfs_tuning_cache_nvapi_memory_compression_e_power_tuning(tmp_path):
    from modules import power_tuning, state_store, storage_tools, win_gaming_tuning

    # 1. NTFS SSD tuning (stato, attiva, ripristina + UAC annullato)
    state_file = str(tmp_path / "ntfs_state.json")
    with patch("modules.storage_tools._leggi_ntfs_reg_valore", return_value=2):
        st = storage_tools.stato_ntfs_tuning()
        assert st["attivo"] is False
        assert st["last_access_raw"] == 2
        assert st["disable_8dot3_raw"] == 2

        res_cancel = storage_tools.attiva_ntfs_tuning(
            state_file=state_file,
            esegui_elevato_fn=lambda *a, **k: (False, True, "annullato"),
        )
        assert "annullata" in res_cancel.lower()

        res_on = storage_tools.attiva_ntfs_tuning(
            state_file=state_file,
            esegui_elevato_fn=lambda *a, **k: (True, False, ""),
        )
        assert "attivato" in res_on.lower()
        snap = state_store.carica_json_file(state_file).get("ntfs_tuning_snapshot")
        assert snap == {"last_access": 2, "disable_8dot3": 2}

    res_off = storage_tools.ripristina_ntfs_tuning(
        state_file=state_file,
        esegui_elevato_fn=lambda *a, **k: (True, False, ""),
    )
    assert "ripristinato" in res_off.lower()
    assert not os.path.exists(state_file)

    # 2. Cache NVAPI in stato_ottimizzazioni_gaming(usa_cache=True) + invalidazione
    tools.invalida_cache_stato_gaming()
    with patch("modules.tools._leggi_nvapi_stato_gaming", return_value={"fps_cap": 141, "nv_tune": {"disponibile": True, "low_latency_on": True, "power_max_on": True, "attivo": True}}) as m_nv, \
         patch("modules.tools._stato_servizi_dettaglio", return_value={}), \
         patch("modules.tools._leggi_hags_attivo", return_value=True), \
         patch("modules.tools._leggi_physx_auto", return_value=False), \
         patch("modules.tools._leggi_stato_vbs_hvci", return_value={"attivo": False}), \
         patch("modules.tools.stato_sicurezza_lhm", return_value={"protetto_firewall": True}), \
         patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}), \
         patch("modules.tools.stato_win_gaming_tuning", return_value={"attivo": True}), \
         patch("modules.tools.stato_porte_inutilizzate_rapido", return_value={"attivo": True, "totale_attivi": 0, "totale_gestiti": 0}), \
         patch("modules.tools.info_monitor_principale", return_value={"dldsr_attivo": False}), \
         patch("modules.tools.leggi_timer_resolution_ms", return_value=0.5), \
         patch("modules.tools.leggi_memoria_standby", return_value={"standby_mb": 100, "free_mb": 4000}):
        tools.stato_ottimizzazioni_gaming(usa_cache=True)
        tools.stato_ottimizzazioni_gaming(usa_cache=True)
        assert m_nv.call_count == 1
        tools.invalida_cache_stato_gaming()
        tools.stato_ottimizzazioni_gaming(usa_cache=True)
        assert m_nv.call_count == 2

    # 3. Cache Memory Compression in win_gaming_tuning
    win_gaming_tuning._MM_COMPRESSION_CACHE["ts"] = 0.0
    win_gaming_tuning._MM_COMPRESSION_CACHE["val"] = None
    with patch("modules.win_gaming_tuning.subprocess.check_output", return_value="True\n") as m_mm:
        assert win_gaming_tuning.stato_memory_compression(usa_cache=True)["attiva"] is True
        assert win_gaming_tuning.stato_memory_compression(usa_cache=True)["attiva"] is True
        assert m_mm.call_count == 1

    # 4. Modulo estratto power_tuning
    assert power_tuning.classifica_modalita_piano("Bilanciato") == "bilanciato"
    assert power_tuning.classifica_modalita_piano("Prestazioni eccellenti") == "gaming"
    assert power_tuning.classifica_modalita_piano("Custom") == "altro"








