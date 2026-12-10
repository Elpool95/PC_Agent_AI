# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import base64
import json
from types import SimpleNamespace
from unittest.mock import patch

from modules import hardware_ports as hp


class _FakeRegKey:
    def __init__(self, path="", subkeys=None, values=None):
        self._path = path
        self._subkeys = list(subkeys or [])
        self._values = dict(values or {})

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_stato_rapido_registro_attivi_vs_disabilitati(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    enum_tree = {
        r"SYSTEM\CurrentControlSet\Enum\ACPI\PNP0501": _FakeRegKey(
            path=r"SYSTEM\CurrentControlSet\Enum\ACPI\PNP0501", subkeys=["0"]
        ),
        r"SYSTEM\CurrentControlSet\Enum\ACPI\PNP0501\0": _FakeRegKey(
            path=r"SYSTEM\CurrentControlSet\Enum\ACPI\PNP0501\0",
            values={"FriendlyName": "Porta di comunicazione (COM1)", "ConfigFlags": 0},
        ),
        r"SYSTEM\CurrentControlSet\Enum\ROOT\KDNIC": _FakeRegKey(
            path=r"SYSTEM\CurrentControlSet\Enum\ROOT\KDNIC", subkeys=["0000"]
        ),
        r"SYSTEM\CurrentControlSet\Enum\ROOT\KDNIC\0000": _FakeRegKey(
            path=r"SYSTEM\CurrentControlSet\Enum\ROOT\KDNIC\0000",
            values={"FriendlyName": "Microsoft Kernel Debug Network Adapter", "ConfigFlags": 0},
        ),
        r"SYSTEM\CurrentControlSet\Enum\ROOT\UNNAMED_DEVICE": _FakeRegKey(
            path=r"SYSTEM\CurrentControlSet\Enum\ROOT\UNNAMED_DEVICE", subkeys=["0000"]
        ),
        r"SYSTEM\CurrentControlSet\Enum\ROOT\UNNAMED_DEVICE\0000": _FakeRegKey(
            path=r"SYSTEM\CurrentControlSet\Enum\ROOT\UNNAMED_DEVICE\0000",
            values={
                "DeviceDesc": "@oem18.inf,%nvvad%;NVIDIA Virtual Audio Device (Wave Extensible) (WDM)",
                "ConfigFlags": 0,
            },
        ),
    }

    def _fake_open(hive_or_key, subkey, _res=0, _sam=0):
        full = f"{hive_or_key._path}\\{subkey}" if isinstance(hive_or_key, _FakeRegKey) else subkey
        if full not in enum_tree:
            raise OSError("missing")
        return enum_tree[full]

    def _fake_enum(key, idx):
        if idx >= len(key._subkeys):
            raise OSError("end")
        return key._subkeys[idx]

    def _fake_query(key, name):
        if name not in key._values:
            raise OSError("missing val")
        return key._values[name], 1

    with patch.object(hp.winreg, "OpenKey", side_effect=_fake_open), \
         patch.object(hp.winreg, "EnumKey", side_effect=_fake_enum), \
         patch.object(hp.winreg, "QueryValueEx", side_effect=_fake_query):
        st_on = hp.stato_porte_inutilizzate_rapido(state_file=state_file)

    assert st_on["totale_attivi"] == 3
    assert st_on["attivo"] is False
    ids_on = {d["instance_id"] for d in st_on["sicuri_attivi"]}
    assert ids_on == {r"ACPI\PNP0501\0", r"ROOT\KDNIC\0000", r"ROOT\UNNAMED_DEVICE\0000"}

    # Con ConfigFlags |= 1 e snapshot salvato -> stato OPT (totale_attivi == 0)
    for key_path in (
        r"SYSTEM\CurrentControlSet\Enum\ACPI\PNP0501\0",
        r"SYSTEM\CurrentControlSet\Enum\ROOT\KDNIC\0000",
        r"SYSTEM\CurrentControlSet\Enum\ROOT\UNNAMED_DEVICE\0000",
    ):
        enum_tree[key_path]._values["ConfigFlags"] = 1

    with open(state_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "ports_disabled_snapshot": [
                    {"instance_id": r"ACPI\PNP0501\0", "nome": "COM1", "categoria": "Porta seriale COM"}
                ]
            },
            f,
        )

    with patch.object(hp.winreg, "OpenKey", side_effect=_fake_open), \
         patch.object(hp.winreg, "EnumKey", side_effect=_fake_enum), \
         patch.object(hp.winreg, "QueryValueEx", side_effect=_fake_query):
        st_off = hp.stato_porte_inutilizzate_rapido(state_file=state_file)

    assert st_off["totale_attivi"] == 0
    assert st_off["totale_gestiti"] == 1
    assert st_off["attivo"] is True


