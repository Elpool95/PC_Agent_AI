# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Ottimizzazioni avanzate Windows Gaming (MMCSS Tasks\\Games, CPU Core Parking, GameDVR, MPO, MSI Mode)."""

import base64
import ctypes
from ctypes import wintypes
import gc
import os
import re
import subprocess
import time
import uuid
import winreg
import psutil

from config.settings import (
    GAMING_STATE_FILE,
    GAMING_THROTTLE_PROCESSES,
    KNOWN_GAME_PROCESSES,
    NO_WINDOW,
    PROTECTED_PROCESSES,
    SAFE_TO_CLOSE,
)
from modules import state_store

_MMCSS_PROFILE_SUBKEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
_MMCSS_GAMES_SUBKEY = rf"{_MMCSS_PROFILE_SUBKEY}\Tasks\Games"
_PRIORITY_CONTROL_SUBKEY = r"SYSTEM\CurrentControlSet\Control\PriorityControl"
_POWER_THROTTLING_SUBKEY = r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling"
_WIN32_PRIO_GAMING = 0x26
_GAME_CONFIG_STORE_SUBKEY = r"System\GameConfigStore"
_GAMEDVR_SUBKEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\GameDVR"
_DWM_SUBKEY = r"SOFTWARE\Microsoft\Windows\Dwm"
_PCI_ENUM_SUBKEY = r"SYSTEM\CurrentControlSet\Enum\PCI"
_PCI_MSI_PATH_RE = re.compile(
    r"^SYSTEM\\CurrentControlSet\\Enum\\PCI\\[A-Za-z0-9&_\-{}]+\\"
    r"[A-Za-z0-9&_\-{}]+\\Device Parameters\\Interrupt Management\\"
    r"MessageSignaledInterruptProperties$"
)
_MSI_SNAPSHOT_KEY = "msi_mode_snapshot"
_EXPLORER_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer"
_EXPLORER_ADV_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
_DEFENDER_SCAN_SUBKEY = r"SOFTWARE\Microsoft\Windows Defender\Scan"
_BG_APPS_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications"
_SEARCH_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Search"
_SEARCH_SETTINGS_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\SearchSettings"
_EXPLORER_POL_SUBKEY = r"Software\Policies\Microsoft\Windows\Explorer"
_DSH_POL_SUBKEY = r"SOFTWARE\Policies\Microsoft\Dsh"
_EDGE_POL_SUBKEY = r"SOFTWARE\Policies\Microsoft\Edge"
_CHROME_POL_SUBKEY = r"SOFTWARE\Policies\Google\Chrome"
_GAMEBAR_SUBKEY = r"Software\Microsoft\GameBar"
_DX_USER_GPU_SUBKEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
_BLOAT_RAM_PROCS = frozenset({"widgets.exe", "widgetservice.exe", "phoneexperiencehost.exe"})
_UWP_BG_DISABLE_ALLOWLIST = (
    "Microsoft.YourPhone_8wekyb3d8bbwe",
    "MicrosoftWindows.CrossDevice_cw5n1h2txyewy",
    "MicrosoftWindows.Client.WebExperience_cw5n1h2txyewy",
    "Microsoft.WidgetsPlatformRuntime_8wekyb3d8bbwe",
    "Microsoft.BingNews_8wekyb3d8bbwe",
    "Microsoft.BingWeather_8wekyb3d8bbwe",
    "Microsoft.BingSearch_8wekyb3d8bbwe",
    "Microsoft.Edge.GameAssist_8wekyb3d8bbwe",
    "Microsoft.GetHelp_8wekyb3d8bbwe",
    "Microsoft.Getstarted_8wekyb3d8bbwe",
    "Microsoft.WindowsFeedbackHub_8wekyb3d8bbwe",
    "Microsoft.Windows.DevHome_8wekyb3d8bbwe",
    "Microsoft.PowerAutomateDesktop_8wekyb3d8bbwe",
    "Clipchamp.Clipchamp_yxz26nhyzhsrt",
    "Microsoft.MicrosoftSolitaireCollection_8wekyb3d8bbwe",
    "Microsoft.People_8wekyb3d8bbwe",
    "Microsoft.Windows.PeopleExperienceHost_cw5n1h2txyewy",
    "MicrosoftCorporationII.MicrosoftFamily_8wekyb3d8bbwe",
    "Microsoft.WindowsMaps_8wekyb3d8bbwe",
    "Microsoft.XboxGameOverlay_8wekyb3d8bbwe",
    "Microsoft.XboxGamingOverlay_8wekyb3d8bbwe",
    "Microsoft.XboxSpeechToTextOverlay_8wekyb3d8bbwe",
)
_WORKING_SET_SKIP_PROCS = frozenset({
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "msmpeng.exe", "audiodg.exe", "memory compression",
})
_WORKING_SET_TRIMMABLE_APP = frozenset({"discord.exe", "steamwebhelper.exe"}) | frozenset(
    p for p in GAMING_THROTTLE_PROCESSES if "riot" not in p and "vgc" not in p and "vgtray" not in p
)


def _carica_stato_file(path: str | None = None) -> dict:
    return state_store.carica_json_file(path or GAMING_STATE_FILE)


def _salva_stato_file(stato: dict, path: str | None = None) -> None:
    state_store.salva_json_file(path or GAMING_STATE_FILE, stato)


def _imposta_firme_ctypes(fn, argtypes: list, restype) -> None:
    """Imposta argtypes/restype solo su puntatori ctypes reali (mai sui MagicMock nei test) per sicurezza 64-bit."""
    if type(fn).__module__ == "ctypes":
        fn.argtypes = argtypes
        fn.restype = restype


def _leggi_reg_valore(hive, subkey: str, nome: str):
    """Legge un valore dal Registro Windows restituendo None se assente o inaccessibile."""
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, nome)
            return val
    except OSError:
        return None


class _Win32GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, guid_str: str) -> "_Win32GUID":
        u = uuid.UUID(guid_str)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


_GUID_SUB_PROCESSOR = _Win32GUID.from_str("54533251-82be-4824-96c1-47b60b740d00")
_GUID_CPMINCORES = _Win32GUID.from_str("0cc5b647-c1df-4637-891a-dec35c318583")
_GUID_PROCTHROTTLEMAX = _Win32GUID.from_str("bc5038f7-23e0-4960-96da-33abaf5935ec")


def _leggi_power_ac_index_win32(setting_guid: _Win32GUID) -> int | None:
    """Legge un indice di impostazione alimentazione AC via powrprof.dll (zero subprocess)."""
    if os.name != "nt":
        return None
    p_scheme = ctypes.POINTER(_Win32GUID)()
    try:
        powrprof = ctypes.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(powrprof.PowerGetActiveScheme, [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_Win32GUID))], wintypes.DWORD)
        _imposta_firme_ctypes(
            powrprof.PowerReadACValueIndex,
            [ctypes.c_void_p, ctypes.POINTER(_Win32GUID), ctypes.POINTER(_Win32GUID), ctypes.POINTER(_Win32GUID), ctypes.POINTER(ctypes.c_uint32)],
            wintypes.DWORD,
        )
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(p_scheme)) != 0 or not p_scheme:
            return None
        val = ctypes.c_uint32(0)
        rc = powrprof.PowerReadACValueIndex(
            None,
            p_scheme,
            ctypes.byref(_GUID_SUB_PROCESSOR),
            ctypes.byref(setting_guid),
            ctypes.byref(val),
        )
        if rc == 0:
            return int(val.value)
    except Exception:
        return None
    finally:
        if p_scheme:
            try:
                k32 = ctypes.WinDLL("kernel32.dll")
                _imposta_firme_ctypes(k32.LocalFree, [ctypes.c_void_p], ctypes.c_void_p)
                k32.LocalFree(p_scheme)
            except Exception:
                pass
    return None


def _leggi_core_parking_ac_win32() -> int | None:
    """Legge CPMINCORES AC in-process via powrprof.dll (zero subprocess)."""
    return _leggi_power_ac_index_win32(_GUID_CPMINCORES)


def leggi_max_processor_state_ac_win32() -> int | None:
    """Legge PROCTHROTTLEMAX AC (0-100%) in-process via powrprof.dll per rilevare cap CPU/Turbo Boost."""
    return _leggi_power_ac_index_win32(_GUID_PROCTHROTTLEMAX)


