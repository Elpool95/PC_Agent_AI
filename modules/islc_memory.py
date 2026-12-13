# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Gestione Timer Resolution Windows (0.50 ms), Standby Memory List via PDH e guardiano ISLC."""

import atexit
import ctypes
import sys
import threading
import time

import config.settings as _cfg_mod
from config.settings import (
    BASE_DIR,
    ISLC_FREE_THRESHOLD_MB,
    ISLC_POLL_INTERVAL_SEC,
    ISLC_STANDBY_THRESHOLD_MB,
    ISLC_TIMER_RES_100NS,
)
from modules import state_store
from modules.win_gaming_tuning import imposta_ignore_timer_resolution_corrente

_TIMER_RES_ACTIVE = False
_TIMER_RES_ATEXIT_REGISTERED = False
_ISLC_STOP_EVENT: threading.Event | None = None
_ISLC_THREAD: threading.Thread | None = None
_ISLC_PURGE_COOLDOWN_SEC = 45.0

_PDH_LOCK = threading.Lock()
_PDH_STATE: dict | None = None
_PDH_ATEXIT_REGISTERED = False


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", ctypes.c_uint32)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", ctypes.c_uint32), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


def leggi_timer_resolution_ms() -> float | None:
    """Legge la risoluzione corrente del timer di sistema di Windows in millisecondi (sola lettura, zero UAC)."""
    try:
        min_r = ctypes.c_ulong()
        max_r = ctypes.c_ulong()
        curr_r = ctypes.c_ulong()
        st = ctypes.windll.ntdll.NtQueryTimerResolution(
            ctypes.byref(min_r), ctypes.byref(max_r), ctypes.byref(curr_r)
        )
        if st == 0 and curr_r.value > 0:
            return round(curr_r.value / 10000.0, 2)
    except Exception:
        pass
    return None


def _rilascia_timer_resolution_atexit() -> None:
    """Rilascia la Timer Resolution 0.5 ms alla chiusura pulita del processo."""
    if _TIMER_RES_ACTIVE:
        imposta_timer_resolution_gaming(False)


def imposta_timer_resolution_gaming(attiva: bool) -> dict:
    """Imposta (0.5 ms) o ripristina la Timer Resolution di Windows via ntdll.NtSetTimerResolution (zero UAC, 100% reversibile)."""
    global _TIMER_RES_ACTIVE, _TIMER_RES_ATEXIT_REGISTERED
    try:
        curr = ctypes.c_ulong()
        st = ctypes.windll.ntdll.NtSetTimerResolution(
            ctypes.c_ulong(ISLC_TIMER_RES_100NS),
            ctypes.c_bool(bool(attiva)),
            ctypes.byref(curr),
        )
        if st != 0:
            return {"attivo": _TIMER_RES_ACTIVE, "ms": leggi_timer_resolution_ms(), "messaggio": ""}
        try:
            if attiva:
                ctypes.windll.winmm.timeBeginPeriod(1)
            elif _TIMER_RES_ACTIVE:
                ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass
        try:
            imposta_ignore_timer_resolution_corrente(bool(attiva))
        except Exception:
            pass

        _TIMER_RES_ACTIVE = bool(attiva)
        if attiva and not _TIMER_RES_ATEXIT_REGISTERED:
            atexit.register(_rilascia_timer_resolution_atexit)
            _TIMER_RES_ATEXIT_REGISTERED = True

        ms_val = round(curr.value / 10000.0, 2) if curr.value else round(ISLC_TIMER_RES_100NS / 10000.0, 2)
        if attiva:
            msg = f"Timer Resolution Windows (stile ISLC): {ms_val:.2f} ms attivata (zero UAC)."
        else:
            msg = f" Timer Resolution ripristinata ({ms_val:.2f} ms)."
        return {"attivo": _TIMER_RES_ACTIVE, "ms": ms_val, "messaggio": msg}
    except Exception:
        return {"attivo": _TIMER_RES_ACTIVE, "ms": None, "messaggio": ""}


def _chiudi_pdh_standby() -> None:
    """Chiude la query PDH persistente della Standby Memory List all'uscita."""
    global _PDH_STATE
    with _PDH_LOCK:
        st = _PDH_STATE
        _PDH_STATE = None
    if st and st.get("pdh") and st.get("h_query"):
        try:
            st["pdh"].PdhCloseQuery(st["h_query"])
        except Exception:
            pass


