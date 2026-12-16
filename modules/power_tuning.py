# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Gestione piani energetici Windows via powrprof.dll (in-process) con fallback powercfg."""

import concurrent.futures
import ctypes
from ctypes import wintypes
import os
import re
import subprocess
import uuid

from config.settings import NO_WINDOW
from modules.win_gaming_tuning import _Win32GUID, _imposta_firme_ctypes

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

_POWERCFG_GAMING_TWEAKS = (
    ("USB Suspend OFF", "2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226", "0"),
    ("PCIe Power Mgmt OFF", "501a4d13-42af-4429-9fd1-a8218c268e20", "ee12f906-d277-404b-b6da-e5fa1a576df5", "0"),
    ("Disk Standby OFF", "0012ee47-9041-4b5d-9b77-535fba8b1442", "6738e2c4-e8a5-4a42-b16a-e040e769756e", "0"),
    ("CPU Core Unpark 100%", "54533251-82be-4824-96c1-47b60b740d00", "0cc5b647-c1df-4637-891a-dec35c318583", "100"),
    ("CPU Min State 100%", "54533251-82be-4824-96c1-47b60b740d00", "893dee8e-2bef-41e0-89c6-b55d0929964c", "100"),
    ("CPU Max State 100%", "54533251-82be-4824-96c1-47b60b740d00", "bc5038f7-23e0-4960-96da-33abaf5935ec", "100"),
    ("CPU Boost Aggressive", "54533251-82be-4824-96c1-47b60b740d00", "be337238-0d82-4146-a960-4f3749d470c7", "2"),
    ("Active Cooling", "54533251-82be-4824-96c1-47b60b740d00", "94d3a615-a995-4ac5-82bf-8722f5b41aa8", "1"),
)

_POWERCFG_OPTIMIZED_GUIDS: set[str] = set()


def classifica_modalita_piano(nome: str) -> str:
    """Classifica il nome di un piano energetico Windows in 'gaming', 'bilanciato' o 'altro'."""
    nome_low = str(nome or "").lower()
    if any(k in nome_low for k in ("eccellenti", "elevate", "ultimate", "high performance")):
        return "gaming"
    if any(k in nome_low for k in ("bilanciato", "balanced")):
        return "bilanciato"
    return "altro"


def leggi_piano_attivo_win32(ctypes_mod=None) -> dict | None:
    """Legge GUID e nome del piano energetico attivo via powrprof.dll (zero subprocess)."""
    if os.name != "nt":
        return None
    ct = ctypes_mod or ctypes
    p_scheme = ct.POINTER(_Win32GUID)()
    try:
        powrprof = ct.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(
            powrprof.PowerGetActiveScheme,
            [ct.c_void_p, ct.POINTER(ct.POINTER(_Win32GUID))],
            wintypes.DWORD,
        )
        _imposta_firme_ctypes(
            powrprof.PowerReadFriendlyName,
            [ct.c_void_p, ct.POINTER(_Win32GUID), ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.POINTER(wintypes.DWORD)],
            wintypes.DWORD,
        )
        if powrprof.PowerGetActiveScheme(None, ct.byref(p_scheme)) != 0 or not p_scheme:
            return None
        g = p_scheme.contents
        raw_bytes = bytes(bytearray(g.Data4))
        u = uuid.UUID(fields=(g.Data1, g.Data2, g.Data3, raw_bytes[0], raw_bytes[1], int.from_bytes(raw_bytes[2:], "big")))
        guid_str = str(u)
        buf_size = wintypes.DWORD(0)
        powrprof.PowerReadFriendlyName(None, p_scheme, None, None, None, ct.byref(buf_size))
        nome = guid_str
        if buf_size.value > 0:
            buf = ct.create_string_buffer(buf_size.value)
            if powrprof.PowerReadFriendlyName(None, p_scheme, None, None, buf, ct.byref(buf_size)) == 0:
                nome = buf.raw[:buf_size.value].decode("utf-16-le", errors="ignore").rstrip("\x00").strip() or guid_str
        return {"guid": guid_str, "nome": nome, "modalita": classifica_modalita_piano(nome)}
    except Exception:
        return None
    finally:
        if p_scheme:
            try:
                k32 = ct.WinDLL("kernel32.dll")
                _imposta_firme_ctypes(k32.LocalFree, [ct.c_void_p], ct.c_void_p)
                k32.LocalFree(p_scheme)
            except Exception:
                pass


def imposta_valore_ac_win32(guid_str: str, sub_str: str, setting_str: str, valore: int, ctypes_mod=None) -> bool:
    """Imposta un indice di alimentazione AC via powrprof.dll PowerWriteACValueIndex (zero subprocess)."""
    if os.name != "nt":
        return False
    ct = ctypes_mod or ctypes
    try:
        powrprof = ct.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(
            powrprof.PowerWriteACValueIndex,
            [ct.c_void_p, ct.POINTER(_Win32GUID), ct.POINTER(_Win32GUID), ct.POINTER(_Win32GUID), ct.c_uint32],
            wintypes.DWORD,
        )
        g_plan = _Win32GUID.from_str(guid_str)
        g_sub = _Win32GUID.from_str(sub_str)
        g_set = _Win32GUID.from_str(setting_str)
        return powrprof.PowerWriteACValueIndex(None, ct.byref(g_plan), ct.byref(g_sub), ct.byref(g_set), int(valore)) == 0
    except Exception:
        return False