def leggi_accelerazione_mouse_windows() -> bool | None:
    """Verifica se 'Aumenta precisione puntatore' (accelerazione mouse Windows) è attivo via SPI_GETMOUSE."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        _imposta_firme_ctypes(user32.SystemParametersInfoW, [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT], wintypes.BOOL)
        params = (ctypes.c_int * 3)()
        if user32.SystemParametersInfoW(0x0003, 0, ctypes.byref(params), 0):
            return bool(params[2] != 0)
    except Exception:
        pass
    return None


def imposta_accelerazione_mouse_windows(abilita: bool) -> tuple[bool, bool | None]:
    """Attiva o disattiva 'Aumenta precisione puntatore' via SPI_SETMOUSE; restituisce (ok, stato_precedente)."""
    if os.name != "nt":
        return False, None
    stato_prec = leggi_accelerazione_mouse_windows()
    try:
        user32 = ctypes.windll.user32
        _imposta_firme_ctypes(
            user32.SystemParametersInfoW,
            [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT],
            wintypes.BOOL,
        )
        valori = (6, 10, 1) if abilita else (0, 0, 0)
        params = (ctypes.c_int * 3)(*valori)
        # SPI_SETMOUSE = 0x0004, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE = 0x0003
        ok = bool(user32.SystemParametersInfoW(0x0004, 0, ctypes.byref(params), 0x0003))
        return ok, stato_prec
    except Exception:
        return False, stato_prec


def _leggi_core_parking_ac() -> int | None:
    """Legge la percentuale minima di core attivi AC (CPMINCORES: 100 = Core Parking OFF) via powrprof.dll con fallback powercfg."""
    # Usa powrprof.dll in-process a zero subprocess (rispettando eventuali mock di subprocess.check_output nei test)
    if getattr(subprocess.check_output, "__module__", "") == "subprocess":
        val_win32 = _leggi_core_parking_ac_win32()
        if val_win32 is not None:
            return val_win32
    try:
        out = subprocess.check_output(
            ["powercfg", "/qh", "SCHEME_CURRENT", "SUB_PROCESSOR", "CPMINCORES"],
            encoding="cp850",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=NO_WINDOW,
        )
        # Supporta sia Windows italiano ('Indice impostazione alimentazione CA corrente: 0x00000064')
        # sia Windows inglese ('Current AC Power Setting Index: 0x00000064')
        m = re.search(r"(?:CA|AC)[^:\r\n]*:\s*0x([0-9a-fA-F]+)", out, re.IGNORECASE)
        if m:
            return int(m.group(1), 16)
    except Exception:
        pass
    return None


def stato_mmcss_games_e_core_parking() -> dict:
    """Legge lo stato MMCSS Tasks\\Games (GPU Priority, Priority, Scheduling Category) e CPU Core Parking."""
    gpu_prio = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "GPU Priority")
    prio = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "Priority")
    sched = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "Scheduling Category")
    sfio = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "SFIO Priority")

    gpu_prio_int = int(gpu_prio) if isinstance(gpu_prio, int) else None
    prio_int = int(prio) if isinstance(prio, int) else None
    sched_str = str(sched).strip() if sched is not None else ""
    sfio_str = str(sfio).strip() if sfio is not None else ""

    mmcss_attivo = (
        gpu_prio_int == 8
        and prio_int == 6
        and sched_str.lower() == "high"
        and sfio_str.lower() == "high"
    )
    cp_ac = _leggi_core_parking_ac()
    core_parking_off = (cp_ac == 100) if cp_ac is not None else None

    return {
        "attivo": mmcss_attivo and (core_parking_off is not False),
        "mmcss_attivo": mmcss_attivo,
        "core_parking_off": core_parking_off,
        "cpmincores_ac": cp_ac,
        "gpu_priority": gpu_prio_int,
        "priority": prio_int,
        "scheduling_category": sched_str or "N/D",
        "sfio_priority": sfio_str or "N/D",
    }


def stato_gamedvr_e_mpo() -> dict:
    """Legge lo stato di GameDVR/Xbox Game Bar capture (HKCU) e MPO Multi-Plane Overlay (HKLM Dwm)."""
    dvr_en = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _GAME_CONFIG_STORE_SUBKEY, "GameDVR_Enabled")
    app_cap = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _GAMEDVR_SUBKEY, "AppCaptureEnabled")
    mpo_val = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DWM_SUBKEY, "OverlayTestMode")

    dvr_int = int(dvr_en) if isinstance(dvr_en, int) else None
    cap_int = int(app_cap) if isinstance(app_cap, int) else None
    mpo_int = int(mpo_val) if isinstance(mpo_val, int) else None

    gamedvr_off = (dvr_int == 0) and (cap_int in (0, None))
    mpo_disabilitato = mpo_int == 5

    return {
        "gamedvr_off": gamedvr_off,
        "gamedvr_enabled": dvr_int,
        "app_capture_enabled": cap_int,
        "mpo_disabilitato": mpo_disabilitato,
        "overlay_test_mode": mpo_int,
    }


def _pulizia_descrizione_pci(raw: str) -> str:
    """Estrae il nome leggibile da DeviceDesc Windows (es. '@oem12.inf,...;NVIDIA GeForce RTX 3070')."""
    s = str(raw or "").strip()
    if ";" in s:
        s = s.rsplit(";", 1)[-1].strip()
    return s or "Dispositivo PCI"


def stato_msi_mode_dispositivi() -> dict:
    """Verifica in sola lettura se GPU NVIDIA e schede di rete PCI usano MSI Mode (MSISupported=1)."""
    gpu_list: list[dict] = []
    nic_list: list[dict] = []

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _PCI_ENUM_SUBKEY, 0, winreg.KEY_READ) as pci_root:
            idx_dev = 0
            while True:
                try:
                    dev_id = winreg.EnumKey(pci_root, idx_dev)
                except OSError:
                    break
                idx_dev += 1
                dev_upper = dev_id.upper()
                try:
                    with winreg.OpenKey(pci_root, dev_id, 0, winreg.KEY_READ) as dev_key:
                        idx_inst = 0
                        while True:
                            try:
                                inst_id = winreg.EnumKey(dev_key, idx_inst)
                            except OSError:
                                break
                            idx_inst += 1
                            inst_path = f"{_PCI_ENUM_SUBKEY}\\{dev_id}\\{inst_id}"
                            cls = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "Class") or "").strip().lower()
                            cls_guid = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "ClassGUID") or "").strip().lower()
                            is_display = cls == "display" or cls_guid == "{4d36e968-e325-11ce-bfc1-08002be10318}"
                            is_net = cls == "net" or cls_guid == "{4d36e972-e325-11ce-bfc1-08002be10318}"
                            if not (is_display or is_net):
                                continue
                            nome_raw = (
                                _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "FriendlyName")
                                or _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "DeviceDesc")
                                or dev_id
                            )
                            nome = _pulizia_descrizione_pci(str(nome_raw))
                            msi_path = (
                                f"{inst_path}\\Device Parameters\\Interrupt Management\\"
                                "MessageSignaledInterruptProperties"
                            )
                            msi_val = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, msi_path, "MSISupported")
                            entry = {
                                "nome": nome,
                                "msi_attivo": msi_val == 1,
                                "msi_valore": int(msi_val) if isinstance(msi_val, int) else 0,
                                "pci_id": dev_id,
                                "reg_path": msi_path,
                            }
                            if is_display and ("VEN_10DE" in dev_upper or "nvidia" in nome.lower()):
                                gpu_list.append(entry)
                            elif is_net and "virtual" not in nome.lower() and "wan miniport" not in nome.lower():
                                nic_list.append(entry)
                except OSError:
                    continue
    except OSError:
        pass

    tutti_dispositivi = gpu_list + nic_list
    tutti_ok = bool(tutti_dispositivi) and all(d["msi_attivo"] for d in tutti_dispositivi)
    parti = []
    if gpu_list:
        g_ok = sum(1 for d in gpu_list if d["msi_attivo"])
        parti.append(f"GPU MSI: {g_ok}/{len(gpu_list)}")
    if nic_list:
        n_ok = sum(1 for d in nic_list if d["msi_attivo"])
        parti.append(f"NIC MSI: {n_ok}/{len(nic_list)}")

    return {
        "gpu": gpu_list,
        "nic": nic_list,
        "tutti_ottimizzati": tutti_ok,
        "riepilogo": " | ".join(parti) if parti else "Nessun dispositivo PCI GPU/NIC rilevato",
    }


def _seleziona_target_msi(info_msi: dict, target: str) -> list[dict]:
    if target == "gpu":
        return list(info_msi.get("gpu") or [])
    if target == "nic":
        return list(info_msi.get("nic") or [])
    return list(info_msi.get("gpu") or []) + list(info_msi.get("nic") or [])


def attiva_msi_mode_dispositivi(
    target: str = "tutti",
    state_file: str | None = None,
    msi_info_fn=None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Abilita MSI Mode (MSISupported=1) su GPU NVIDIA e/o NIC PCI con snapshot reversibile."""
    tgt = str(target or "tutti").strip().lower()
    if tgt not in ("tutti", "gpu", "nic"):
        return f"Target MSI Mode non valido: '{target}'. Usa 'tutti', 'gpu' o 'nic'."

    info_msi = (msi_info_fn or stato_msi_mode_dispositivi)()
    candidati = _seleziona_target_msi(info_msi, tgt)
    if not candidati:
        return "Nessun dispositivo PCI GPU/NIC compatibile rilevato."

    da_abilitare = [
        d for d in candidati
        if not d.get("msi_attivo") and _PCI_MSI_PATH_RE.fullmatch(str(d.get("reg_path") or ""))
    ]
    if not da_abilitare:
        return "MSI Mode è già attivo su tutti i dispositivi selezionati ●."

    comandi = [
        f"reg.exe add 'HKLM\\{d['reg_path']}' /v MSISupported /t REG_DWORD /d 1 /f | Out-Null"
        for d in da_abilitare
    ]
    b64 = base64.b64encode("; ".join(comandi).encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
    param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"
    try:
        if esegui_elevato_fn is not None:
            ok, usato_uac, dettaglio = esegui_elevato_fn("powershell.exe", args, param_uac, timeout=30)
        else:
            ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                "powershell.exe", args, param_uac, timeout=30, is_admin_fn=is_admin_fn
            )
    except OSError as exc:
        return f"Errore attivazione MSI Mode: {exc}"

    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Attivazione MSI Mode annullata nella finestra UAC."
        return f"Errore durante l'attivazione MSI Mode: {dettaglio or 'comando fallito'}"

    target_file = state_file or GAMING_STATE_FILE
    with state_store.transazione_json(target_file):
        stato = state_store.carica_json_file(target_file)
        snap = stato.get(_MSI_SNAPSHOT_KEY)
        if not isinstance(snap, list):
            snap = []
        esistenti = {str(s.get("reg_path") or "") for s in snap if isinstance(s, dict)}
        for d in da_abilitare:
            if d["reg_path"] not in esistenti:
                snap.append({
                    "nome": d.get("nome", "Dispositivo PCI"),
                    "reg_path": d["reg_path"],
                    "valore_originale": int(d.get("msi_valore", 0)),
                })
        stato[_MSI_SNAPSHOT_KEY] = snap
        state_store.salva_json_file(target_file, stato)

    nomi = ", ".join(d["nome"] for d in da_abilitare)
    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    return (
        f"MSI Mode abilitato su {nomi} ({tag}) ●. "
        "Riavvia il PC per rendere effettiva la modifica sui driver PCI."
    )


