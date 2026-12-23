# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Interfaccia in-process NVAPI DRS, rilevamento monitor/DLDSR e apertura Pannello NVIDIA."""

import ctypes
import os
import re
import subprocess
import time

from config.settings import NO_WINDOW

_NVAPI_FRL_FPS_ID = 0x10835002
_NVAPI_LOW_LATENCY_ID = 0x007BA09E   # PRERENDERLIMIT_ID: 1 = Low Latency On (1 frame)
_NVAPI_POWER_MIZER_ID = 0x1057EB71   # PREFERRED_PSTATE_ID: 1 = Prefer Maximum Performance
_NVAPI_DRS_CACHE_TTL_SEC = 30.0
_NVAPI_DRS_CACHE: dict[tuple[int, ...], tuple[float, tuple[bool, dict[int, int | None]]]] = {}

_NVAPI_IDS = {
    "Init": 0x0150E828,
    "CreateSession": 0x0694D52E,
    "DestroySession": 0xDAD9CFF8,
    "LoadSettings": 0x375DBD6B,
    "SaveSettings": 0xFCBC7E14,
    "GetBaseProfile": 0xDA8466A0,
    "GetSetting": 0x73BF8338,
    "SetSetting": 0x577DD202,
    "DeleteProfileSetting": 0xE4A26362,
}


class _DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32),
        ("dmSpecVersion", ctypes.c_uint16),
        ("dmDriverVersion", ctypes.c_uint16),
        ("dmSize", ctypes.c_uint16),
        ("dmDriverExtra", ctypes.c_uint16),
        ("dmFields", ctypes.c_uint32),
        ("dmPositionX", ctypes.c_int32),
        ("dmPositionY", ctypes.c_int32),
        ("dmDisplayOrientation", ctypes.c_uint32),
        ("dmDisplayFixedOutput", ctypes.c_uint32),
        ("dmColor", ctypes.c_int16),
        ("dmDuplex", ctypes.c_int16),
        ("dmYResolution", ctypes.c_int16),
        ("dmTTOption", ctypes.c_int16),
        ("dmCollate", ctypes.c_int16),
        ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", ctypes.c_uint16),
        ("dmBitsPerPel", ctypes.c_uint32),
        ("dmPelsWidth", ctypes.c_uint32),
        ("dmPelsHeight", ctypes.c_uint32),
        ("dmDisplayFlags", ctypes.c_uint32),
        ("dmDisplayFrequency", ctypes.c_uint32),
        ("dmICMMethod", ctypes.c_uint32),
        ("dmICMIntent", ctypes.c_uint32),
        ("dmMediaType", ctypes.c_uint32),
        ("dmDitherType", ctypes.c_uint32),
        ("dmReserved1", ctypes.c_uint32),
        ("dmReserved2", ctypes.c_uint32),
        ("dmPanningWidth", ctypes.c_uint32),
        ("dmPanningHeight", ctypes.c_uint32),
    ]


class _NVDRS_BINARY_SETTING(ctypes.Structure):
    _fields_ = [("valueLength", ctypes.c_uint32), ("valueData", ctypes.c_ubyte * 4096)]


class _NVDRS_SETTING_UNION(ctypes.Union):
    _fields_ = [
        ("u32Value", ctypes.c_uint32),
        ("binaryValue", _NVDRS_BINARY_SETTING),
        ("wszValue", ctypes.c_uint16 * 2048),
    ]


class _NVDRS_SETTING(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("settingName", ctypes.c_uint16 * 2048),
        ("settingId", ctypes.c_uint32),
        ("settingType", ctypes.c_uint32),
        ("settingLocation", ctypes.c_uint32),
        ("isCurrentPredefined", ctypes.c_uint32),
        ("isPredefinedValid", ctypes.c_uint32),
        ("predefined", _NVDRS_SETTING_UNION),
        ("current", _NVDRS_SETTING_UNION),
    ]


