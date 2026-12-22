# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Diagnostica rete in-process (ICMP, gateway, connessioni) e Net Tuning anti-jitter."""

import atexit
import base64
import ctypes
from ctypes import wintypes
import re
import socket
import struct
import subprocess
import sys
import threading
import winreg
import psutil

import config.settings as _cfg_mod
from config.settings import NO_WINDOW, PING_WARN_MS, PROTECTED_PROCESSES
from modules import state_store
from modules.win_gaming_tuning import _imposta_firme_ctypes

_ICMP_LOCK = threading.Lock()
_ICMP_HANDLE = None
_ICMP_IPHLPI = None
_ICMP_ATEXIT_REGISTERED = False

_MMCSS_PROFILE_SUBKEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
_TCPIP_INTERFACES_SUBKEY = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
_NET_GUID_RE = re.compile(
    r"^\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}$"
)
_ADAPTER_NAME_RE = re.compile(r"^[A-Za-z0-9 _.\-()]{1,120}$")
_NET_THROTTLING_DISABLED = 0xFFFFFFFF
_DNS_PRESETS: dict[str, tuple[str, list[str]]] = {
    "cloudflare": ("Cloudflare", ["1.1.1.1", "1.0.0.1"]),
    "google": ("Google", ["8.8.8.8", "8.8.4.4"]),
    "quad9": ("Quad9", ["9.9.9.9", "149.112.112.112"]),
    "opendns": ("OpenDNS", ["208.67.222.222", "208.67.220.220"]),
    "dhcp": ("DHCP (Automatico ISP)", []),
    "auto": ("DHCP (Automatico ISP)", []),
}


def info_rete_attiva() -> dict:
    """Rileva l'interfaccia di rete attiva principale (nome, IPv4, velocità link in Mbps)."""
    try:
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        migliore = None
        for nome, st in stats.items():
            if not st.isup or "loopback" in nome.lower():
                continue
            ipv4_list = [
                a.address for a in addrs.get(nome, [])
                if a.family == socket.AF_INET and not a.address.startswith("169.254.")
            ]
            if ipv4_list:
                info = {"nome": nome, "ip": ipv4_list[0], "link_mbps": st.speed}
                if migliore is None or (st.speed > migliore["link_mbps"]):
                    migliore = info
        if migliore:
            return migliore
    except Exception:
        pass
    return {"nome": "Offline", "ip": "N/D", "link_mbps": 0}


def formatta_velocita_rete(bytes_sec: float) -> str:
    """Formatta byte/s in Mbps o Kbps leggibili."""
    bps = max(bytes_sec, 0.0) * 8.0
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mbps"
    return f"{bps / 1_000:.1f} Kbps"


def _chiudi_icmp_handle() -> None:
    """Chiude l'handle ICMP persistente di iphlpapi.dll all'uscita dal processo."""
    global _ICMP_HANDLE, _ICMP_IPHLPI
    with _ICMP_LOCK:
        if _ICMP_HANDLE and _ICMP_IPHLPI is not None:
            try:
                _ICMP_IPHLPI.IcmpCloseHandle(_ICMP_HANDLE)
            except Exception:
                pass
        _ICMP_HANDLE = None


def _ping_icmp_in_process(host: str, timeout_ms: int = 1000) -> dict | None:
    """Esegue un ping ICMP nativo in-process tramite iphlpapi.dll (IcmpSendEcho) riusando un handle persistente."""
    global _ICMP_HANDLE, _ICMP_IPHLPI, _ICMP_ATEXIT_REGISTERED
    if sys.platform != "win32":
        return None
    try:
        ip_str = socket.gethostbyname(host)
        ip_addr = struct.unpack("<I", socket.inet_aton(ip_str))[0]
        with _ICMP_LOCK:
            iphlp = _ICMP_IPHLPI or ctypes.windll.iphlpapi
            _imposta_firme_ctypes(iphlp.IcmpCreateFile, [], ctypes.c_void_p)
            _imposta_firme_ctypes(iphlp.IcmpCloseHandle, [ctypes.c_void_p], wintypes.BOOL)
            _imposta_firme_ctypes(
                iphlp.IcmpSendEcho,
                [
                    ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16,
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                ],
                ctypes.c_uint32,
            )
            _ICMP_IPHLPI = iphlp
            payload = b"PCAgentAI_ICMP"
            reply_buf = ctypes.create_string_buffer(128)
            for _ in range(2):
                if not _ICMP_HANDLE or _ICMP_HANDLE == ctypes.c_void_p(-1).value:
                    h_new = iphlp.IcmpCreateFile()
                    if not h_new or h_new == ctypes.c_void_p(-1).value:
                        return None
                    _ICMP_HANDLE = h_new
                    if not _ICMP_ATEXIT_REGISTERED:
                        atexit.register(_chiudi_icmp_handle)
                        _ICMP_ATEXIT_REGISTERED = True
                count = iphlp.IcmpSendEcho(
                    _ICMP_HANDLE,
                    ip_addr,
                    payload,
                    len(payload),
                    None,
                    reply_buf,
                    len(reply_buf),
                    int(timeout_ms),
                )
                if count > 0:
                    _addr, status, rtt = struct.unpack_from("<III", reply_buf.raw, 0)
                    if status == 0:
                        stato = "<1 ms" if rtt == 0 else f"{rtt} ms"
                        return {"host": host, "ms": int(rtt), "stato": stato}
                    return {"host": host, "ms": None, "stato": "Timeout"}
                err_code = ctypes.windll.kernel32.GetLastError()
                if err_code in (6, 87):  # ERROR_INVALID_HANDLE / ERROR_INVALID_PARAMETER
                    try:
                        iphlp.IcmpCloseHandle(_ICMP_HANDLE)
                    except Exception:
                        pass
                    _ICMP_HANDLE = None
                    continue
                return {"host": host, "ms": None, "stato": "Timeout"}
            return {"host": host, "ms": None, "stato": "Timeout"}
    except Exception:
        return None