def ripristina_msi_mode_dispositivi(
    state_file: str | None = None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Ripristina i valori MSISupported originali salvati nello snapshot."""
    target_file = state_file or GAMING_STATE_FILE
    stato = state_store.carica_json_file(target_file)
    snap = stato.get(_MSI_SNAPSHOT_KEY)
    if not isinstance(snap, list) or not snap:
        return "Nessuna modifica MSI Mode salvata da ripristinare."

    voci_valide = [
        s for s in snap
        if isinstance(s, dict) and _PCI_MSI_PATH_RE.fullmatch(str(s.get("reg_path") or ""))
    ]
    if not voci_valide:
        return "Nessuna voce MSI Mode valida nello snapshot."

    comandi = []
    for item in voci_valide:
        val_orig = 1 if item.get("valore_originale") == 1 else 0
        comandi.append(
            f"reg.exe add 'HKLM\\{item['reg_path']}' /v MSISupported /t REG_DWORD /d {val_orig} /f | Out-Null"
        )
    b64 = base64.b64encode("; ".join(comandi).encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
    param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"
    try:
        if esegui_elevato_fn is not None:
            ok, usato_uac, dettaglio = esegui_elevato_fn("powershell.exe", args, param_uac, timeout=30)
        else:
            ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                "powershell.exe", args, param_uac, timeout=30, is_admin_fn=is_admin_fn
            )
    except OSError as exc:
        return f"Errore ripristino MSI Mode: {exc}"

    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Ripristino MSI Mode annullato nella finestra UAC."
        return f"Errore durante il ripristino MSI Mode: {dettaglio or 'comando fallito'}"

    with state_store.transazione_json(target_file):
        stato_agg = state_store.carica_json_file(target_file)
        stato_agg.pop(_MSI_SNAPSHOT_KEY, None)
        state_store.salva_json_file(target_file, stato_agg, rimuovi_se_vuoto=True)

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    return f"MSI Mode ripristinato su {len(voci_valide)} dispositivi ({tag}) ○. Riavvia il PC per applicare."


def stato_win_gaming_tuning(includi_msi: bool = True) -> dict:
    """Restituisce lo stato aggregato di MMCSS Tasks\\Games, CPU Core Parking, GameDVR, MPO e (opz.) MSI Mode."""
    mmcss = stato_mmcss_games_e_core_parking()
    dvr_mpo = stato_gamedvr_e_mpo()
    if includi_msi:
        msi = stato_msi_mode_dispositivi()
    else:
        msi = {"gpu": [], "nic": [], "tutti_ottimizzati": False, "riepilogo": ""}

    attivo = bool(mmcss["attivo"] and dvr_mpo["gamedvr_off"])
    parziale = bool(mmcss["mmcss_attivo"] or mmcss["core_parking_off"] or dvr_mpo["gamedvr_off"])

    return {
        "attivo": attivo,
        "parziale": parziale,
        "mmcss_attivo": mmcss["mmcss_attivo"],
        "core_parking_off": mmcss["core_parking_off"],
        "cpmincores_ac": mmcss["cpmincores_ac"],
        "gamedvr_off": dvr_mpo["gamedvr_off"],
        "mpo_disabilitato": dvr_mpo["mpo_disabilitato"],
        "msi_ottimizzato": msi["tutti_ottimizzati"],
        "msi_riepilogo": msi["riepilogo"],
        "dettaglio_mmcss": mmcss,
        "dettaglio_gamedvr_mpo": dvr_mpo,
        "dettaglio_msi": msi,
    }


def _imposta_gamedvr_hkcu(abilita: bool) -> None:
    """Scrive GameDVR_Enabled e AppCaptureEnabled in HKCU (nessun UAC richiesto)."""
    val = 1 if abilita else 0
    for subkey, nome in (
        (_GAME_CONFIG_STORE_SUBKEY, "GameDVR_Enabled"),
        (_GAMEDVR_SUBKEY, "AppCaptureEnabled"),
    ):
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, nome, 0, winreg.REG_DWORD, val)
        except OSError:
            pass


def _prepara_comandi_win_gaming(attiva: bool, disabilita_mpo: bool = False) -> tuple[list[str], dict]:
    """Costruisce i comandi PowerShell sicuri (solo apici singoli) per MMCSS Games, Core Parking e MPO."""
    stato = _carica_stato_file()
    comandi: list[str] = []

    if attiva:
        snap_esistente = stato.get("win_gaming_snapshot")
        if isinstance(snap_esistente, dict) and snap_esistente:
            snapshot = dict(snap_esistente)
        else:
            mm = stato_mmcss_games_e_core_parking()
            dm = stato_gamedvr_e_mpo()
            reg_snap = stato.get("reg_snapshot") if isinstance(stato.get("reg_snapshot"), dict) else {}
            orig_dvr = dm["gamedvr_enabled"]
            orig_app_cap = dm["app_capture_enabled"]
            snap_dvr = reg_snap.get(f"{_GAME_CONFIG_STORE_SUBKEY}|GameDVR_Enabled")
            if isinstance(snap_dvr, list) and len(snap_dvr) == 2:
                orig_dvr = snap_dvr[1] if snap_dvr[0] else None
            snap_cap = reg_snap.get(f"{_GAMEDVR_SUBKEY}|AppCaptureEnabled")
            if isinstance(snap_cap, list) and len(snap_cap) == 2:
                orig_app_cap = snap_cap[1] if snap_cap[0] else None
            snapshot = {
                "GPU Priority": mm["gpu_priority"],
                "Priority": mm["priority"],
                "Scheduling Category": mm["scheduling_category"],
                "SFIO Priority": mm["sfio_priority"],
                "cpmincores_ac": mm["cpmincores_ac"],
                "GameDVR_Enabled": orig_dvr,
                "AppCaptureEnabled": orig_app_cap,
                "OverlayTestMode": dm["overlay_test_mode"],
                "Win32PrioritySeparation": _leggi_reg_valore(
                    winreg.HKEY_LOCAL_MACHINE, _PRIORITY_CONTROL_SUBKEY, "Win32PrioritySeparation"
                ),
                "SystemResponsiveness": _leggi_reg_valore(
                    winreg.HKEY_LOCAL_MACHINE, _MMCSS_PROFILE_SUBKEY, "SystemResponsiveness"
                ),
                "PowerThrottlingOff": _leggi_reg_valore(
                    winreg.HKEY_LOCAL_MACHINE, _POWER_THROTTLING_SUBKEY, "PowerThrottlingOff"
                ),
            }

        comandi.extend([
            f"reg.exe add 'HKLM\\{_MMCSS_PROFILE_SUBKEY}' /v SystemResponsiveness /t REG_DWORD /d 10 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'GPU Priority' /t REG_DWORD /d 8 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v Priority /t REG_DWORD /d 6 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Scheduling Category' /t REG_SZ /d High /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'SFIO Priority' /t REG_SZ /d High /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Background Only' /t REG_SZ /d False /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Clock Rate' /t REG_DWORD /d 10000 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_PRIORITY_CONTROL_SUBKEY}' /v Win32PrioritySeparation /t REG_DWORD /d {_WIN32_PRIO_GAMING} /f | Out-Null",
            f"reg.exe add 'HKLM\\{_POWER_THROTTLING_SUBKEY}' /v PowerThrottlingOff /t REG_DWORD /d 1 /f | Out-Null",
            "powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR CPMINCORES 100 | Out-Null",
            "powercfg.exe /setactive SCHEME_CURRENT | Out-Null",
        ])
        if disabilita_mpo:
            comandi.append(
                f"reg.exe add 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /t REG_DWORD /d 5 /f | Out-Null"
            )
        return comandi, snapshot

    # Ripristino ai valori salvati (o default sicuri di Windows)
    snapshot = stato.get("win_gaming_snapshot") if isinstance(stato.get("win_gaming_snapshot"), dict) else {}
    orig_gpu = snapshot.get("GPU Priority")
    orig_gpu_val = int(orig_gpu) if isinstance(orig_gpu, int) and 0 <= orig_gpu <= 31 else 8
    orig_prio = snapshot.get("Priority")
    orig_prio_val = int(orig_prio) if isinstance(orig_prio, int) and 1 <= orig_prio <= 8 else 2
    orig_sched = str(snapshot.get("Scheduling Category") or "Medium").strip()
    if orig_sched not in ("Low", "Medium", "High"):
        orig_sched = "Medium"
    orig_sfio = str(snapshot.get("SFIO Priority") or "Normal").strip()
    if orig_sfio not in ("Idle", "Low", "Normal", "High"):
        orig_sfio = "Normal"
    orig_cp = snapshot.get("cpmincores_ac")
    orig_cp_val = int(orig_cp) if isinstance(orig_cp, int) and 0 <= orig_cp <= 100 else 5
    orig_w32 = snapshot.get("Win32PrioritySeparation")
    orig_w32_val = int(orig_w32) if isinstance(orig_w32, int) and 0 <= orig_w32 <= 255 else 2
    orig_resp = snapshot.get("SystemResponsiveness")
    orig_resp_val = int(orig_resp) if isinstance(orig_resp, int) and 0 <= orig_resp <= 100 else 20

    comandi.extend([
        f"reg.exe add 'HKLM\\{_MMCSS_PROFILE_SUBKEY}' /v SystemResponsiveness /t REG_DWORD /d {orig_resp_val} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'GPU Priority' /t REG_DWORD /d {orig_gpu_val} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v Priority /t REG_DWORD /d {orig_prio_val} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Scheduling Category' /t REG_SZ /d {orig_sched} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'SFIO Priority' /t REG_SZ /d {orig_sfio} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Background Only' /t REG_SZ /d True /f | Out-Null",
        f"reg.exe add 'HKLM\\{_PRIORITY_CONTROL_SUBKEY}' /v Win32PrioritySeparation /t REG_DWORD /d {orig_w32_val} /f | Out-Null",
        "powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR CPMINCORES {0} | Out-Null".format(orig_cp_val),
        "powercfg.exe /setactive SCHEME_CURRENT | Out-Null",
    ])
    orig_pt = snapshot.get("PowerThrottlingOff")
    if isinstance(orig_pt, int) and orig_pt in (0, 1):
        comandi.append(
            f"reg.exe add 'HKLM\\{_POWER_THROTTLING_SUBKEY}' /v PowerThrottlingOff /t REG_DWORD /d {orig_pt} /f | Out-Null"
        )
    else:
        comandi.append(
            f"reg.exe delete 'HKLM\\{_POWER_THROTTLING_SUBKEY}' /v PowerThrottlingOff /f 2>$null | Out-Null"
        )
    orig_mpo = snapshot.get("OverlayTestMode")
    if isinstance(orig_mpo, int) and 0 <= orig_mpo <= 10:
        comandi.append(
            f"reg.exe add 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /t REG_DWORD /d {orig_mpo} /f | Out-Null"
        )
    else:
        comandi.append(
            f"reg.exe delete 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /f 2>$null | Out-Null"
        )
    return comandi, snapshot


def _e_amministratore() -> bool:
    """Verifica se il processo corrente dispone di privilegi di Amministratore su Windows."""
    return state_store.e_amministratore()


def _esegui_ps_elevato(
    comandi: list[str],
    cwd: str | None = None,
    timeout: int = 30,
) -> tuple[bool, bool, str]:
    """Esegue comandi PowerShell elevati: diretto via subprocess (zero UAC) se Admin, altrimenti via UAC runas."""
    ps_cmd = "; ".join(comandi)
    parametri_uac = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    return state_store.esegui_comando_elevato(
        "powershell.exe",
        ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
        parametri_uac,
        cwd=cwd,
        timeout=timeout,
        is_admin_fn=_e_amministratore,
    )


def attiva_win_gaming_tuning(disabilita_mpo: bool = False) -> str:
    """Attiva MMCSS Tasks\\Games (GPU=8, Priority=6, High), CPU Core Parking OFF, GameDVR OFF (e opz. MPO OFF)."""
    comandi, snapshot = _prepara_comandi_win_gaming(attiva=True, disabilita_mpo=disabilita_mpo)
    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato(comandi)
        if ok:
            _imposta_gamedvr_hkcu(abilita=False)
            stato = _carica_stato_file()
            stato["win_gaming_snapshot"] = snapshot
            _salva_stato_file(stato)
            mpo_txt = " + MPO OFF (riavvio PC richiesto)" if disabilita_mpo else ""
            tag = "UAC confermato" if usato_uac else "Admin, zero UAC"
            return (
                f"Win Gaming Tuning attivato ({tag}): MMCSS Tasks\\Games (GPU=8, Priority=6, High), "
                f"Win32PrioritySeparation=0x26, CPU Core Parking OFF (100%) e GameDVR OFF{mpo_txt} ●."
            )
        if usato_uac:
            return "Attivazione Win Gaming Tuning annullata dall'utente nella finestra UAC ○."
        return f"Errore durante l'attivazione del Win Gaming Tuning: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante l'attivazione del Win Gaming Tuning: {exc}"


def ripristina_win_gaming_tuning() -> str:
    """Ripristina MMCSS Tasks\\Games, CPU Core Parking, GameDVR e MPO ai valori Windows originali."""
    comandi, snapshot = _prepara_comandi_win_gaming(attiva=False)
    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato(comandi)
        if ok:
            orig_dvr = snapshot.get("GameDVR_Enabled")
            _imposta_gamedvr_hkcu(abilita=(orig_dvr != 0))
            stato = _carica_stato_file()
            if "win_gaming_snapshot" in stato:
                stato.pop("win_gaming_snapshot", None)
                _salva_stato_file(stato)
            tag = "UAC confermato" if usato_uac else "Admin, zero UAC"
            return f"Win Gaming Tuning ripristinato ai valori Windows predefiniti ({tag}) ○."
        if usato_uac:
            return "Ripristino Win Gaming Tuning annullato dall'utente nella finestra UAC."
        return f"Errore durante il ripristino del Win Gaming Tuning: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante il ripristino del Win Gaming Tuning: {exc}"


def toggle_mpo_windows(disabilita: bool = True) -> str:
    """Disabilita (OverlayTestMode=5) o riabilita MPO (Multi-Plane Overlay) in HKLM\\Dwm (richiede riavvio)."""
    if disabilita:
        cmd = f"reg.exe add 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /t REG_DWORD /d 5 /f | Out-Null"
    else:
        cmd = f"reg.exe delete 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /f 2>$null | Out-Null"
    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato([cmd])
        if ok:
            tag = "" if usato_uac else " (Admin, zero UAC)"
            if disabilita:
                return f"MPO (Multi-Plane Overlay) disabilitato (OverlayTestMode=5){tag}. Riavvia Windows per applicare la modifica ●."
            return f"MPO (Multi-Plane Overlay) riabilitato ai valori predefiniti Windows{tag}. Riavvia Windows per applicare la modifica ○."
        if usato_uac:
            return "Modifica MPO annullata dall'utente nella finestra UAC."
        return f"Errore durante la modifica di MPO: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante la modifica di MPO: {exc}"


def _scrivi_hkcu_dword(subkey: str, nome: str, valore: int | None) -> None:
    """Scrive o elimina una chiave REG_DWORD in HKCU (zero UAC)."""
    try:
        if valore is None:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, nome)
        else:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, nome, 0, winreg.REG_DWORD, int(valore))
    except OSError:
        pass


_TASKBAR_DEV_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced\TaskbarDeveloperSettings"
_CLASSIC_CTX_SUBKEY = r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}\InprocServer32"


def stato_ram_windows_lite() -> dict:
    """Verifica lo stato del profilo RAM & Windows Lite (Widget OFF, App UWP BG OFF, Search/Bing Lite, Explorer Lite, Edge Preload OFF)."""
    taskbar_da = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _EXPLORER_ADV_SUBKEY, "TaskbarDa")
    bg_global = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _BG_APPS_SUBKEY, "GlobalUserDisabled")
    bg_search = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _SEARCH_SUBKEY, "BackgroundAppGlobalToggle")
    bing_search = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _SEARCH_SUBKEY, "BingSearchEnabled")
    cortana_consent = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _SEARCH_SUBKEY, "CortanaConsent")
    dyn_search = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _SEARCH_SETTINGS_SUBKEY, "IsDynamicSearchBoxEnabled")
    no_web_sugg = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _EXPLORER_POL_SUBKEY, "DisableSearchBoxSuggestions")
    sync_notif = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _EXPLORER_ADV_SUBKEY, "ShowSyncProviderNotifications")
    show_rec = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _EXPLORER_ADV_SUBKEY, "ShowRecommendations")
    show_freq = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _EXPLORER_SUBKEY, "ShowFrequent")
    show_recent = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _EXPLORER_SUBKEY, "ShowRecent")
    allow_news = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DSH_POL_SUBKEY, "AllowNewsAndInterests")
    edge_boost = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _EDGE_POL_SUBKEY, "StartupBoostEnabled")
    edge_bg = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _EDGE_POL_SUBKEY, "BackgroundModeEnabled")
    edge_sleep = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _EDGE_POL_SUBKEY, "SleepingTabsEnabled")
    chrome_mem = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _CHROME_POL_SUBKEY, "HighEfficiencyModeEnabled")
    chrome_bg = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _CHROME_POL_SUBKEY, "BackgroundModeEnabled")

    widgets_off = (taskbar_da == 0) or (allow_news == 0)
    bg_apps_off = (bg_global == 1) and (bg_search in (0, None))
    search_lite = (dyn_search == 0) or (no_web_sugg == 1) or (bing_search == 0)
    explorer_lite = (sync_notif == 0) and (show_rec in (0, None)) and (show_freq == 0) and (show_recent == 0)
    edge_preload_off = (edge_boost == 0) and (edge_bg == 0)
    browser_memory_saver = (edge_sleep == 1) and (chrome_mem == 1) and (chrome_bg == 0)

    attivo = widgets_off and bg_apps_off and search_lite
    parziale = widgets_off or bg_apps_off or search_lite or explorer_lite or edge_preload_off or browser_memory_saver

    return {
        "attivo": attivo,
        "parziale": parziale,
        "widgets_off": widgets_off,
        "bg_apps_off": bg_apps_off,
        "search_lite": search_lite,
        "bing_search_off": bing_search == 0,
        "explorer_lite": explorer_lite,
        "edge_preload_off": edge_preload_off,
        "browser_memory_saver": browser_memory_saver,
        "TaskbarDa": taskbar_da,
        "GlobalUserDisabled": bg_global,
        "BackgroundAppGlobalToggle": bg_search,
        "BingSearchEnabled": bing_search,
        "CortanaConsent": cortana_consent,
        "IsDynamicSearchBoxEnabled": dyn_search,
        "DisableSearchBoxSuggestions": no_web_sugg,
        "ShowSyncProviderNotifications": sync_notif,
        "ShowRecommendations": show_rec,
        "ShowFrequent": show_freq,
        "ShowRecent": show_recent,
        "AllowNewsAndInterests": allow_news,
        "StartupBoostEnabled": edge_boost,
        "BackgroundModeEnabled": edge_bg,
        "EdgeSleepingTabsEnabled": edge_sleep,
        "ChromeHighEfficiencyModeEnabled": chrome_mem,
        "ChromeBackgroundModeEnabled": chrome_bg,
    }


def _chiudi_bloat_ram_safe() -> int:
    """Chiude solo processi bloat noti (Widgets, WidgetService, PhoneExperienceHost) mai protetti."""
    chiusi = 0
    for proc in psutil.process_iter(["name"]):
        try:
            nome = (proc.info.get("name") or "").lower()
            if nome in _BLOAT_RAM_PROCS and nome not in PROTECTED_PROCESSES:
                proc.terminate()
                chiusi += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return chiusi


def attiva_ram_windows_lite(includi_policy_sistema: bool = True) -> str:
    """Attiva RAM & Windows Lite (Widget OFF, App UWP BG OFF, Search Lite, opz. Policy Dsh/Edge OFF con 1 UAC)."""
    stato_file = _carica_stato_file()
    snap_esistente = stato_file.get("ram_windows_lite_snapshot")
    if isinstance(snap_esistente, dict) and snap_esistente:
        snapshot = dict(snap_esistente)
    else:
        cur = stato_ram_windows_lite()
        snapshot = {
            k: cur.get(k) for k in (
                "TaskbarDa", "GlobalUserDisabled", "BackgroundAppGlobalToggle",
                "BingSearchEnabled", "CortanaConsent",
                "IsDynamicSearchBoxEnabled", "DisableSearchBoxSuggestions",
                "ShowSyncProviderNotifications", "ShowRecommendations",
                "ShowFrequent", "ShowRecent",
                "AllowNewsAndInterests", "StartupBoostEnabled", "BackgroundModeEnabled",
                "EdgeSleepingTabsEnabled", "ChromeHighEfficiencyModeEnabled", "ChromeBackgroundModeEnabled",
            )
        }

    # Livello 1: HKCU (istantaneo, zero UAC)
    _scrivi_hkcu_dword(_EXPLORER_ADV_SUBKEY, "TaskbarDa", 0)
    _scrivi_hkcu_dword(_BG_APPS_SUBKEY, "GlobalUserDisabled", 1)
    _scrivi_hkcu_dword(_SEARCH_SUBKEY, "BackgroundAppGlobalToggle", 0)
    _scrivi_hkcu_dword(_SEARCH_SUBKEY, "BingSearchEnabled", 0)
    _scrivi_hkcu_dword(_SEARCH_SUBKEY, "CortanaConsent", 0)
    _scrivi_hkcu_dword(_SEARCH_SETTINGS_SUBKEY, "IsDynamicSearchBoxEnabled", 0)
    _scrivi_hkcu_dword(_EXPLORER_POL_SUBKEY, "DisableSearchBoxSuggestions", 1)
    _scrivi_hkcu_dword(_EXPLORER_ADV_SUBKEY, "ShowSyncProviderNotifications", 0)
    _scrivi_hkcu_dword(_EXPLORER_ADV_SUBKEY, "ShowRecommendations", 0)
    _scrivi_hkcu_dword(_EXPLORER_SUBKEY, "ShowFrequent", 0)
    _scrivi_hkcu_dword(_EXPLORER_SUBKEY, "ShowRecent", 0)
    imposta_componenti_background_mai()
    chiusi = _chiudi_bloat_ram_safe()

    stato_file["ram_windows_lite_snapshot"] = snapshot
    _salva_stato_file(stato_file)

    if not includi_policy_sistema:
        return (
            f"RAM & Windows Lite (HKCU, zero UAC) attivato: Widget taskbar OFF, App UWP background OFF, "
            f"Search Highlights OFF (chiusi {chiusi} processi bloat) ●."
        )

    # Livello 2: Policy HKLM (blocco pre-caricamento Widget/WebView2 + Edge/Chrome Memory Saver & Background OFF)
    comandi = [
        f"reg.exe add 'HKLM\\{_DSH_POL_SUBKEY}' /v AllowNewsAndInterests /t REG_DWORD /d 0 /f | Out-Null",
        f"reg.exe add 'HKLM\\{_EDGE_POL_SUBKEY}' /v StartupBoostEnabled /t REG_DWORD /d 0 /f | Out-Null",
        f"reg.exe add 'HKLM\\{_EDGE_POL_SUBKEY}' /v BackgroundModeEnabled /t REG_DWORD /d 0 /f | Out-Null",
        f"reg.exe add 'HKLM\\{_EDGE_POL_SUBKEY}' /v SleepingTabsEnabled /t REG_DWORD /d 1 /f | Out-Null",
        f"reg.exe add 'HKLM\\{_CHROME_POL_SUBKEY}' /v HighEfficiencyModeEnabled /t REG_DWORD /d 1 /f | Out-Null",
        f"reg.exe add 'HKLM\\{_CHROME_POL_SUBKEY}' /v BackgroundModeEnabled /t REG_DWORD /d 0 /f | Out-Null",
    ]
    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato(comandi)
        if ok:
            tag = "1 UAC" if usato_uac else "Admin, zero UAC"
            return (
                f"RAM & Windows Lite attivato (HKCU + Policy HKLM con {tag}): Widget e pre-caricamento WebView2 OFF, "
                f"App UWP background OFF, Search Highlights OFF, Edge/Chrome Memory Saver ON (chiusi {chiusi} processi bloat) ●."
            )
        if usato_uac:
            return (
                "Livello 1 HKCU applicato (Widget taskbar OFF, App UWP BG OFF, Search Lite), "
                "ma Policy di sistema HKLM annullate nella finestra UAC ○."
            )
        return f"Livello 1 HKCU applicato, errore sulle Policy HKLM: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Livello 1 HKCU applicato, errore sulle Policy HKLM: {exc}"


def ripristina_ram_windows_lite() -> str:
    """Ripristina Widget, App UWP background, Search Highlights e Policy Dsh/Edge ai valori salvati o default Windows."""
    stato_file = _carica_stato_file()
    snap = stato_file.get("ram_windows_lite_snapshot")
    snapshot = snap if isinstance(snap, dict) else {}

    def _int_or(key: str, default: int | None) -> int | None:
        val = snapshot.get(key)
        return int(val) if isinstance(val, int) else default

    _scrivi_hkcu_dword(_EXPLORER_ADV_SUBKEY, "TaskbarDa", _int_or("TaskbarDa", 1))
    _scrivi_hkcu_dword(_BG_APPS_SUBKEY, "GlobalUserDisabled", _int_or("GlobalUserDisabled", 0))
    _scrivi_hkcu_dword(_SEARCH_SUBKEY, "BackgroundAppGlobalToggle", _int_or("BackgroundAppGlobalToggle", 1))
    _scrivi_hkcu_dword(_SEARCH_SUBKEY, "BingSearchEnabled", _int_or("BingSearchEnabled", None))
    _scrivi_hkcu_dword(_SEARCH_SUBKEY, "CortanaConsent", _int_or("CortanaConsent", None))
    _scrivi_hkcu_dword(_SEARCH_SETTINGS_SUBKEY, "IsDynamicSearchBoxEnabled", _int_or("IsDynamicSearchBoxEnabled", 1))
    _scrivi_hkcu_dword(_EXPLORER_POL_SUBKEY, "DisableSearchBoxSuggestions", _int_or("DisableSearchBoxSuggestions", None))
    _scrivi_hkcu_dword(_EXPLORER_ADV_SUBKEY, "ShowSyncProviderNotifications", _int_or("ShowSyncProviderNotifications", 1))
    _scrivi_hkcu_dword(_EXPLORER_ADV_SUBKEY, "ShowRecommendations", _int_or("ShowRecommendations", None))
    _scrivi_hkcu_dword(_EXPLORER_SUBKEY, "ShowFrequent", _int_or("ShowFrequent", 1))
    _scrivi_hkcu_dword(_EXPLORER_SUBKEY, "ShowRecent", _int_or("ShowRecent", 1))
    ripristina_componenti_background_uwp()

    comandi = []
    for subkey, reg_val, snap_key in (
        (_DSH_POL_SUBKEY, "AllowNewsAndInterests", "AllowNewsAndInterests"),
        (_EDGE_POL_SUBKEY, "StartupBoostEnabled", "StartupBoostEnabled"),
        (_EDGE_POL_SUBKEY, "BackgroundModeEnabled", "BackgroundModeEnabled"),
        (_EDGE_POL_SUBKEY, "SleepingTabsEnabled", "EdgeSleepingTabsEnabled"),
        (_CHROME_POL_SUBKEY, "HighEfficiencyModeEnabled", "ChromeHighEfficiencyModeEnabled"),
        (_CHROME_POL_SUBKEY, "BackgroundModeEnabled", "ChromeBackgroundModeEnabled"),
    ):
        prev = _int_or(snap_key, None)
        if prev is not None and 0 <= prev <= 1:
            comandi.append(f"reg.exe add 'HKLM\\{subkey}' /v {reg_val} /t REG_DWORD /d {prev} /f | Out-Null")
        else:
            comandi.append(f"reg.exe delete 'HKLM\\{subkey}' /v {reg_val} /f 2>$null | Out-Null")

    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato(comandi)
        if ok:
            if "ram_windows_lite_snapshot" in stato_file:
                stato_file.pop("ram_windows_lite_snapshot", None)
                _salva_stato_file(stato_file)
            tag = "" if usato_uac else " (Admin, zero UAC)"
            return f"RAM & Windows Lite ripristinato ai valori Windows predefiniti (HKCU + Policy HKLM){tag} ○."
        if usato_uac:
            return "Impostazioni HKCU ripristinate; rimozione Policy HKLM annullata nella finestra UAC."
        return f"Impostazioni HKCU ripristinate; errore sulle Policy HKLM: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Impostazioni HKCU ripristinate; errore sulle Policy HKLM: {exc}"


class _PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [
        ("Version", ctypes.c_uint32),
        ("ControlMask", ctypes.c_uint32),
        ("StateMask", ctypes.c_uint32),
    ]


def imposta_efficiency_mode_processo(pid: int, abilita: bool = True) -> bool:
    """Attiva o disattiva la Windows 11 Efficiency Mode (EcoQoS) su un processo utente via SetProcessInformation (zero UAC)."""
    if os.name != "nt" or not pid or int(pid) <= 4:
        return False
    PROCESS_SET_INFORMATION = 0x0200
    PROCESS_POWER_THROTTLING = 4
    PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
    PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
    try:
        kernel32 = ctypes.windll.kernel32
        _imposta_firme_ctypes(kernel32.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
        _imposta_firme_ctypes(kernel32.SetProcessInformation, [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL)
        _imposta_firme_ctypes(kernel32.CloseHandle, [wintypes.HANDLE], wintypes.BOOL)
        handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            state = _PROCESS_POWER_THROTTLING_STATE(
                Version=PROCESS_POWER_THROTTLING_CURRENT_VERSION,
                ControlMask=PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
                StateMask=PROCESS_POWER_THROTTLING_EXECUTION_SPEED if abilita else 0,
            )
            return bool(
                kernel32.SetProcessInformation(
                    handle,
                    PROCESS_POWER_THROTTLING,
                    ctypes.byref(state),
                    ctypes.sizeof(state),
                )
            )
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def imposta_ignore_timer_resolution_corrente(abilita: bool = True) -> bool:
    """Impedisce a Windows 11 (21H2+) di ignorare NtSetTimerResolution quando l'app è in System Tray."""
    if os.name != "nt":
        return False
    PROCESS_POWER_THROTTLING = 4
    PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
    PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4
    try:
        kernel32 = ctypes.windll.kernel32
        _imposta_firme_ctypes(kernel32.GetCurrentProcess, [], wintypes.HANDLE)
        _imposta_firme_ctypes(kernel32.SetProcessInformation, [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL)
        handle = kernel32.GetCurrentProcess()
        state = _PROCESS_POWER_THROTTLING_STATE(
            Version=PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            ControlMask=PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION,
            StateMask=0 if abilita else PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION,
        )
        return bool(
            kernel32.SetProcessInformation(
                handle,
                PROCESS_POWER_THROTTLING,
                ctypes.byref(state),
                ctypes.sizeof(state),
            )
        )
    except Exception:
        return False


def riduci_working_set_corrente() -> bool:
    """Esegue gc.collect() e comprime il Working Set RAM del processo corrente (PC Agent AI) quando minimizzato o in tray."""
    gc.collect()
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        _imposta_firme_ctypes(kernel32.GetCurrentProcess, [], wintypes.HANDLE)
        _imposta_firme_ctypes(psapi.EmptyWorkingSet, [wintypes.HANDLE], wintypes.BOOL)
        handle = kernel32.GetCurrentProcess()
        return bool(psapi.EmptyWorkingSet(handle))
    except Exception:
        return False


def _pid_finestra_attiva() -> int:
    """Restituisce il PID della finestra attualmente in primo piano (per non comprimere mai il gioco o l'app attiva)."""
    if os.name != "nt":
        return 0
    try:
        user32 = ctypes.windll.user32
        _imposta_firme_ctypes(user32.GetForegroundWindow, [], wintypes.HWND)
        _imposta_firme_ctypes(user32.GetWindowThreadProcessId, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0
        pid = ctypes.c_uint32(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def riduci_working_set_background(min_rss_mb: int = 25) -> dict:
    """Riduce il Working Set RAM (psapi.EmptyWorkingSet) dei processi background non protetti senza chiudere nessuna app."""
    if os.name != "nt":
        return {"processi_ottimizzati": 0, "mb_recuperati": 0.0, "messaggio": "Funzione disponibile solo su Windows."}

    min_bytes = max(1, int(min_rss_mb)) * 1024 * 1024
    my_pid = os.getpid()
    fg_pid = _pid_finestra_attiva()
    ottimizzati = 0
    bytes_recuperati = 0

    try:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        _imposta_firme_ctypes(kernel32.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
        _imposta_firme_ctypes(kernel32.CloseHandle, [wintypes.HANDLE], wintypes.BOOL)
        _imposta_firme_ctypes(psapi.EmptyWorkingSet, [wintypes.HANDLE], wintypes.BOOL)
    except Exception as exc:
        return {"processi_ottimizzati": 0, "mb_recuperati": 0.0, "messaggio": f"API Win32 non disponibili: {exc}"}

    PROCESS_SET_QUOTA = 0x0100
    PROCESS_QUERY_INFORMATION = 0x0400

    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            pid = proc.info.get("pid")
            nome = (proc.info.get("name") or "").lower()
            mem = proc.info.get("memory_info")
            if not pid or pid <= 4 or pid in (my_pid, fg_pid) or not mem or mem.rss < min_bytes:
                continue
            protetto = nome in PROTECTED_PROCESSES and nome not in _WORKING_SET_TRIMMABLE_APP
            if protetto or nome in _WORKING_SET_SKIP_PROCS or nome in KNOWN_GAME_PROCESSES or pid in _BOOSTED_GAME_PIDS:
                continue

            prima = mem.rss
            handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, int(pid))
            if not handle:
                continue
            try:
                if psapi.EmptyWorkingSet(handle):
                    ottimizzati += 1
                    try:
                        dopo = proc.memory_info().rss
                        if dopo < prima:
                            bytes_recuperati += (prima - dopo)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
            finally:
                kernel32.CloseHandle(handle)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    mb_rec = round(bytes_recuperati / (1024 * 1024), 1)
    return {
        "processi_ottimizzati": ottimizzati,
        "mb_recuperati": mb_rec,
        "messaggio": (
            f"Ottimizzazione Working Set RAM completata senza chiudere app: "
            f"{ottimizzati} processi background compressi (~{mb_rec} MB di RAM fisica liberati) ●."
        ),
    }


def _scrivi_hkcu_sz(subkey: str, nome: str, valore: str | None) -> None:
    """Scrive o elimina una chiave REG_SZ in HKCU (zero UAC)."""
    try:
        if valore is None:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, nome)
        else:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, nome, 0, winreg.REG_SZ, str(valore))
    except OSError:
        pass


def _aggiorna_dx_global_settings(raw: str | None, swap_upgrade: int) -> str:
    """Aggiorna SwapEffectUpgradeEnable nella stringa DirectXUserGlobalSettings preservando gli altri flag."""
    parti = [p.strip() for p in str(raw or "").split(";") if p.strip()]
    filtrate = [p for p in parti if not p.lower().startswith("swapeffectupgradeenable=")]
    filtrate.append(f"SwapEffectUpgradeEnable={1 if swap_upgrade else 0}")
    return ";".join(filtrate) + ";"


def stato_game_mode_windows() -> dict:
    """Legge lo stato di Windows Game Mode (AutoGameModeEnabled) e Windowed Game Optimizations (SwapEffectUpgradeEnable) in HKCU."""
    gm_raw = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _GAMEBAR_SUBKEY, "AutoGameModeEnabled")
    dx_raw = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _DX_USER_GPU_SUBKEY, "DirectXUserGlobalSettings")

    gm_int = int(gm_raw) if isinstance(gm_raw, int) else None
    # In Windows 11 Game Mode è attivo per default (1 o assente)
    game_mode_on = gm_int != 0
    dx_str = str(dx_raw or "")
    dx_tokens = {p.strip().lower() for p in dx_str.split(";") if p.strip()}
    windowed_opt_on = "swapeffectupgradeenable=1" in dx_tokens

    return {
        "attivo": game_mode_on and windowed_opt_on,
        "game_mode_on": game_mode_on,
        "windowed_opt_on": windowed_opt_on,
        "AutoGameModeEnabled": gm_int,
        "DirectXUserGlobalSettings": dx_raw if isinstance(dx_raw, str) else None,
    }