def info_monitor_principale() -> dict:
    """Rileva risoluzione, refresh rate (Hz) e presenza di risoluzioni DSR/DLDSR sul monitor principale."""
    try:
        user32 = ctypes.windll.user32
        dm_curr = _DEVMODEW()
        dm_curr.dmSize = ctypes.sizeof(_DEVMODEW)
        # ENUM_CURRENT_SETTINGS = -1
        if not user32.EnumDisplaySettingsW(None, -1, ctypes.byref(dm_curr)):
            return {"larghezza": 0, "altezza": 0, "refresh_hz": 0, "risoluzioni_dldsr": [], "dldsr_attivo": False}

        w = int(dm_curr.dmPelsWidth)
        h = int(dm_curr.dmPelsHeight)
        hz = int(dm_curr.dmDisplayFrequency)
        curr_pixels = w * h

        superiori = set()
        idx = 0
        while idx < 512:
            dm = _DEVMODEW()
            dm.dmSize = ctypes.sizeof(_DEVMODEW)
            if not user32.EnumDisplaySettingsW(None, idx, ctypes.byref(dm)):
                break
            mw, mh = int(dm.dmPelsWidth), int(dm.dmPelsHeight)
            if mw * mh > curr_pixels:
                superiori.add((mw, mh))
            idx += 1

        risoluzioni_sup = [f"{mw}x{mh}" for mw, mh in sorted(superiori)]
        return {
            "larghezza": w,
            "altezza": h,
            "refresh_hz": hz,
            "risoluzioni_dldsr": risoluzioni_sup,
            "dldsr_attivo": bool(risoluzioni_sup),
        }
    except Exception:
        return {"larghezza": 0, "altezza": 0, "refresh_hz": 0, "risoluzioni_dldsr": [], "dldsr_attivo": False}


def _nvapi_drs_setting(
    setting_id: int,
    azione: str,
    valore: int | None = None,
    drs_cache: dict | None = None,
) -> tuple[bool, int | None]:
    """Legge ('get'), imposta ('set') o rimuove ('delete') un setting globale NVIDIA DRS via nvapi64.dll senza UAC."""
    cache_ref = _NVAPI_DRS_CACHE if drs_cache is None else drs_cache
    if azione in ("set", "delete"):
        cache_ref.clear()
    try:
        nvapi = ctypes.WinDLL("nvapi64.dll")
        qi = nvapi.nvapi_QueryInterface
        qi.argtypes = [ctypes.c_uint32]
        qi.restype = ctypes.c_void_p

        ptrs = {k: qi(v) for k, v in _NVAPI_IDS.items()}
        if not all(ptrs.values()):
            return False, None

        c_init = ctypes.CFUNCTYPE(ctypes.c_int)(ptrs["Init"])
        c_create = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(ptrs["CreateSession"])
        c_destroy = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(ptrs["DestroySession"])
        c_load = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(ptrs["LoadSettings"])
        c_save = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(ptrs["SaveSettings"])
        c_base = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(ptrs["GetBaseProfile"])
        c_get = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_NVDRS_SETTING))(ptrs["GetSetting"])
        c_set = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_NVDRS_SETTING))(ptrs["SetSetting"])
        c_del = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)(ptrs["DeleteProfileSetting"])

        if c_init() != 0:
            return False, None
        h_session = ctypes.c_void_p()
        if c_create(ctypes.byref(h_session)) != 0:
            return False, None
        try:
            if c_load(h_session) != 0:
                return False, None
            h_profile = ctypes.c_void_p()
            if c_base(h_session, ctypes.byref(h_profile)) != 0:
                return False, None

            setting = _NVDRS_SETTING()
            setting.version = ctypes.sizeof(_NVDRS_SETTING) | (1 << 16)

            if azione == "get":
                st = c_get(h_session, h_profile, setting_id, ctypes.byref(setting))
                if st == 0:
                    return True, int(setting.current.u32Value)
                if st == -160:  # NVAPI_SETTING_NOT_FOUND
                    return True, None
                return False, None

            if azione == "set":
                u32_val = max(int(valore or 0), 0)
                setting.settingId = setting_id
                setting.settingType = 0
                setting.current.u32Value = u32_val
                if c_set(h_session, h_profile, ctypes.byref(setting)) != 0:
                    return False, None
                return c_save(h_session) == 0, u32_val

            if azione == "delete":
                st = c_del(h_session, h_profile, setting_id)
                if st not in (0, -160):
                    return False, None
                return c_save(h_session) == 0, None

            return False, None
        finally:
            c_destroy(h_session)
    except Exception:
        return False, None