def test_scansiona_porte_inutilizzate_classificazione_completa(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    fake_payload = {
        "board": {"Manufacturer": "ASRock", "Product": "H170 Pro4", "BIOS": "P7.30"},
        "devices": [
            {"Class": "Ports", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "Porta di comunicazione (COM1)", "InstanceId": r"ACPI\PNP0501\0"},
            {"Class": "Ports", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "USB-SERIAL CH340 (COM3)", "InstanceId": r"USB\VID_1A86&PID_7523\5&1234"},
            {"Class": "Net", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "Microsoft Kernel Debug Network Adapter", "InstanceId": r"ROOT\KDNIC\0000"},
            {"Class": "MEDIA", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "NVIDIA Virtual Audio Device (Wave Extensible) (WDM)", "InstanceId": r"ROOT\UNNAMED_DEVICE\0000"},
            {"Class": "MEDIA", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "High Definition Audio Device (Realtek)", "InstanceId": r"HDAUDIO\FUNC_01&VEN_10EC&DEV_0892\4&13FD&0&0001"},
            {"Class": "MEDIA", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "NVIDIA High Definition Audio", "InstanceId": r"HDAUDIO\FUNC_01&VEN_10DE&DEV_009E\5&265B&0&0001"},
            {"Class": "Net", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "WAN Miniport (PPTP)", "InstanceId": r"SWD\MSRRAS\MS_PPTPMINIPORT"},
            {"Class": "System", "Status": "Error", "Problem": "CM_PROB_FAILED_INSTALL", "FriendlyName": "Controller del bus di gestione sistema", "InstanceId": r"PCI\VEN_8086&DEV_A123\3&1158&0&FC"},
        ],
        "pcie_empty": [
            {"FriendlyName": "Porta radice PCI Express", "InstanceId": r"PCI\VEN_8086&DEV_A112\3&1158&0&E0"},
        ],
        "sata_disks": [
            {"Model": "Samsung SSD 850 EVO", "PNPDeviceID": r"SCSI\DISK&VEN_SAMSUNG\000", "InterfaceType": "IDE"},
            {"Model": "Samsung SSD 990 1TB", "PNPDeviceID": r"SCSI\DISK&VEN_NVME\000", "InterfaceType": "SCSI"},
        ],
    }

    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(fake_payload), stderr="")):
        res = hp.scansiona_porte_inutilizzate(state_file=state_file)

    assert res["ok"] is True
    sicuri_ids = {d["instance_id"] for d in res["sicuri_attivi"]}
    opz_ids = {d["instance_id"] for d in res["opzionali_attivi"]}
    assert sicuri_ids == {r"ACPI\PNP0501\0", r"ROOT\KDNIC\0000", r"ROOT\UNNAMED_DEVICE\0000"}
    assert r"USB\VID_1A86&PID_7523\5&1234" not in sicuri_ids
    assert opz_ids == {r"HDAUDIO\FUNC_01&VEN_10DE&DEV_009E\5&265B&0&0001", r"SWD\MSRRAS\MS_PPTPMINIPORT"}
    assert len(res["consigli_bios"]) == 2
    assert len(res["anomalie"]) == 1
    assert "ASRock H170 Pro4 (BIOS P7.30)" in res["testo"]
    assert "NON disabilitare" in res["testo"]

    # Fallback controllato se powershell fallisce
    with patch("subprocess.run", side_effect=OSError("timeout")), \
         patch.object(hp, "stato_porte_inutilizzate_rapido", return_value={"sicuri_attivi": [], "disabilitati_gestiti": [], "totale_attivi": 0}):
        err_res = hp.scansiona_porte_inutilizzate(state_file=state_file)
    assert err_res["ok"] is False
    assert "non riuscita" in err_res["testo"].lower()