def attiva_game_mode_windows() -> str:
    """Attiva Windows Game Mode e Optimizations for Windowed Games in HKCU (zero UAC, 100% reversibile con snapshot)."""
    stato_file = _carica_stato_file()
    if not isinstance(stato_file.get("windows_game_mode_snapshot"), dict):
        cur = stato_game_mode_windows()
        stato_file["windows_game_mode_snapshot"] = {
            "AutoGameModeEnabled": cur["AutoGameModeEnabled"],
            "DirectXUserGlobalSettings": cur["DirectXUserGlobalSettings"],
        }
        _salva_stato_file(stato_file)

    cur_dx = stato_game_mode_windows()["DirectXUserGlobalSettings"]
    nuovo_dx = _aggiorna_dx_global_settings(cur_dx, swap_upgrade=1)
    _scrivi_hkcu_dword(_GAMEBAR_SUBKEY, "AutoGameModeEnabled", 1)
    _scrivi_hkcu_sz(_DX_USER_GPU_SUBKEY, "DirectXUserGlobalSettings", nuovo_dx)
    return (
        "Windows Game Mode + Optimizations for Windowed Games attivati (HKCU, zero UAC): "
        "AutoGameModeEnabled=1, SwapEffectUpgradeEnable=1 ●."
    )


def ripristina_game_mode_windows() -> str:
    """Ripristina Windows Game Mode e Optimizations for Windowed Games allo stato precedente salvato in gaming_state.json."""
    stato_file = _carica_stato_file()
    snap = stato_file.get("windows_game_mode_snapshot")
    snapshot = snap if isinstance(snap, dict) else {}

    orig_gm = snapshot.get("AutoGameModeEnabled")
    _scrivi_hkcu_dword(_GAMEBAR_SUBKEY, "AutoGameModeEnabled", int(orig_gm) if isinstance(orig_gm, int) else None)

    orig_dx = snapshot.get("DirectXUserGlobalSettings")
    _scrivi_hkcu_sz(_DX_USER_GPU_SUBKEY, "DirectXUserGlobalSettings", str(orig_dx) if isinstance(orig_dx, str) else None)

    if "windows_game_mode_snapshot" in stato_file:
        stato_file.pop("windows_game_mode_snapshot", None)
        _salva_stato_file(stato_file)
    return "Windows Game Mode e Windowed Game Optimizations ripristinati allo stato originale (zero UAC) ○."