def _nvapi_drs_get_multi(
    setting_ids: tuple[int, ...],
    drs_cache: dict | None = None,
) -> tuple[bool, dict[int, int | None]]:
    """Legge più setting globali NVIDIA DRS in una singola sessione nvapi64.dll (zero UAC)."""
    if not setting_ids:
        return True, {}
    cache_ref = _NVAPI_DRS_CACHE if drs_cache is None else drs_cache
    cache_key = tuple(setting_ids)
    windll_real = getattr(ctypes.WinDLL, "__module__", "") == "ctypes"
    if windll_real:
        cached = cache_ref.get(cache_key)
        if cached is not None and (time.monotonic() - cached[0]) < _NVAPI_DRS_CACHE_TTL_SEC:
            ok_c, dict_c = cached[1]
            return ok_c, dict(dict_c)
    try:
        nvapi = ctypes.WinDLL("nvapi64.dll")
        qi = nvapi.nvapi_QueryInterface
        qi.argtypes = [ctypes.c_uint32]
        qi.restype = ctypes.c_void_p

        chiavi_req = ("Init", "CreateSession", "DestroySession", "LoadSettings", "GetBaseProfile", "GetSetting")
        ptrs = {k: qi(_NVAPI_IDS[k]) for k in chiavi_req}
        if not all(ptrs.values()):
            return False, {}

        c_init = ctypes.CFUNCTYPE(ctypes.c_int)(ptrs["Init"])
        c_create = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(ptrs["CreateSession"])
        c_destroy = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(ptrs["DestroySession"])
        c_load = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(ptrs["LoadSettings"])
        c_base = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(ptrs["GetBaseProfile"])
        c_get = ctypes.CFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_NVDRS_SETTING)
        )(ptrs["GetSetting"])

        if c_init() != 0:
            return False, {}
        h_session = ctypes.c_void_p()
        if c_create(ctypes.byref(h_session)) != 0:
            return False, {}
        try:
            if c_load(h_session) != 0:
                return False, {}
            h_profile = ctypes.c_void_p()
            if c_base(h_session, ctypes.byref(h_profile)) != 0:
                return False, {}

            risultati: dict[int, int | None] = {}
            for sid in setting_ids:
                setting = _NVDRS_SETTING()
                setting.version = ctypes.sizeof(_NVDRS_SETTING) | (1 << 16)
                st = c_get(h_session, h_profile, sid, ctypes.byref(setting))
                if st == 0:
                    risultati[sid] = int(setting.current.u32Value)
                elif st == -160:  # NVAPI_SETTING_NOT_FOUND
                    risultati[sid] = None
            out = (bool(risultati) or len(setting_ids) == 0, risultati)
            if windll_real:
                cache_ref[cache_key] = (time.monotonic(), (out[0], dict(risultati)))
            return out
        finally:
            c_destroy(h_session)
    except Exception:
        return False, {}


def _nvapi_drs_frl_fps(azione: str, valore: int | None = None) -> tuple[bool, int | None]:
    """Legge ('get'), imposta ('set') o rimuove ('delete') il Max Frame Rate globale NVIDIA (FRL_FPS) via nvapi64.dll senza UAC."""
    return _nvapi_drs_setting(_NVAPI_FRL_FPS_ID, azione, valore)


_NVIDIA_APP_ID_RE = re.compile(r"^[A-Za-z0-9._!-]{5,180}$")


def _trova_nvcpl_app_id() -> str | None:
    """Rileva dinamicamente l'AppUserModelId UWP del Pannello di Controllo NVIDIA (o NVIDIA App come fallback)."""
    ps_cmd = (
        "$apps = @(Get-StartApps '*NVIDIA*'); "
        "$cpl = $apps | Where-Object { $_.AppID -like '*NVIDIAControlPanel*' -or $_.Name -like '*NVIDIA Control Panel*' } | Select-Object -First 1 -ExpandProperty AppID; "
        "if ($cpl) { $cpl } else { "
        "$apps | Where-Object { $_.AppID -eq 'com.nvidia.nvapp' -or $_.Name -like '*NVIDIA App*' } | Select-Object -First 1 -ExpandProperty AppID "
        "}"
    )
    try:
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            encoding="utf-8",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=6,
            creationflags=NO_WINDOW,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if out and _NVIDIA_APP_ID_RE.fullmatch(out):
        return out
    return None


def apri_pannello_nvidia() -> bool:
    """Apre il Pannello di Controllo NVIDIA (o NVIDIA App) verificando eseguibile o AppID UWP reale."""
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidati_exe = (
        os.path.join(prog_files, "NVIDIA Corporation", "Control Panel Client", "nvcplui.exe"),
        r"C:\Program Files\NVIDIA Corporation\Control Panel Client\nvcplui.exe",
        os.path.join(prog_files, "NVIDIA Corporation", "NVIDIA App", "CEF", "NVIDIA App.exe"),
        r"C:\Program Files\NVIDIA Corporation\NVIDIA App\CEF\NVIDIA App.exe",
    )
    for nvcpl in dict.fromkeys(candidati_exe):
        if os.path.isfile(nvcpl):
            try:
                subprocess.Popen(
                    [nvcpl],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW,
                )
                return True
            except OSError:
                pass

    app_id = _trova_nvcpl_app_id()
    if app_id:
        target = f"shell:AppsFolder\\{app_id}"
        startfile_fn = getattr(os, "startfile", None)
        if callable(startfile_fn):
            try:
                startfile_fn(target)
                return True
            except OSError:
                pass
        try:
            subprocess.Popen(
                ["explorer.exe", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            return True
        except OSError:
            pass

    return False