def _ottieni_pdh_standby() -> dict | None:
    """Apre una sola volta la query PDH sui 4 contatori memoria Standby/Free per letture in ~1 ms."""
    global _PDH_STATE, _PDH_ATEXIT_REGISTERED
    if _PDH_STATE is not None:
        return _PDH_STATE
    pdh = ctypes.WinDLL("pdh.dll")
    h_query = ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, ctypes.byref(h_query)) != 0:
        return None
    paths = {
        "norm": r"\Memory\Standby Cache Normal Priority Bytes",
        "res": r"\Memory\Standby Cache Reserve Bytes",
        "core": r"\Memory\Standby Cache Core Bytes",
        "free": r"\Memory\Free & Zero Page List Bytes",
    }
    handles = {}
    for k, path in paths.items():
        hc = ctypes.c_void_p()
        if pdh.PdhAddEnglishCounterW(h_query, ctypes.c_wchar_p(path), 0, ctypes.byref(hc)) == 0:
            handles[k] = hc
    if not handles:
        try:
            pdh.PdhCloseQuery(h_query)
        except Exception:
            pass
        return None
    _PDH_STATE = {"pdh": pdh, "h_query": h_query, "handles": handles}
    if not _PDH_ATEXIT_REGISTERED:
        atexit.register(_chiudi_pdh_standby)
        _PDH_ATEXIT_REGISTERED = True
    return _PDH_STATE


def _leggi_valori_pdh(pdh, handles: dict) -> dict:
    """Estrae i contatori Standby/Free in MB da una query PDH già raccolta."""
    vals = {}
    # PDH_FMT_DOUBLE = 0x00000200
    for k, hc in handles.items():
        cv = _PDH_FMT_COUNTERVALUE()
        if pdh.PdhGetFormattedCounterValue(hc, 0x00000200, None, ctypes.byref(cv)) == 0:
            vals[k] = max(0.0, float(cv.doubleValue))
    standby_bytes = vals.get("norm", 0.0) + vals.get("res", 0.0) + vals.get("core", 0.0)
    standby_mb = int(round(standby_bytes / (1024 * 1024))) if any(k in vals for k in ("norm", "res", "core")) else None
    free_mb = int(round(vals["free"] / (1024 * 1024))) if "free" in vals else None
    return {"standby_mb": standby_mb, "free_mb": free_mb}


def leggi_memoria_standby() -> dict:
    """Legge RAM in Standby List e RAM effettivamente libera (Free & Zero Page List) via PDH persistente (zero UAC)."""
    global _PDH_STATE
    windll_real = getattr(ctypes.WinDLL, "__module__", "") == "ctypes"
    if not windll_real:
        try:
            pdh = ctypes.WinDLL("pdh.dll")
            h_query = ctypes.c_void_p()
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(h_query)) != 0:
                return {"standby_mb": None, "free_mb": None}
            try:
                paths = {
                    "norm": r"\Memory\Standby Cache Normal Priority Bytes",
                    "res": r"\Memory\Standby Cache Reserve Bytes",
                    "core": r"\Memory\Standby Cache Core Bytes",
                    "free": r"\Memory\Free & Zero Page List Bytes",
                }
                handles = {}
                for k, path in paths.items():
                    hc = ctypes.c_void_p()
                    if pdh.PdhAddEnglishCounterW(h_query, ctypes.c_wchar_p(path), 0, ctypes.byref(hc)) == 0:
                        handles[k] = hc
                if not handles or pdh.PdhCollectQueryData(h_query) != 0:
                    return {"standby_mb": None, "free_mb": None}
                return _leggi_valori_pdh(pdh, handles)
            finally:
                pdh.PdhCloseQuery(h_query)
        except Exception:
            return {"standby_mb": None, "free_mb": None}

    with _PDH_LOCK:
        for _ in range(2):
            try:
                st = _ottieni_pdh_standby()
                if not st:
                    return {"standby_mb": None, "free_mb": None}
                pdh = st["pdh"]
                h_query = st["h_query"]
                if pdh.PdhCollectQueryData(h_query) != 0:
                    _PDH_STATE = None
                    try:
                        pdh.PdhCloseQuery(h_query)
                    except Exception:
                        pass
                    continue
                return _leggi_valori_pdh(pdh, st["handles"])
            except Exception:
                _PDH_STATE = None
        return {"standby_mb": None, "free_mb": None}


def _svuota_standby_list_in_process() -> bool:
    """Svuota la Standby Memory List via NtSetSystemInformation(MemoryPurgeStandbyList). Richiede privilegi Admin."""
    try:
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        ntdll = ctypes.windll.ntdll

        h_token = ctypes.c_void_p()
        # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY = 0x0028
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0028, ctypes.byref(h_token)):
            return False
        try:
            luid = _LUID()
            if not advapi32.LookupPrivilegeValueW(None, "SeProfileSingleProcessPrivilege", ctypes.byref(luid)):
                return False
            tp = _TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = 0x00000002  # SE_PRIVILEGE_ENABLED
            advapi32.AdjustTokenPrivileges(h_token, False, ctypes.byref(tp), 0, None, None)
        finally:
            kernel32.CloseHandle(h_token)

        # SystemMemoryListInformation = 80, MemoryPurgeStandbyList = 4
        cmd = ctypes.c_int(4)
        status = ntdll.NtSetSystemInformation(80, ctypes.byref(cmd), ctypes.sizeof(cmd))
        return int(status) == 0
    except Exception:
        return False