def misura_ping(host: str = "1.1.1.1", icmp_fn=None) -> dict:
    """Misura la latenza di rete (ping in ms) verso un host valido (IcmpSendEcho in-process con fallback ping.exe)."""
    host_clean = str(host).strip()
    if not host_clean or host_clean.startswith(("-", "/")) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host_clean):
        return {"host": host_clean, "ms": None, "stato": "Host non valido"}

    ping_in_proc = icmp_fn or _ping_icmp_in_process
    if getattr(subprocess.check_output, "__module__", "") == "subprocess":
        icmp_res = ping_in_proc(host_clean, timeout_ms=1000)
        if icmp_res is not None:
            return icmp_res

    try:
        out = subprocess.check_output(
            ["ping", "-n", "1", "-w", "1000", host_clean],
            encoding="cp850", errors="ignore", stderr=subprocess.DEVNULL, timeout=3, creationflags=NO_WINDOW
        )
        m = re.search(r"(?:durata|time)\s*([<=])\s*(\d+)\s*ms", out, re.IGNORECASE)
        if m:
            op, val = m.group(1), int(m.group(2))
            stato = f"<{val} ms" if op == "<" else f"{val} ms"
            return {"host": host_clean, "ms": val, "stato": stato}
        return {"host": host_clean, "ms": None, "stato": "Timeout"}
    except Exception:
        return {"host": host_clean, "ms": None, "stato": "N/D"}


class _MIB_IPFORWARDROW(ctypes.Structure):
    """Struttura Win32 MIB_IPFORWARDROW per iphlpapi.GetBestRoute."""

    _fields_ = [
        ("dwForwardDest", ctypes.c_uint32),
        ("dwForwardMask", ctypes.c_uint32),
        ("dwForwardPolicy", ctypes.c_uint32),
        ("dwForwardNextHop", ctypes.c_uint32),
        ("dwForwardIfIndex", ctypes.c_uint32),
        ("dwForwardType", ctypes.c_uint32),
        ("dwForwardProto", ctypes.c_uint32),
        ("dwForwardAge", ctypes.c_uint32),
        ("dwForwardNextHopAS", ctypes.c_uint32),
        ("dwForwardMetric1", ctypes.c_uint32),
        ("dwForwardMetric2", ctypes.c_uint32),
        ("dwForwardMetric3", ctypes.c_uint32),
        ("dwForwardMetric4", ctypes.c_uint32),
        ("dwForwardMetric5", ctypes.c_uint32),
    ]


def _rileva_gateway_via_iphlpapi() -> str | None:
    """Rileva l'IPv4 del gateway predefinito in-process via iphlpapi.GetBestRoute (zero subprocess)."""
    if sys.platform != "win32":
        return None
    try:
        iphlpapi = ctypes.windll.iphlpapi
        row = _MIB_IPFORWARDROW()
        if iphlpapi.GetBestRoute(0, 0, ctypes.byref(row)) != 0:
            return None
        gw = socket.inet_ntoa(struct.pack("<I", row.dwForwardNextHop))
        if gw and gw != "0.0.0.0":  # nosec B104
            return gw
    except Exception:
        pass
    return None