def _elenca_subkeys_bg_apps_hkcu() -> set[str]:
    """Elenca i nomi dei pacchetti UWP presenti in HKCU\\...\\BackgroundAccessApplications."""
    presenti: set[str] = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _BG_APPS_SUBKEY, 0, winreg.KEY_READ) as root:
            idx = 0
            while True:
                try:
                    presenti.add(winreg.EnumKey(root, idx))
                    idx += 1
                except OSError:
                    break
    except OSError:
        pass
    return presenti


def stato_componenti_background_uwp() -> dict:
    """Verifica quali componenti UWP non essenziali (Phone Link, CrossDevice, Widget, Bing, ecc.) sono impostati su 'Mai' in HKCU."""
    presenti_reg = _elenca_subkeys_bg_apps_hkcu()
    presenti = [pkg for pkg in _UWP_BG_DISABLE_ALLOWLIST if pkg in presenti_reg]
    su_mai: list[str] = []
    attivi: list[str] = []
    for pkg in presenti:
        sub = f"{_BG_APPS_SUBKEY}\\{pkg}"
        dis = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, sub, "Disabled")
        dis_u = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, sub, "DisabledByUser")
        if dis == 1 and dis_u == 1:
            su_mai.append(pkg)
        else:
            attivi.append(pkg)
    return {
        "totale_presenti": len(presenti),
        "su_mai": su_mai,
        "attivi": attivi,
        "tutti_su_mai": bool(presenti) and not attivi,
    }