def pulisci_standby_list_ram(
    consenti_uac: bool = True,
    is_admin_fn=None,
    svuota_fn=None,
    leggi_fn=None,
) -> dict:
    """Svuota la Standby List RAM (stile ISLC): in-process se Admin, oppure via UAC se consentito."""
    admin_check = is_admin_fn or state_store.e_amministratore
    purge = svuota_fn or _svuota_standby_list_in_process
    read_sb = leggi_fn or leggi_memoria_standby

    prima = read_sb()
    if admin_check():
        ok = purge()
        dopo = read_sb()
        if ok:
            prima_mb = prima.get("standby_mb")
            dopo_mb = dopo.get("standby_mb")
            extra = f" ({prima_mb} MB → {dopo_mb} MB)" if (prima_mb is not None and dopo_mb is not None) else ""
            return {"eseguito": True, "messaggio": f"Standby List RAM svuotata (stile ISLC){extra} ●."}
        return {"eseguito": False, "messaggio": "Impossibile svuotare la Standby List RAM."}

    if not consenti_uac:
        return {"eseguito": False, "messaggio": "Pulizia Standby List saltata (richiede privilegi Amministratore/UAC)."}

    parametri = '-c "from modules.islc_memory import _svuota_standby_list_in_process; _svuota_standby_list_in_process()"'
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, parametri, BASE_DIR, 0)
        if ret > 32:
            return {"eseguito": True, "messaggio": "Standby List RAM svuotata (UAC confermato, stile ISLC) ●."}
        return {"eseguito": False, "messaggio": "Pulizia Standby List annullata dall'utente nella finestra UAC ○."}
    except Exception as e:
        return {"eseguito": False, "messaggio": f"Errore durante la pulizia Standby List: {e}"}


def avvia_guardiano_islc(
    is_admin_fn=None,
    leggi_fn=None,
    svuota_fn=None,
    trim_bg_fn=None,
) -> bool:
    """Avvia il guardiano automatico stile ISLC in background (solo se Admin): svuota Standby List oltre soglia con cooldown anti-thrash."""
    global _ISLC_STOP_EVENT, _ISLC_THREAD
    admin_check = is_admin_fn or state_store.e_amministratore
    read_sb = leggi_fn or leggi_memoria_standby
    purge = svuota_fn or _svuota_standby_list_in_process

    if not admin_check():
        return False
    if _ISLC_THREAD is not None and _ISLC_THREAD.is_alive():
        return True
    stop_ev = threading.Event()
    _ISLC_STOP_EVENT = stop_ev

    def _loop_islc():
        ultimo_purge = 0.0
        while not stop_ev.wait(timeout=ISLC_POLL_INTERVAL_SEC):
            try:
                now = time.monotonic()
                if (now - ultimo_purge) < _ISLC_PURGE_COOLDOWN_SEC:
                    continue
                mem = read_sb()
                sb = mem.get("standby_mb")
                fr = mem.get("free_mb")
                sb_thr = int(getattr(_cfg_mod, "ISLC_STANDBY_THRESHOLD_MB", ISLC_STANDBY_THRESHOLD_MB))
                fr_thr = int(getattr(_cfg_mod, "ISLC_FREE_THRESHOLD_MB", ISLC_FREE_THRESHOLD_MB))
                ignore_free = bool(getattr(_cfg_mod, "ISLC_PURGE_IGNORE_FREE_RAM", False))
                should_purge = (
                    sb is not None
                    and sb >= sb_thr
                    and (ignore_free or (fr is not None and fr <= fr_thr))
                )
                if should_purge:
                    if purge():
                        ultimo_purge = time.monotonic()
                        if trim_bg_fn is not None:
                            dopo = read_sb()
                            free_dopo = dopo.get("free_mb")
                            if free_dopo is not None and free_dopo <= 768:
                                try:
                                    trim_bg_fn(min_rss_mb=40)
                                except Exception:
                                    pass
            except Exception:
                pass

    t = threading.Thread(target=_loop_islc, daemon=True)
    _ISLC_THREAD = t
    t.start()
    return True


def ferma_guardiano_islc() -> None:
    """Ferma il guardiano automatico ISLC al ritorno in modalità Balance."""
    global _ISLC_STOP_EVENT, _ISLC_THREAD
    if _ISLC_STOP_EVENT is not None:
        _ISLC_STOP_EVENT.set()
    _ISLC_STOP_EVENT = None
    _ISLC_THREAD = None