def test_disabilita_e_ripristina_admin_uac_e_dast(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")
    fake_scan = {
        "ok": True,
        "sicuri_attivi": [
            {"instance_id": r"ACPI\PNP0501\0", "nome": "COM1", "categoria": "Porta seriale COM"},
            {"instance_id": r"ROOT\KDNIC\0000", "nome": "Kernel Debug NIC", "categoria": "Kernel Debug NIC"},
        ],
        "opzionali_attivi": [
            {"instance_id": r"HDAUDIO\FUNC_01&VEN_10DE&DEV_009E\5&265B&0&0001", "nome": "NVIDIA HD Audio", "categoria": "Audio HDMI/DP GPU"},
        ],
        "disabilitati_gestiti": [],
    }

    # DAST: rifiuta metacaratteri shell e device critici (GPU, NVMe) fuori allowlist
    msg_inj = hp.disabilita_porte_inutilizzate(
        instance_ids=[r"ACPI\PNP0501\0; whoami", r"PCI\VEN_10DE&DEV_2484\RTX3070"],
        state_file=state_file,
        scan_fn=lambda: fake_scan,
    )
    assert "non in allowlist sicura o non valido" in msg_inj.lower()

    # Admin (zero UAC) disabilita i target sicuri con pnputil.exe diretto + salva snapshot + ripristina
    calls: list[list[str]] = []

    def _fake_admin_run(cmd, **_kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="OK", stderr="")

    with patch.object(hp.state_store, "e_amministratore", return_value=True), \
         patch("subprocess.run", side_effect=_fake_admin_run):
        msg_dis = hp.disabilita_porte_inutilizzate(
            state_file=state_file,
            scan_fn=lambda: fake_scan,
        )
    assert "admin, zero uac" in msg_dis.lower()
    assert ["pnputil.exe", "/disable-device", r"ACPI\PNP0501\0"] in calls
    assert ["pnputil.exe", "/disable-device", r"ROOT\KDNIC\0000"] in calls

    saved = json.loads((tmp_path / "gaming_state.json").read_text(encoding="utf-8"))
    assert len(saved["ports_disabled_snapshot"]) == 2

    with patch.object(hp.state_store, "e_amministratore", return_value=True), \
         patch("subprocess.run", side_effect=_fake_admin_run):
        msg_en = hp.ripristina_porte_inutilizzate(state_file=state_file)
    assert "ripristinate 2" in msg_en.lower()
    assert ["pnputil.exe", "/enable-device", r"ACPI\PNP0501\0"] in calls
    saved_after = json.loads((tmp_path / "gaming_state.json").read_text(encoding="utf-8"))
    assert "ports_disabled_snapshot" not in saved_after

    # Utente Standard (1 UAC batch base64) e UAC annullato
    uac_calls: list[tuple] = []

    def _fake_uac_ok(exe, args, param):
        uac_calls.append((exe, args, param))
        return True, True, ""

    msg_uac = hp.disabilita_porte_inutilizzate(
        state_file=state_file,
        scan_fn=lambda: fake_scan,
        exec_elevated_fn=_fake_uac_ok,
    )
    assert "1 uac" in msg_uac.lower()
    encoded = uac_calls[0][1][uac_calls[0][1].index("-EncodedCommand") + 1]
    decoded = base64.b64decode(encoded).decode("utf-16-le")
    assert "/disable-device 'ACPI\\PNP0501\\0'" in decoded
    assert "/disable-device 'ROOT\\KDNIC\\0000'" in decoded

    msg_cancel = hp.ripristina_porte_inutilizzate(
        state_file=state_file,
        exec_elevated_fn=lambda *_a: (False, True, "annullato"),
    )
    assert "annullato" in msg_cancel.lower()


def test_scanner_universale_amd_intel_laptop_e_pure_nvme(tmp_path):
    state_file = str(tmp_path / "gaming_state.json")

    # 1. Scheda AMD MSI B550 + pure-NVMe (0 dischi SATA) + Intel Display Audio + Realtek laptop + problem numeric "28"
    amd_payload = {
        "board": {"Manufacturer": "Micro-Star International Co., Ltd.", "Product": "MAG B550 TOMAHAWK", "BIOS": "A.90"},
        "devices": [
            {"Class": "Ports", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "Serial Port (COM2)", "InstanceId": r"ACPI\PNP0500\0"},
            {"Class": "System", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "Standard floppy disk controller", "InstanceId": r"ACPI\PNP0700\0"},
            {"Class": "MEDIA", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "Realtek(R) Audio", "InstanceId": r"INTELAUDIO\FUNC_01&VEN_10EC&DEV_0256\4&1234"},
            {"Class": "MEDIA", "Status": "OK", "Problem": "CM_PROB_NONE", "FriendlyName": "Intel(R) Display Audio", "InstanceId": r"HDAUDIO\FUNC_01&VEN_8086&DEV_280B\4&1234"},
            {"Class": "System", "Status": "Error", "Problem": "28", "FriendlyName": "AMD PSP 11.0 Device", "InstanceId": r"PCI\VEN_1022&DEV_1486\4&999"},
        ],
        "pcie_empty": [
            {"FriendlyName": "AMD PCI-to-PCI Bridge", "InstanceId": r"PCI\VEN_1022&DEV_1483\3&1158&0&09"},
        ],
        "sata_controllers": [
            {"FriendlyName": "Standard SATA AHCI Controller", "InstanceId": r"PCI\VEN_1022&DEV_43EB\4&555"},
        ],
        "sata_disks": [
            {"Model": "WD Black SN850X 2TB", "PNPDeviceID": r"SCSI\DISK&VEN_NVME&PROD_WDS200T\5&111", "InterfaceType": "SCSI"},
        ],
    }

    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(amd_payload), stderr="")):
        res_amd = hp.scansiona_porte_inutilizzate(state_file=state_file)

    assert res_amd["ok"] is True
    sicuri_ids = {d["instance_id"] for d in res_amd["sicuri_attivi"]}
    opz_ids = {d["instance_id"] for d in res_amd["opzionali_attivi"]}
    assert sicuri_ids == {r"ACPI\PNP0500\0", r"ACPI\PNP0700\0"}
    # Intel Display Audio e' opzionale grazie alla presenza di Realtek, ma Realtek NON va toccato
    assert opz_ids == {r"HDAUDIO\FUNC_01&VEN_8086&DEV_280B\4&1234"}
    assert r"INTELAUDIO\FUNC_01&VEN_10EC&DEV_0256\4&1234" not in (sicuri_ids | opz_ids)
    assert any("0 dischi sata collegati" in c.lower() for c in res_amd["consigli_bios"])
    assert any("1022" in c for c in res_amd["consigli_bios"])
    assert res_amd["anomalie"][0]["problema"] == "CM_PROB_FAILED_INSTALL"

    # 2. Senza altro dispositivo audio attivo, nemmeno l'audio HDMI GPU va proposto tra gli opzionali
    solo_hdmi = {
        "board": {"Manufacturer": "ASUS", "Product": "PRIME Z790-P", "BIOS": "1601"},
        "devices": [
            {"Class": "MEDIA", "Status": "OK", "Problem": "0", "FriendlyName": "NVIDIA High Definition Audio", "InstanceId": r"HDAUDIO\FUNC_01&VEN_10DE&DEV_009E\5&265B&0&0001"},
        ],
        "pcie_empty": [],
        "sata_controllers": [],
        "sata_disks": [],
    }
    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(solo_hdmi), stderr="")):
        res_hdmi = hp.scansiona_porte_inutilizzate(state_file=state_file)
    assert res_hdmi["opzionali_attivi"] == []