def imposta_componenti_background_mai() -> str:
    """Imposta su 'Mai' (Disabled=1, DisabledByUser=1 in HKCU, zero UAC) i componenti UWP non essenziali presenti, con snapshot reversibile."""
    presenti_reg = _elenca_subkeys_bg_apps_hkcu()
    target_pkgs = [pkg for pkg in _UWP_BG_DISABLE_ALLOWLIST if pkg in presenti_reg]
    if not target_pkgs:
        return "Nessun componente UWP non essenziale rilevato da disattivare in background."

    stato_file = _carica_stato_file()
    snap_esistente = stato_file.get("uwp_bg_components_snapshot")
    snap: dict = dict(snap_esistente) if isinstance(snap_esistente, dict) else {}

    modificati = 0
    for pkg in target_pkgs:
        sub = f"{_BG_APPS_SUBKEY}\\{pkg}"
        if pkg not in snap:
            cur_dis = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, sub, "Disabled")
            cur_dis_u = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, sub, "DisabledByUser")
            snap[pkg] = {
                "Disabled": int(cur_dis) if isinstance(cur_dis, int) else None,
                "DisabledByUser": int(cur_dis_u) if isinstance(cur_dis_u, int) else None,
            }
        _scrivi_hkcu_dword(sub, "Disabled", 1)
        _scrivi_hkcu_dword(sub, "DisabledByUser", 1)
        modificati += 1

    stato_file["uwp_bg_components_snapshot"] = snap
    _salva_stato_file(stato_file)
    chiusi = _chiudi_bloat_ram_safe()
    return (
        f"Componenti di sistema non essenziali impostati su 'Mai' in background (HKCU, zero UAC): "
        f"{modificati} componenti aggiornati (chiusi {chiusi} processi bloat) ●."
    )


def ripristina_componenti_background_uwp() -> str:
    """Ripristina le autorizzazioni background dei componenti UWP allo stato originale salvato in gaming_state.json (zero UAC)."""
    stato_file = _carica_stato_file()
    snap = stato_file.get("uwp_bg_components_snapshot")
    if not isinstance(snap, dict) or not snap:
        return "Nessuno snapshot di componenti background UWP da ripristinare."

    ripristinati = 0
    allow_set = set(_UWP_BG_DISABLE_ALLOWLIST)
    for pkg, orig in snap.items():
        if pkg not in allow_set or not isinstance(orig, dict):
            continue
        sub = f"{_BG_APPS_SUBKEY}\\{pkg}"
        orig_dis = orig.get("Disabled")
        orig_dis_u = orig.get("DisabledByUser")
        _scrivi_hkcu_dword(sub, "Disabled", int(orig_dis) if isinstance(orig_dis, int) else None)
        _scrivi_hkcu_dword(sub, "DisabledByUser", int(orig_dis_u) if isinstance(orig_dis_u, int) else None)
        ripristinati += 1

    stato_file.pop("uwp_bg_components_snapshot", None)
    _salva_stato_file(stato_file)
    return f"Autorizzazioni background ripristinate per {ripristinati} componenti UWP (zero UAC) ○."


def stato_defender_scan_tuning() -> dict:
    """Legge da HKLM (zero UAC, zero subprocess) i limiti di scansione Windows Defender (AvgCPULoadFactor, ScanOnlyIfIdle, LowCpuPriority)."""
    cpu_raw = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DEFENDER_SCAN_SUBKEY, "AvgCPULoadFactor")
    idle_raw = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DEFENDER_SCAN_SUBKEY, "ScanOnlyIfIdle")
    low_prio_raw = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DEFENDER_SCAN_SUBKEY, "LowCpuPriority")

    cpu_pct = int(cpu_raw) if isinstance(cpu_raw, int) else 50
    only_idle = (int(idle_raw) != 0) if isinstance(idle_raw, int) else True
    low_prio = (int(low_prio_raw) != 0) if isinstance(low_prio_raw, int) else False
    return {
        "attivo": cpu_pct <= 25 and only_idle,
        "scan_avg_cpu_load_factor": cpu_pct,
        "scan_only_if_idle": only_idle,
        "enable_low_cpu_priority": low_prio,
    }


def attiva_defender_scan_tuning(max_cpu_pct: int = 20) -> str:
    """Limita la CPU delle scansioni Windows Defender (10-50%, default 20%), attiva LowCpuPriority e forza scansioni solo in idle (1 UAC)."""
    try:
        pct = max(10, min(int(max_cpu_pct), 50))
    except (TypeError, ValueError):
        pct = 20

    stato_file = _carica_stato_file()
    if not isinstance(stato_file.get("defender_scan_snapshot"), dict):
        cur = stato_defender_scan_tuning()
        stato_file["defender_scan_snapshot"] = {
            "scan_avg_cpu_load_factor": cur["scan_avg_cpu_load_factor"],
            "scan_only_if_idle": cur["scan_only_if_idle"],
            "enable_low_cpu_priority": cur["enable_low_cpu_priority"],
        }

    cmd = f"Set-MpPreference -ScanAvgCPULoadFactor {pct} -ScanOnlyIfIdleEnabled $true -EnableLowCpuPriority $true"
    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato([cmd])
        if ok:
            _salva_stato_file(stato_file)
            tag = "1 UAC" if usato_uac else "Admin, zero UAC"
            return (
                f"Tuning sicuro Windows Defender attivato ({tag}): limite CPU scansioni {pct}%, "
                "priorità CPU bassa e scansioni solo a PC inattivo (protezione in tempo reale sempre attiva) ●."
            )
        if usato_uac:
            return "Ottimizzazione scansioni Windows Defender annullata nella finestra UAC ○."
        return f"Errore durante l'ottimizzazione di Windows Defender: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante l'ottimizzazione di Windows Defender: {exc}"


def ha_win_gaming_tuning_attivo() -> bool:
    """True se risulta salvato uno snapshot Win Gaming Tuning applicato da PC Agent AI."""
    stato = _carica_stato_file()
    return isinstance(stato.get("win_gaming_snapshot"), dict) and bool(stato["win_gaming_snapshot"])


def ha_defender_scan_tuning_attivo() -> bool:
    """True se risulta salvato uno snapshot di Defender Scan Tuning applicato da PC Agent AI."""
    stato = _carica_stato_file()
    return isinstance(stato.get("defender_scan_snapshot"), dict) and bool(stato["defender_scan_snapshot"])