def _rileva_gateway_predefinito(get_best_route_fn=None) -> str | None:
    """Rileva dinamicamente l'IPv4 del gateway/router predefinito (GetBestRoute in-process con fallback route)."""
    if getattr(subprocess.check_output, "__module__", "") == "subprocess":
        gw = (get_best_route_fn or _rileva_gateway_via_iphlpapi)()
        if gw:
            return gw
    try:
        out = subprocess.check_output(
            ["route", "print", "0.0.0.0"],  # nosec B104
            encoding="cp850",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=4,
            creationflags=NO_WINDOW,
        )
        for riga in out.splitlines():
            parti = riga.split()
            if len(parti) >= 3 and parti[0] == "0.0.0.0" and parti[1] == "0.0.0.0":  # nosec B104
                gw = parti[2].strip()
                if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", gw) and gw != "0.0.0.0":  # nosec B104
                    return gw
    except Exception:
        pass
    return None


def _ping_multiplo(host: str, count: int = 4, icmp_fn=None) -> dict:
    """Esegue 'count' ping verso un host validato e calcola min/avg/max, jitter e packet loss (%)."""
    host_clean = str(host or "").strip()
    if not host_clean or host_clean.startswith(("-", "/")) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host_clean):
        return {
            "host": host_clean, "campioni_ms": [], "min_ms": None, "avg_ms": None,
            "max_ms": None, "jitter_ms": None, "packet_loss_pct": 100.0, "stato": "Host non valido",
        }
    n = max(1, min(int(count), 6))
    ping_in_proc = icmp_fn or _ping_icmp_in_process

    if getattr(subprocess.check_output, "__module__", "") == "subprocess" and sys.platform == "win32":
        campioni_icmp: list[int] = []
        for _ in range(n):
            res_p = ping_in_proc(host_clean, timeout_ms=1000)
            if res_p and isinstance(res_p.get("ms"), int):
                campioni_icmp.append(res_p["ms"])
        if campioni_icmp or _ICMP_HANDLE is not None:
            loss_pct = round(max(0, n - len(campioni_icmp)) / n * 100.0, 1)
            if not campioni_icmp:
                return {
                    "host": host_clean, "campioni_ms": [], "min_ms": None, "avg_ms": None,
                    "max_ms": None, "jitter_ms": None, "packet_loss_pct": 100.0, "stato": "Timeout",
                }
            diffs = [abs(campioni_icmp[i] - campioni_icmp[i - 1]) for i in range(1, len(campioni_icmp))]
            return {
                "host": host_clean,
                "campioni_ms": campioni_icmp,
                "min_ms": min(campioni_icmp),
                "avg_ms": round(sum(campioni_icmp) / len(campioni_icmp), 1),
                "max_ms": max(campioni_icmp),
                "jitter_ms": round(sum(diffs) / len(diffs), 1) if diffs else 0.0,
                "packet_loss_pct": loss_pct,
                "stato": "OK",
            }
    try:
        out = subprocess.check_output(
            ["ping", "-n", str(n), "-w", "1000", host_clean],
            encoding="cp850",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=n * 2 + 2,
            creationflags=NO_WINDOW,
        )
        campioni = [int(m.group(1)) for m in re.finditer(r"(?:durata|time)\s*[<=]\s*(\d+)\s*ms", out, re.IGNORECASE)]
        ricevuti = len(campioni)
        loss_pct = round(max(0, n - ricevuti) / n * 100.0, 1)
        if not campioni:
            return {
                "host": host_clean, "campioni_ms": [], "min_ms": None, "avg_ms": None,
                "max_ms": None, "jitter_ms": None, "packet_loss_pct": 100.0, "stato": "Timeout",
            }
        diffs = [abs(campioni[i] - campioni[i - 1]) for i in range(1, len(campioni))]
        jitter = round(sum(diffs) / len(diffs), 1) if diffs else 0.0
        avg_ms = round(sum(campioni) / len(campioni), 1)
        return {
            "host": host_clean,
            "campioni_ms": campioni,
            "min_ms": min(campioni),
            "avg_ms": avg_ms,
            "max_ms": max(campioni),
            "jitter_ms": jitter,
            "packet_loss_pct": loss_pct,
            "stato": "OK",
        }
    except Exception:
        return {
            "host": host_clean, "campioni_ms": [], "min_ms": None, "avg_ms": None,
            "max_ms": None, "jitter_ms": None, "packet_loss_pct": 100.0, "stato": "N/D",
        }