def imposta_piano_attivo_win32(guid_str: str, ctypes_mod=None) -> bool:
    """Attiva un piano energetico Windows via powrprof.dll PowerSetActiveScheme (zero subprocess)."""
    if os.name != "nt" or not guid_str or not _UUID_RE.fullmatch(guid_str):
        return False
    ct = ctypes_mod or ctypes
    try:
        powrprof = ct.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(powrprof.PowerSetActiveScheme, [ct.c_void_p, ct.POINTER(_Win32GUID)], wintypes.DWORD)
        g_plan = _Win32GUID.from_str(guid_str)
        return powrprof.PowerSetActiveScheme(None, ct.byref(g_plan)) == 0
    except Exception:
        return False


def piano_energetico_attivo(subprocess_mod=None, ctypes_mod=None) -> dict:
    """Rileva il piano energetico di Windows attualmente attivo."""
    sub = subprocess_mod or subprocess
    if getattr(sub.check_output, "__module__", "") == "subprocess":
        res_w32 = leggi_piano_attivo_win32(ctypes_mod=ctypes_mod)
        if res_w32 is not None:
            return res_w32
    try:
        out = sub.check_output(
            ["powercfg", "/getactivescheme"],
            encoding="cp850",
            errors="ignore",
            stderr=sub.DEVNULL,
            timeout=5,
            creationflags=NO_WINDOW,
        ).strip()
        m_guid = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", out)
        m_nome = re.search(r"\((.+)\)", out)
        guid = m_guid.group(1) if m_guid else ""
        nome = m_nome.group(1).strip() if m_nome else out
        return {"guid": guid, "nome": nome, "modalita": classifica_modalita_piano(nome)}
    except Exception:
        return {"guid": "", "nome": "N/D", "modalita": "altro"}


def trova_o_crea_prestazioni_eccellenti(subprocess_mod=None) -> str | None:
    """Trova il GUID del piano 'Prestazioni eccellenti' o lo sblocca se nascosto."""
    sub = subprocess_mod or subprocess
    try:
        out = sub.check_output(
            ["powercfg", "/list"], encoding="cp850", errors="ignore", timeout=5, creationflags=NO_WINDOW
        )
        for riga in out.splitlines():
            if "eccellenti" in riga.lower() or "ultimate performance" in riga.lower():
                m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", riga)
                if m:
                    return m.group(1)

        dup = sub.check_output(
            ["powercfg", "-duplicatescheme", "e9a42b02-d5df-448d-aa00-03f14749eb61"],
            encoding="cp850",
            errors="ignore",
            timeout=5,
            creationflags=NO_WINDOW,
        )
        m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", dup)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


def ottimizza_piano_gaming(guid: str, subprocess_mod=None, ctypes_mod=None) -> list[str]:
    """Applica il tuning fino al piano Gaming (USB, PCIe, Disk Standby, Core Unpark) via powrprof.dll o powercfg."""
    if not guid or not _UUID_RE.fullmatch(guid):
        return []
    sub = subprocess_mod or subprocess
    sub_real = getattr(sub.run, "__module__", "") == "subprocess"
    if sub_real and guid in _POWERCFG_OPTIMIZED_GUIDS:
        return [etichetta for etichetta, _, _, _ in _POWERCFG_GAMING_TWEAKS]

    if sub_real:
        applicati_w32 = []
        for etichetta, sub_guid, setting_guid, valore in _POWERCFG_GAMING_TWEAKS:
            if imposta_valore_ac_win32(guid, sub_guid, setting_guid, int(valore), ctypes_mod=ctypes_mod):
                applicati_w32.append(etichetta)
        if len(applicati_w32) == len(_POWERCFG_GAMING_TWEAKS):
            _POWERCFG_OPTIMIZED_GUIDS.add(guid)
            return applicati_w32

    def _run_tweak(item):
        etichetta, sub_guid, setting_guid, valore = item
        try:
            res = sub.run(
                ["powercfg", "/setacvalueindex", guid, sub_guid, setting_guid, valore],
                stdout=sub.DEVNULL,
                stderr=sub.DEVNULL,
                timeout=5,
                creationflags=NO_WINDOW,
            )
            return etichetta if res.returncode == 0 else None
        except Exception:
            return None

    if sub_real:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(_POWERCFG_GAMING_TWEAKS)) as pool:
            risultati = list(pool.map(_run_tweak, _POWERCFG_GAMING_TWEAKS))
        applicati = [r for r in risultati if r]
        if len(applicati) == len(_POWERCFG_GAMING_TWEAKS):
            _POWERCFG_OPTIMIZED_GUIDS.add(guid)
        return applicati

    return [r for r in (_run_tweak(item) for item in _POWERCFG_GAMING_TWEAKS) if r]


def imposta_piano_energetico(guid: str, subprocess_mod=None, ctypes_mod=None) -> None:
    """Attiva un piano energetico Windows usando PowerSetActiveScheme in-process o powercfg come fallback."""
    sub = subprocess_mod or subprocess
    if getattr(sub.run, "__module__", "") == "subprocess" and imposta_piano_attivo_win32(guid, ctypes_mod=ctypes_mod):
        return
    sub.run(
        ["powercfg", "/setactive", guid],
        stdout=sub.DEVNULL,
        stderr=sub.DEVNULL,
        timeout=5,
        creationflags=NO_WINDOW,
    )