_GAME_PATH_MARKERS = (
    "\\steamapps\\common\\",
    "\\steamlibrary\\",
    "\\epic games\\",
    "\\gog galaxy\\games\\",
    "\\xboxgames\\",
    "\\ea games\\",
    "\\ubisoft game launcher\\games\\",
    "\\ubisoft\\",
    "\\riot games\\",
    "\\battle.net\\",
    "\\games\\",
)
_ANTICHEAT_SUBSTRINGS = (
    "vgc", "vgtray", "riotclient", "easyanticheat", "battleye", "beservice",
    "faceit", "punkbuster", "anticheat",
)
_GAME_EXCLUDE_SUBSTRINGS = (
    *_ANTICHEAT_SUBSTRINGS,
    "crashhandler", "crashreport",
    "webhelper", "launcher", "updater", "redist", "setup", "install",
    "unins", "overlay", "steamservice",
)
_FG_GAME_NON_GAMES = frozenset({
    "code.exe", "devenv.exe", "pycharm64.exe", "antigravity.exe",
    "windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe",
    "python.exe", "pythonw.exe", "taskmgr.exe", "mmc.exe",
    *SAFE_TO_CLOSE,
    *GAMING_THROTTLE_PROCESSES,
})
_BOOSTED_GAME_PIDS: dict[int, str] = {}
_DYNAMIC_THROTTLED_PIDS: dict[int, int] = {}
_FG_MIN_RSS_BYTES = 400 * 1024 * 1024


def _finestra_foreground_fullscreen_pid() -> int:
    """Restituisce il PID in primo piano se occupa >= 90% dello schermo primario, altrimenti 0."""
    if os.name != "nt":
        return 0
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return 0
        scr_w = int(user32.GetSystemMetrics(0) or 0)
        scr_h = int(user32.GetSystemMetrics(1) or 0)
        if scr_w <= 0 or scr_h <= 0:
            return 0
        win_w = rect.right - rect.left
        win_h = rect.bottom - rect.top
        if win_w < int(scr_w * 0.9) or win_h < int(scr_h * 0.9):
            return 0
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def cattura_snapshot_processi() -> list:
    """Esegue un'unica iterazione psutil per rilevare giochi e processi background nello stesso ciclo."""
    return list(psutil.process_iter(["pid", "name", "exe", "cpu_percent", "memory_info"]))


def rileva_processi_gioco_attivi(processi_snapshot: list | None = None) -> list[dict]:
    """Rileva processi di gioco attivi (lista nota, cartelle store o finestra fullscreen pesante) escludendo anti-cheat e helper."""
    trovati: list[dict] = []
    my_pid = os.getpid()
    fg_fs_pid = _finestra_foreground_fullscreen_pid()
    esclusi = PROTECTED_PROCESSES | _WORKING_SET_SKIP_PROCS
    iter_procs = (
        processi_snapshot
        if processi_snapshot is not None
        else psutil.process_iter(["pid", "name", "exe", "memory_info"])
    )
    for proc in iter_procs:
        try:
            pid = proc.info.get("pid")
            nome = (proc.info.get("name") or "").strip()
            exe = (proc.info.get("exe") or "").strip()
            if not isinstance(pid, int) or pid <= 4 or pid == my_pid or not nome:
                continue
            nl = nome.lower()
            if nl in esclusi or any(sub in nl for sub in _GAME_EXCLUDE_SUBSTRINGS):
                continue
            exe_low = exe.lower()
            mem = proc.info.get("memory_info")
            rss = getattr(mem, "rss", 0) if mem else 0
            is_known = nl in KNOWN_GAME_PROCESSES or (exe_low and any(m in exe_low for m in _GAME_PATH_MARKERS))
            is_fg_game = bool(fg_fs_pid and pid == fg_fs_pid and nl not in _FG_GAME_NON_GAMES and rss >= _FG_MIN_RSS_BYTES)
            if is_known or is_fg_game:
                trovati.append({"pid": int(pid), "name": nome, "exe": exe})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return trovati


def _imposta_ionice_sicuro(proc, level) -> None:
    """Imposta la priorità I/O di un processo psutil ignorando errori se non supportato."""
    if level is None:
        return
    try:
        proc.ionice(level)
    except Exception:
        pass


def applica_boost_processi_gioco(attiva: bool = True, processi_snapshot: list | None = None) -> dict:
    """Imposta priorità CPU HIGH + I/O HIGH + EcoQoS OFF ai giochi attivi (o ripristina a NORMAL in Balance)."""
    if os.name != "nt":
        return {"nuovi": [], "attivi": [], "ripristinati": 0, "messaggio": ""}

    if attiva:
        giochi = (
            rileva_processi_gioco_attivi(processi_snapshot=processi_snapshot)
            if processi_snapshot is not None
            else rileva_processi_gioco_attivi()
        )
        pid_vivi = {g["pid"] for g in giochi}
        for stale_pid in list(_BOOSTED_GAME_PIDS):
            if stale_pid not in pid_vivi and not psutil.pid_exists(stale_pid):
                _BOOSTED_GAME_PIDS.pop(stale_pid, None)

        nuovi: list[str] = []
        attivi: list[str] = []
        io_high = getattr(psutil, "IOPRIO_HIGH", None)
        for g in giochi:
            pid = g["pid"]
            nome = g["name"]
            attivi.append(nome)
            if pid in _BOOSTED_GAME_PIDS:
                continue
            try:
                proc = psutil.Process(pid)
                proc.nice(psutil.HIGH_PRIORITY_CLASS)
                _imposta_ionice_sicuro(proc, io_high)
                imposta_efficiency_mode_processo(pid, abilita=False)
                _BOOSTED_GAME_PIDS[pid] = nome
                nuovi.append(nome)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue

        msg = (
            f"Auto-Game Boost attivo (CPU HIGH + I/O HIGH + EcoQoS OFF): {', '.join(sorted(set(nuovi)))} ●."
            if nuovi
            else ""
        )
        return {"nuovi": nuovi, "attivi": attivi, "ripristinati": 0, "messaggio": msg}

    ripristinati = 0
    io_norm = getattr(psutil, "IOPRIO_NORMAL", None)
    for pid in list(_BOOSTED_GAME_PIDS):
        try:
            proc = psutil.Process(pid)
            proc.nice(psutil.NORMAL_PRIORITY_CLASS)
            _imposta_ionice_sicuro(proc, io_norm)
            ripristinati += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    _BOOSTED_GAME_PIDS.clear()
    msg = f"Auto-Game Boost ripristinato su {ripristinati} processi gioco ○." if ripristinati else ""
    return {"nuovi": [], "attivi": [], "ripristinati": ripristinati, "messaggio": msg}


def _ripristina_cpu_background_dinamico() -> dict:
    """Ripristina priorità CPU, I/O ed EcoQoS dei processi limitati dinamicamente."""
    ripristinati = 0
    io_norm = getattr(psutil, "IOPRIO_NORMAL", None)
    for pid, orig_nice in list(_DYNAMIC_THROTTLED_PIDS.items()):
        try:
            proc = psutil.Process(pid)
            proc.nice(orig_nice)
            _imposta_ionice_sicuro(proc, io_norm)
            imposta_efficiency_mode_processo(pid, abilita=False)
            ripristinati += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    _DYNAMIC_THROTTLED_PIDS.clear()
    msg = f"Priorità dinamica ripristinata su {ripristinati} processi background ○." if ripristinati else ""
    return {"ripristinati": ripristinati, "messaggio": msg}


def ottimizza_cpu_background_dinamico(
    attiva: bool = True,
    min_cpu_pct: float = 2.0,
    min_rss_mb: int = 150,
    processi_snapshot: list | None = None,
) -> dict:
    """Limita dinamicamente (BELOW_NORMAL + I/O Low + EcoQoS) processi background che consumano CPU o RAM durante Gaming Mode."""
    if os.name != "nt":
        return {"nuovi": [], "totale": 0, "ripristinati": 0, "messaggio": ""}
    if not attiva:
        return _ripristina_cpu_background_dinamico()

    my_pid = os.getpid()
    fg_pid = _pid_finestra_attiva()
    min_bytes = max(1, int(min_rss_mb)) * 1024 * 1024
    esclusi = PROTECTED_PROCESSES | _WORKING_SET_SKIP_PROCS | KNOWN_GAME_PROCESSES
    io_low = getattr(psutil, "IOPRIO_LOW", None)
    nuovi: list[str] = []

    for stale_pid in list(_DYNAMIC_THROTTLED_PIDS):
        if not psutil.pid_exists(stale_pid):
            _DYNAMIC_THROTTLED_PIDS.pop(stale_pid, None)

    iter_procs = (
        processi_snapshot
        if processi_snapshot is not None
        else psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"])
    )
    for proc in iter_procs:
        try:
            pid = proc.info.get("pid")
            nome = (proc.info.get("name") or "").strip()
            if not isinstance(pid, int) or pid <= 4 or pid in (my_pid, fg_pid):
                continue
            if pid in _BOOSTED_GAME_PIDS or pid in _DYNAMIC_THROTTLED_PIDS or not nome:
                continue
            nl = nome.lower()
            if nl in esclusi or any(sub in nl for sub in _ANTICHEAT_SUBSTRINGS):
                continue
            cpu_val = float(proc.info.get("cpu_percent") or 0.0)
            mem = proc.info.get("memory_info")
            rss_val = getattr(mem, "rss", 0) if mem else 0
            if cpu_val < min_cpu_pct and rss_val < min_bytes:
                continue

            p_obj = psutil.Process(pid)
            orig_nice = p_obj.nice()
            p_obj.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            _imposta_ionice_sicuro(p_obj, io_low)
            imposta_efficiency_mode_processo(pid, abilita=True)
            _DYNAMIC_THROTTLED_PIDS[pid] = orig_nice
            nuovi.append(nome)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue

    msg = (
        f"Throttle dinamico CPU/I-O/EcoQoS applicato a: {', '.join(sorted(set(nuovi)))}."
        if nuovi
        else ""
    )
    return {"nuovi": nuovi, "totale": len(_DYNAMIC_THROTTLED_PIDS), "ripristinati": 0, "messaggio": msg}


def ripristina_defender_scan_tuning() -> str:
    """Ripristina i parametri di scansione Windows Defender ai valori precedenti salvati (o default Windows 50%)."""
    stato_file = _carica_stato_file()
    snap = stato_file.get("defender_scan_snapshot")
    snapshot = snap if isinstance(snap, dict) else {}

    orig_cpu = snapshot.get("scan_avg_cpu_load_factor", 50)
    orig_cpu_int = int(orig_cpu) if isinstance(orig_cpu, int) and 5 <= orig_cpu <= 100 else 50
    orig_idle = "$true" if snapshot.get("scan_only_if_idle", True) else "$false"
    orig_low_prio = "$true" if snapshot.get("enable_low_cpu_priority", False) else "$false"

    cmd = (
        f"Set-MpPreference -ScanAvgCPULoadFactor {orig_cpu_int} "
        f"-ScanOnlyIfIdleEnabled {orig_idle} -EnableLowCpuPriority {orig_low_prio}"
    )
    try:
        ok, usato_uac, dettaglio = _esegui_ps_elevato([cmd])
        if ok:
            stato_file.pop("defender_scan_snapshot", None)
            _salva_stato_file(stato_file)
            tag = "1 UAC" if usato_uac else "Admin, zero UAC"
            return f"Parametri scansioni Windows Defender ripristinati (CPU max {orig_cpu_int}%, {tag}) ○."
        if usato_uac:
            return "Ripristino Windows Defender annullato nella finestra UAC."
        return f"Errore durante il ripristino di Windows Defender: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante il ripristino di Windows Defender: {exc}"


_DEFENDER_EXCLUSIONS_KEY = "defender_exclusions_added"
_DEFENDER_PATH_FORBIDDEN_CHARS = frozenset(";&|$`'\"\r\n")
_DEFENDER_FORBIDDEN_DIRS = frozenset({
    "c:\\windows", "c:\\windows\\system32", "c:\\windows\\syswow64",
    "c:\\program files", "c:\\program files (x86)", "c:\\programdata", "c:\\users",
})