def analizza_processi_rete(top_n: int = 10, info_rete_fn=None, system_procs: set[str] | frozenset[str] | None = None) -> dict:
    """Elenca i processi attivi con il maggior numero di connessioni di rete (ESTABLISHED e totali)."""
    net_info_fn = info_rete_fn or info_rete_attiva
    sys_prot = system_procs or frozenset()
    try:
        limite = max(1, min(int(top_n), 25))
    except (TypeError, ValueError):
        limite = 10

    aggregati: dict[int, dict] = {}
    totale_connessioni = 0
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError):
        return {
            "rete": net_info_fn(),
            "totale_connessioni": 0,
            "processi_rete": [],
            "avviso": "Permessi insufficienti per leggere tutte le connessioni di rete.",
        }

    for c in conns:
        pid = getattr(c, "pid", None)
        if not pid:
            continue
        raddr = getattr(c, "raddr", None)
        stato_conn = str(getattr(c, "status", "") or "").upper()
        if not raddr and stato_conn != "ESTABLISHED":
            continue
        totale_connessioni += 1
        entry = aggregati.get(pid)
        if entry is None:
            try:
                nome = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                nome = f"PID {pid}"
            entry = {
                "pid": pid,
                "name": nome,
                "connessioni_totali": 0,
                "established": 0,
                "remote_hosts": [],
                "protetto": nome.lower() in PROTECTED_PROCESSES or nome.lower() in sys_prot,
            }
            aggregati[pid] = entry
        entry["connessioni_totali"] += 1
        if stato_conn == "ESTABLISHED":
            entry["established"] += 1
        if raddr:
            ip_rem = getattr(raddr, "ip", None) or (raddr[0] if isinstance(raddr, tuple) and raddr else None)
            if ip_rem and ip_rem not in entry["remote_hosts"] and len(entry["remote_hosts"]) < 3:
                entry["remote_hosts"].append(str(ip_rem))

    ordinati = sorted(
        aggregati.values(),
        key=lambda x: (x["established"], x["connessioni_totali"]),
        reverse=True,
    )[:limite]
    return {
        "rete": net_info_fn(),
        "totale_connessioni": totale_connessioni,
        "processi_rete": ordinati,
    }


def diagnostica_latenza_rete(
    host_esterno: str = "1.1.1.1",
    gateway_fn=None,
    ping_multiplo_fn=None,
    stato_net_fn=None,
    info_rete_fn=None,
) -> dict:
    """Diagnostica completa del lag: confronta ping/jitter/packet loss verso router locale e host esterno, più stato Net Tuning."""
    host_clean = str(host_esterno or "1.1.1.1").strip()
    if not host_clean or host_clean.startswith(("-", "/")) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host_clean):
        return {"errore": "Host esterno non valido."}

    gw = (gateway_fn or _rileva_gateway_predefinito)()
    ping_multi = ping_multiplo_fn or _ping_multiplo
    ping_gw = ping_multi(gw, count=4) if gw else None
    ping_ext = ping_multi(host_clean, count=4)
    net_opt = (stato_net_fn or stato_ottimizzazione_rete)()
    net_info = (info_rete_fn or info_rete_attiva)()

    gw_instabile = bool(
        ping_gw and (
            (ping_gw["avg_ms"] is not None and ping_gw["avg_ms"] >= 15)
            or (ping_gw["jitter_ms"] is not None and ping_gw["jitter_ms"] >= 10)
            or ping_gw["packet_loss_pct"] > 0
        )
    )
    ext_instabile = bool(
        (ping_ext["avg_ms"] is not None and ping_ext["avg_ms"] >= getattr(_cfg_mod, "PING_WARN_MS", PING_WARN_MS))
        or (ping_ext["jitter_ms"] is not None and ping_ext["jitter_ms"] >= 20)
        or ping_ext["packet_loss_pct"] > 0
    )

    if gw_instabile:
        diagnosi = (
            "Problema locale rilevato (PC / Wi-Fi / cavo / router): latenza, jitter o perdita pacchetti "
            "già elevati verso il gateway locale."
        )
    elif ext_instabile:
        diagnosi = (
            "Problema esterno / saturazione linea (ISP o bufferbloat): il router locale risponde velocemente, "
            "ma la latenza/jitter o packet loss sono elevati verso Internet."
        )
    elif ping_ext["avg_ms"] is None:
        diagnosi = "Impossibile raggiungere l'host esterno (connessione assente o ICMP bloccato)."
    else:
        diagnosi = "Latenza e jitter nella norma sia verso il router locale che verso Internet."

    return {
        "rete": net_info,
        "gateway": ping_gw,
        "esterno": ping_ext,
        "net_tuning": net_opt,
        "diagnosi": diagnosi,
    }


def _valida_guid_rete(guid: str) -> bool:
    """Valida rigorosamente un GUID di interfaccia di rete Windows contro command injection."""
    return isinstance(guid, str) and bool(_NET_GUID_RE.match(guid.strip()))


def _leggi_mmcss_dword(nome_valore: str) -> int | None:
    """Legge un DWORD dalla chiave HKLM MMCSS SystemProfile senza UAC."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MMCSS_PROFILE_SUBKEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, nome_valore)
            return int(val) & 0xFFFFFFFF
    except (FileNotFoundError, OSError, ValueError, TypeError):
        return None


def _trova_guid_interfacce_rete_attive() -> list[str]:
    """Rileva dinamicamente i GUID delle interfacce TCP/IP con IP valido (escluse 0.0.0.0 e 169.254.*)."""
    guids: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _TCPIP_INTERFACES_SUBKEY, 0, winreg.KEY_READ) as root_key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root_key, idx)
                except OSError:
                    break
                idx += 1
                if not _valida_guid_rete(sub_name):
                    continue
                try:
                    with winreg.OpenKey(root_key, sub_name, 0, winreg.KEY_READ) as iface_key:
                        ip_val = ""
                        for field in ("DhcpIPAddress", "IPAddress"):
                            try:
                                raw, _ = winreg.QueryValueEx(iface_key, field)
                                if isinstance(raw, list):
                                    cand = next((str(x).strip() for x in raw if str(x).strip()), "")
                                else:
                                    cand = str(raw or "").strip()
                                if cand and cand != "0.0.0.0" and not cand.startswith("169.254."):  # nosec B104
                                    ip_val = cand
                                    break
                            except FileNotFoundError:
                                continue
                        if ip_val:
                            guids.append(sub_name)
                except OSError:
                    continue
    except OSError:
        pass
    return guids


def _leggi_nagle_interfaccia(guid: str) -> tuple[int | None, int | None]:
    """Legge (TcpAckFrequency, TCPNoDelay) per un GUID interfaccia validato."""
    if not _valida_guid_rete(guid):
        return None, None
    ack_val: int | None = None
    nodelay_val: int | None = None
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, f"{_TCPIP_INTERFACES_SUBKEY}\\{guid}", 0, winreg.KEY_READ
        ) as key:
            for field, is_ack in (("TcpAckFrequency", True), ("TCPNoDelay", False)):
                try:
                    val, _ = winreg.QueryValueEx(key, field)
                    if is_ack:
                        ack_val = int(val)
                    else:
                        nodelay_val = int(val)
                except (FileNotFoundError, ValueError, TypeError):
                    pass
    except OSError:
        pass
    return ack_val, nodelay_val


def stato_ottimizzazione_rete(leggi_mmcss_fn=None, trova_guid_fn=None, leggi_nagle_fn=None) -> dict:
    """Restituisce lo stato delle ottimizzazioni di rete anti-jitter (NetworkThrottlingIndex + Nagle)."""
    read_mmcss = leggi_mmcss_fn or _leggi_mmcss_dword
    find_guids = trova_guid_fn or _trova_guid_interfacce_rete_attive
    read_nagle = leggi_nagle_fn or _leggi_nagle_interfaccia

    throt_val = read_mmcss("NetworkThrottlingIndex")
    resp_val = read_mmcss("SystemResponsiveness")
    throttling_off = throt_val == _NET_THROTTLING_DISABLED

    interfacce = find_guids()
    if interfacce:
        nagle_off = all(read_nagle(g) == (1, 1) for g in interfacce)
    else:
        nagle_off = False

    attivo = throttling_off and (nagle_off or not interfacce)
    return {
        "attivo": attivo,
        "throttling_off": throttling_off,
        "nagle_off": nagle_off,
        "network_throttling_index": throt_val,
        "system_responsiveness": resp_val,
        "interfacce": interfacce,
    }


def ha_ottimizzazione_rete_attiva(load_state_fn=None) -> bool:
    """True se risulta salvato uno snapshot di Net Tuning applicato da PC Agent AI."""
    stato = (load_state_fn or (lambda: state_store.carica_json_file(_cfg_mod.GAMING_STATE_FILE)))()
    return isinstance(stato.get("net_tuning_snapshot"), dict) and bool(stato["net_tuning_snapshot"])


def _prepara_comandi_ottimizzazione_rete(
    attiva: bool,
    load_state_fn=None,
    leggi_mmcss_fn=None,
    trova_guid_fn=None,
    leggi_nagle_fn=None,
) -> tuple[list[str], dict]:
    """Costruisce i comandi PowerShell/reg.exe sicuri per attivare o ripristinare il Net Tuning."""
    stato = (load_state_fn or (lambda: state_store.carica_json_file(_cfg_mod.GAMING_STATE_FILE)))()
    read_mmcss = leggi_mmcss_fn or _leggi_mmcss_dword
    find_guids = trova_guid_fn or _trova_guid_interfacce_rete_attive
    read_nagle = leggi_nagle_fn or _leggi_nagle_interfaccia
    comandi: list[str] = []

    if attiva:
        snap_esistente = stato.get("net_tuning_snapshot")
        if isinstance(snap_esistente, dict) and snap_esistente:
            snapshot = dict(snap_esistente)
        else:
            interfacce = find_guids()
            iface_snap: dict[str, dict[str, int | None]] = {}
            for g in interfacce:
                ack_v, nd_v = read_nagle(g)
                iface_snap[g] = {"TcpAckFrequency": ack_v, "TCPNoDelay": nd_v}
            snapshot = {
                "NetworkThrottlingIndex": read_mmcss("NetworkThrottlingIndex"),
                "SystemResponsiveness": read_mmcss("SystemResponsiveness"),
                "interfaces": iface_snap,
            }

        comandi.append(
            f"reg.exe add 'HKLM\\{_MMCSS_PROFILE_SUBKEY}' "
            f"/v NetworkThrottlingIndex /t REG_DWORD /d {_NET_THROTTLING_DISABLED} /f | Out-Null"
        )
        comandi.append(
            f"reg.exe add 'HKLM\\{_MMCSS_PROFILE_SUBKEY}' "
            "/v SystemResponsiveness /t REG_DWORD /d 0 /f | Out-Null"
        )
        for guid in (snapshot.get("interfaces") or {}).keys():
            if not _valida_guid_rete(guid):
                continue
            comandi.append(
                f"reg.exe add 'HKLM\\{_TCPIP_INTERFACES_SUBKEY}\\{guid}' "
                "/v TcpAckFrequency /t REG_DWORD /d 1 /f | Out-Null"
            )
            comandi.append(
                f"reg.exe add 'HKLM\\{_TCPIP_INTERFACES_SUBKEY}\\{guid}' "
                "/v TCPNoDelay /t REG_DWORD /d 1 /f | Out-Null"
            )
        comandi.append(
            "Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' } | "
            "ForEach-Object { "
            "Disable-NetAdapterPowerManagement -Name $_.Name -ErrorAction SilentlyContinue; "
            "Set-NetAdapterAdvancedProperty -Name $_.Name "
            "-RegistryKeyword '*EEE','EEE','AdvancedEEE','GreenEthernet','PowerSavingMode','UltraLowPowerMode','*InterruptModeration' "
            "-RegistryValue 0 -NoRestart -ErrorAction SilentlyContinue }"
        )
        return comandi, snapshot

    # Ripristino ai valori salvati (o default sicuri di Windows: Throttling=10, SystemResponsiveness=20)
    snapshot = stato.get("net_tuning_snapshot") if isinstance(stato.get("net_tuning_snapshot"), dict) else {}
    orig_throt = snapshot.get("NetworkThrottlingIndex")
    orig_throt_val = int(orig_throt) if isinstance(orig_throt, int) and 0 <= orig_throt <= _NET_THROTTLING_DISABLED else 10
    orig_resp = snapshot.get("SystemResponsiveness")
    orig_resp_val = int(orig_resp) if isinstance(orig_resp, int) and 0 <= orig_resp <= 100 else 20

    comandi.append(
        f"reg.exe add 'HKLM\\{_MMCSS_PROFILE_SUBKEY}' "
        f"/v NetworkThrottlingIndex /t REG_DWORD /d {orig_throt_val} /f | Out-Null"
    )
    comandi.append(
        f"reg.exe add 'HKLM\\{_MMCSS_PROFILE_SUBKEY}' "
        f"/v SystemResponsiveness /t REG_DWORD /d {orig_resp_val} /f | Out-Null"
    )

    iface_map = snapshot.get("interfaces") if isinstance(snapshot.get("interfaces"), dict) else {}
    if not iface_map:
        iface_map = {g: {"TcpAckFrequency": None, "TCPNoDelay": None} for g in find_guids()}

    for guid, vals in iface_map.items():
        if not _valida_guid_rete(guid):
            continue
        vals_dict = vals if isinstance(vals, dict) else {}
        for field in ("TcpAckFrequency", "TCPNoDelay"):
            prev = vals_dict.get(field)
            if isinstance(prev, int) and 0 <= prev <= 255:
                comandi.append(
                    f"reg.exe add 'HKLM\\{_TCPIP_INTERFACES_SUBKEY}\\{guid}' "
                    f"/v {field} /t REG_DWORD /d {prev} /f | Out-Null"
                )
            else:
                comandi.append(
                    f"reg.exe delete 'HKLM\\{_TCPIP_INTERFACES_SUBKEY}\\{guid}' "
                    f"/v {field} /f 2>$null | Out-Null"
                )

    comandi.append(
        "Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' } | "
        "ForEach-Object { "
        "Enable-NetAdapterPowerManagement -Name $_.Name -ErrorAction SilentlyContinue; "
        "Set-NetAdapterAdvancedProperty -Name $_.Name "
        "-RegistryKeyword '*InterruptModeration' -RegistryValue 1 -NoRestart -ErrorAction SilentlyContinue }"
    )
    return comandi, snapshot


def attiva_ottimizzazione_rete(
    prepara_fn=None,
    exec_elevated_fn=None,
    load_state_fn=None,
    save_state_fn=None,
    invalidate_cache_fn=None,
) -> str:
    """Attiva Net Tuning (No Network Throttling, Nagle OFF, NIC Power Saving/EEE OFF) con 1 solo UAC o 0 se Admin."""
    comandi, snapshot = (prepara_fn or _prepara_comandi_ottimizzazione_rete)(attiva=True)
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    run_elev = exec_elevated_fn or state_store.esegui_comando_elevato
    try:
        ok, usato_uac, dettaglio = run_elev(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            stato = (load_state_fn or (lambda: state_store.carica_json_file(_cfg_mod.GAMING_STATE_FILE)))()
            stato["net_tuning_snapshot"] = snapshot
            (save_state_fn or (lambda s: state_store.salva_json_file(_cfg_mod.GAMING_STATE_FILE, s, rimuovi_se_vuoto=True)))(stato)
            if invalidate_cache_fn:
                invalidate_cache_fn()
            n_if = len(snapshot.get("interfaces") or {})
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return (
                f"Net Tuning attivato ({tag}): NetworkThrottlingIndex OFF, SystemResponsiveness=0, "
                f"Nagle OFF su {n_if} interfacce e risparmio energetico/EEE NIC disabilitato ●."
            )
        if usato_uac:
            return "Attivazione Net Tuning annullata dall'utente nella finestra UAC ○."
        return f"Errore durante l'attivazione del Net Tuning: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante l'attivazione del Net Tuning: {exc}"


def ripristina_ottimizzazione_rete(
    prepara_fn=None,
    exec_elevated_fn=None,
    load_state_fn=None,
    save_state_fn=None,
    invalidate_cache_fn=None,
) -> str:
    """Ripristina le impostazioni di rete Windows originali (NetworkThrottling, Nagle, NIC Power Management)."""
    comandi, _ = (prepara_fn or _prepara_comandi_ottimizzazione_rete)(attiva=False)
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    run_elev = exec_elevated_fn or state_store.esegui_comando_elevato
    try:
        ok, usato_uac, dettaglio = run_elev(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            stato = (load_state_fn or (lambda: state_store.carica_json_file(_cfg_mod.GAMING_STATE_FILE)))()
            if "net_tuning_snapshot" in stato:
                stato.pop("net_tuning_snapshot", None)
                (save_state_fn or (lambda s: state_store.salva_json_file(_cfg_mod.GAMING_STATE_FILE, s, rimuovi_se_vuoto=True)))(stato)
            if invalidate_cache_fn:
                invalidate_cache_fn()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return f"Net Tuning ripristinato ai valori Windows predefiniti ({tag}) ○."
        if usato_uac:
            return "Ripristino Net Tuning annullato dall'utente nella finestra UAC."
        return f"Errore durante il ripristino del Net Tuning: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante il ripristino del Net Tuning: {exc}"


def svuota_cache_dns() -> str:
    """Svuota la cache locale del resolver DNS di Windows (ipconfig /flushdns, zero UAC)."""
    try:
        res = subprocess.run(
            ["ipconfig.exe", "/flushdns"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=10,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0:
            return "Cache DNS locale svuotata correttamente (ipconfig /flushdns) ●."
        err = (res.stderr or res.stdout or "").strip() or f"codice {res.returncode}"
        return f"Errore svuotamento cache DNS: {err}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Errore svuotamento cache DNS: {exc}"


def _leggi_dns_da_registro(guid: str) -> list[str] | None:
    """Legge i server DNS IPv4 configurati su un GUID interfaccia da Registro Windows (zero subprocess)."""
    if sys.platform != "win32" or not guid or not _NET_GUID_RE.fullmatch(guid):
        return None
    subkey = f"{_TCPIP_INTERFACES_SUBKEY}\\{guid}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as key:
            raw = ""
            for val_name in ("NameServer", "DhcpNameServer"):
                try:
                    val, _ = winreg.QueryValueEx(key, val_name)
                    if isinstance(val, str) and val.strip():
                        raw = val.strip()
                        break
                except OSError:
                    continue
            if not raw:
                return []
            return [
                tok
                for tok in re.split(r"[\s,;]+", raw)
                if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", tok)
            ]
    except OSError:
        return None


def stato_dns_attivo(info_rete_fn=None, trova_guid_fn=None) -> dict:
    """Legge i server DNS IPv4 configurati sull'interfaccia di rete attiva (winreg zero-subprocess con fallback)."""
    rete = (info_rete_fn or info_rete_attiva)()
    nome = str(rete.get("nome") or "Offline").strip()
    if nome == "Offline" or not _ADAPTER_NAME_RE.fullmatch(nome):
        return {"ok": False, "interfaccia": nome, "dns": [], "messaggio": "Nessuna interfaccia di rete attiva valida."}

    if getattr(subprocess.check_output, "__module__", "") == "subprocess" and sys.platform == "win32":
        guids = trova_guid_fn() if trova_guid_fn is not None else _trova_guid_interfacce_rete_attive()
        guid = guids[0] if isinstance(guids, list) and guids else (guids if isinstance(guids, str) else None)
        if guid:
            dns_reg = _leggi_dns_da_registro(guid)
            if dns_reg is not None:
                dns_str = ", ".join(dns_reg) if dns_reg else "Automatico (DHCP)"
                return {"ok": True, "interfaccia": nome, "dns": dns_reg, "messaggio": f"DNS su '{nome}': {dns_str}"}

    ps_script = (
        f"(Get-DnsClientServerAddress -InterfaceAlias '{nome}' -AddressFamily IPv4 "
        "-ErrorAction SilentlyContinue).ServerAddresses"
    )
    b64 = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-EncodedCommand", b64],
            encoding="utf-8",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=NO_WINDOW,
        ).strip()
        dns_list = [r.strip() for r in out.splitlines() if r.strip()]
        dns_str = ", ".join(dns_list) if dns_list else "Automatico (DHCP)"
        return {"ok": True, "interfaccia": nome, "dns": dns_list, "messaggio": f"DNS su '{nome}': {dns_str}"}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "interfaccia": nome, "dns": [], "messaggio": f"Impossibile leggere i DNS: {exc}"}