def _valida_percorso_esclusione_defender(percorso: str, require_exists: bool = True) -> tuple[str | None, str]:
    raw = str(percorso or "").strip().strip('"').strip("'")
    if not raw or any(ch in _DEFENDER_PATH_FORBIDDEN_CHARS for ch in raw) or ".." in raw:
        return None, "Percorso esclusione Defender non valido o contenente caratteri non consentiti."
    norm = os.path.normpath(raw)
    if len(norm) <= 3 or not re.match(r"^[A-Za-z]:\\", norm):
        return None, "Specificare una sottocartella completa (mai una radice disco come C:\\)."
    if norm.lower() in _DEFENDER_FORBIDDEN_DIRS:
        return None, f"Azione bloccata: '{norm}' è una cartella di sistema protetta non escludibile."
    if require_exists and not os.path.isdir(norm):
        return None, f"Cartella non trovata sul disco: '{norm}'."
    return norm, ""


def stato_esclusioni_defender(state_file: str | None = None) -> dict:
    """Legge le esclusioni cartella attive su Windows Defender e quelle aggiunte da PC Agent AI."""
    target = state_file or GAMING_STATE_FILE
    stato = state_store.carica_json_file(target)
    aggiunte = stato.get(_DEFENDER_EXCLUSIONS_KEY)
    aggiunte_list = list(aggiunte) if isinstance(aggiunte, list) else []
    attive: list[str] = []
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "(Get-MpPreference).ExclusionPath"],
            encoding="utf-8",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=NO_WINDOW,
        ).strip()
        attive = [r.strip() for r in out.splitlines() if r.strip()]
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "esclusioni_attive": attive,
        "aggiunte_da_agent": aggiunte_list,
    }


def _esegui_mp_preference_path(cmdlet: str, norm_path: str, is_admin_fn=None, esegui_elevato_fn=None) -> tuple[bool, bool, str]:
    escaped = norm_path.replace("'", "''")
    ps_script = f"{cmdlet} -ExclusionPath '{escaped}' -ErrorAction Stop"
    b64 = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
    param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"
    if esegui_elevato_fn is not None:
        return esegui_elevato_fn("powershell.exe", args, param_uac, timeout=30)
    return state_store.esegui_comando_elevato("powershell.exe", args, param_uac, timeout=30, is_admin_fn=is_admin_fn)


def aggiungi_esclusione_defender(
    percorso: str,
    state_file: str | None = None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Aggiunge in opt-in una cartella specifica alle esclusioni di Windows Defender (Add-MpPreference)."""
    norm, err = _valida_percorso_esclusione_defender(percorso, require_exists=True)
    if not norm:
        return err
    try:
        ok, usato_uac, dettaglio = _esegui_mp_preference_path(
            "Add-MpPreference", norm, is_admin_fn=is_admin_fn, esegui_elevato_fn=esegui_elevato_fn
        )
    except OSError as exc:
        return f"Errore aggiunta esclusione Defender: {exc}"
    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Aggiunta esclusione Defender annullata nella finestra UAC."
        return f"Errore aggiunta esclusione Defender: {dettaglio or 'comando fallito'}"

    target = state_file or GAMING_STATE_FILE
    with state_store.transazione_json(target):
        stato = state_store.carica_json_file(target)
        lista = stato.get(_DEFENDER_EXCLUSIONS_KEY)
        if not isinstance(lista, list):
            lista = []
        if norm not in lista:
            lista.append(norm)
        stato[_DEFENDER_EXCLUSIONS_KEY] = lista
        state_store.salva_json_file(target, stato)

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    return f"Esclusione Windows Defender aggiunta per '{norm}' ({tag}) ●."


def rimuovi_esclusione_defender(
    percorso: str,
    state_file: str | None = None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Rimuove una cartella dalle esclusioni di Windows Defender (Remove-MpPreference)."""
    norm, err = _valida_percorso_esclusione_defender(percorso, require_exists=False)
    if not norm:
        return err
    try:
        ok, usato_uac, dettaglio = _esegui_mp_preference_path(
            "Remove-MpPreference", norm, is_admin_fn=is_admin_fn, esegui_elevato_fn=esegui_elevato_fn
        )
    except OSError as exc:
        return f"Errore rimozione esclusione Defender: {exc}"
    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Rimozione esclusione Defender annullata nella finestra UAC."
        return f"Errore rimozione esclusione Defender: {dettaglio or 'comando fallito'}"

    target = state_file or GAMING_STATE_FILE
    with state_store.transazione_json(target):
        stato = state_store.carica_json_file(target)
        lista = stato.get(_DEFENDER_EXCLUSIONS_KEY)
        if isinstance(lista, list):
            nuova = [p for p in lista if os.path.normcase(str(p)) != os.path.normcase(norm)]
            if nuova:
                stato[_DEFENDER_EXCLUSIONS_KEY] = nuova
            else:
                stato.pop(_DEFENDER_EXCLUSIONS_KEY, None)
            state_store.salva_json_file(target, stato, rimuovi_se_vuoto=True)

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    return f"Esclusione Windows Defender rimossa per '{norm}' ({tag}) ○."


_MM_COMPRESSION_ORIG_KEY = "memory_compression_orig"
_MIN_RAM_DISABLE_COMPRESSION_GB = 15.5
_MM_COMPRESSION_CACHE_TTL_SEC = 60.0
_MM_COMPRESSION_CACHE: dict[str, object] = {"ts": 0.0, "val": None}


def stato_memory_compression(usa_cache: bool = True) -> dict:
    """Verifica lo stato di Windows Memory Compression (MMAgent) e se la RAM è >= 16 GB."""
    ram_gb = round(psutil.virtual_memory().total / (1024**3), 1)
    now = time.monotonic()
    attiva: bool | None = None
    if usa_cache and (now - float(_MM_COMPRESSION_CACHE["ts"])) < _MM_COMPRESSION_CACHE_TTL_SEC:
        attiva = _MM_COMPRESSION_CACHE["val"]  # type: ignore[assignment]
    else:
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "(Get-MMAgent).MemoryCompression"],
                encoding="utf-8",
                errors="ignore",
                stderr=subprocess.DEVNULL,
                timeout=8,
                creationflags=NO_WINDOW,
            ).strip().lower()
            if out == "true":
                attiva = True
            elif out == "false":
                attiva = False
        except (OSError, subprocess.SubprocessError):
            pass
        _MM_COMPRESSION_CACHE["ts"] = now
        _MM_COMPRESSION_CACHE["val"] = attiva
    consiglia_disabilita = bool(attiva is True and ram_gb >= _MIN_RAM_DISABLE_COMPRESSION_GB)
    return {
        "attiva": attiva,
        "ram_totale_gb": ram_gb,
        "consiglia_disabilita": consiglia_disabilita,
        "messaggio": (
            f"Memory Compression: {'ATTIVA' if attiva else ('OFF' if attiva is False else 'N/D')} "
            f"(RAM {ram_gb} GB)."
        ),
    }


def imposta_memory_compression(
    abilita: bool,
    state_file: str | None = None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Abilita o disabilita Windows Memory Compression (opt-in solo con >= 16 GB RAM, reversibile)."""
    ram_gb = round(psutil.virtual_memory().total / (1024**3), 1)
    if not abilita and ram_gb < _MIN_RAM_DISABLE_COMPRESSION_GB:
        return (
            f"Azione bloccata: disabilitare Memory Compression è sconsigliato con meno di 16 GB di RAM "
            f"(rilevati {ram_gb} GB)."
        )

    ps_cmd = "Enable-MMAgent -MemoryCompression" if abilita else "Disable-MMAgent -MemoryCompression"
    b64 = base64.b64encode(ps_cmd.encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
    param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"
    try:
        if esegui_elevato_fn is not None:
            ok, usato_uac, dettaglio = esegui_elevato_fn("powershell.exe", args, param_uac, timeout=20)
        else:
            ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                "powershell.exe", args, param_uac, timeout=20, is_admin_fn=is_admin_fn
            )
    except OSError as exc:
        return f"Errore modifica Memory Compression: {exc}"

    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Modifica Memory Compression annullata nella finestra UAC."
        return f"Errore modifica Memory Compression: {dettaglio or 'comando fallito'}"

    target = state_file or GAMING_STATE_FILE
    with state_store.transazione_json(target):
        stato = state_store.carica_json_file(target)
        if not abilita:
            if _MM_COMPRESSION_ORIG_KEY not in stato:
                stato[_MM_COMPRESSION_ORIG_KEY] = True
        else:
            stato.pop(_MM_COMPRESSION_ORIG_KEY, None)
        state_store.salva_json_file(target, stato, rimuovi_se_vuoto=True)

    _MM_COMPRESSION_CACHE["ts"] = time.monotonic()
    _MM_COMPRESSION_CACHE["val"] = bool(abilita)
    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    stato_txt = "riattivata ○" if abilita else "disabilitata (meno carico CPU con >=16 GB RAM) ●"
    return f"Windows Memory Compression {stato_txt} ({tag})."


def _leggi_menu_classico_attivo() -> bool:
    """True se è registrata la chiave HKCU del menu contestuale classico Windows 10/11."""
    if os.name != "nt":
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CLASSIC_CTX_SUBKEY, 0, winreg.KEY_READ):
            return True
    except OSError:
        return False


def stato_ux_win11_tweaks() -> dict:
    """Restituisce lo stato dei micro-tweak UX Windows 11 (Taskbar End Task e Menu contestuale classico)."""
    end_task = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _TASKBAR_DEV_SUBKEY, "TaskbarEndTask")
    return {
        "taskbar_end_task": end_task == 1,
        "menu_classico_win11": _leggi_menu_classico_attivo(),
    }


def imposta_taskbar_end_task(abilita: bool) -> str:
    """Attiva o disattiva 'Termina attività' dal tasto destro sulla barra delle applicazioni (HKCU, zero UAC)."""
    if os.name != "nt":
        return "Funzione disponibile solo su Windows."
    _scrivi_hkcu_dword(_TASKBAR_DEV_SUBKEY, "TaskbarEndTask", 1 if abilita else 0)
    stato_txt = "attivato ●" if abilita else "disattivato ○"
    return f"'Termina attività' sulla barra delle applicazioni {stato_txt} (HKCU, zero UAC)."


def imposta_menu_classico_win11(abilita: bool) -> str:
    """Attiva o ripristina il menu contestuale classico in Esplora File Windows 11 (HKCU, zero UAC)."""
    if os.name != "nt":
        return "Funzione disponibile solo su Windows."
    try:
        if abilita:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _CLASSIC_CTX_SUBKEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "")
            return "Menu contestuale classico Windows 11 attivato ● (effetto al riavvio di Explorer / sessione)."
        for sub in (_CLASSIC_CTX_SUBKEY, _CLASSIC_CTX_SUBKEY.rsplit("\\", 1)[0]):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except FileNotFoundError:
                pass
        return "Menu contestuale moderno Windows 11 ripristinato ○ (effetto al riavvio di Explorer / sessione)."
    except OSError as exc:
        return f"Errore modifica menu contestuale: {exc}"