def imposta_dns_rapido(
    preset: str = "cloudflare",
    flush_dns: bool = True,
    info_rete_fn=None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Imposta rapidamente un preset DNS sicuro ('cloudflare', 'google', 'quad9', 'opendns', 'dhcp') sulla NIC attiva."""
    key = str(preset or "").strip().lower()
    if key not in _DNS_PRESETS:
        validi = ", ".join(("cloudflare", "google", "quad9", "opendns", "dhcp"))
        return f"Preset DNS non valido: '{preset}'. Usa uno tra: {validi}."

    rete = (info_rete_fn or info_rete_attiva)()
    nome = str(rete.get("nome") or "Offline").strip()
    if nome == "Offline":
        return "Impossibile cambiare DNS: nessuna connessione di rete attiva rilevata."
    if not _ADAPTER_NAME_RE.fullmatch(nome):
        return f"Nome interfaccia di rete non valido per il cambio DNS: '{nome}'."

    label, servers = _DNS_PRESETS[key]
    if servers:
        addr_ps = ",".join(f"'{ip}'" for ip in servers)
        ps_cmd = f"Set-DnsClientServerAddress -InterfaceAlias '{nome}' -ServerAddresses @({addr_ps}) -ErrorAction Stop"
    else:
        ps_cmd = f"Set-DnsClientServerAddress -InterfaceAlias '{nome}' -ResetServerAddresses -ErrorAction Stop"
    if flush_dns:
        ps_cmd += "; ipconfig.exe /flushdns | Out-Null"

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
        return f"Errore cambio DNS: {exc}"

    if ok:
        tag = "1 UAC" if usato_uac else "Admin, zero UAC"
        ip_info = f" ({', '.join(servers)})" if servers else ""
        flush_nota = " + Flush DNS" if flush_dns else ""
        return f"DNS impostati su {label}{ip_info} per '{nome}'{flush_nota} ({tag}) ●."
    if usato_uac and dettaglio == "annullato":
        return "Cambio DNS annullato nella finestra UAC."
    return f"Errore durante il cambio DNS: {dettaglio or 'comando fallito'}"
