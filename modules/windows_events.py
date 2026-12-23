# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Lettura sicura degli Event Log di Windows e diagnostica sospensione/schermo."""

import base64
from datetime import datetime, timezone
import json
import re
import subprocess

from config.settings import NO_WINDOW
from modules.storage_tools import maschera_percorso_utente

_POWERSHELL_EXE = "powershell.exe"
_POWERCFG_EXE = "powercfg.exe"
_PS_ENCODED_FLAG = "-EncodedCommand"
_UNKNOWN_STR = "N/D"

REGISTRI_SUPPORTATI: dict[str, tuple[str, ...]] = {
    "System": ("System",),
    "Application": ("Application",),
    "All": ("System", "Application"),
}

LIVELLI_SUPPORTATI: dict[str, tuple[int, ...]] = {
    "Critical": (1,),
    "Error": (2,),
    "Warning": (3,),
    "Critical,Error": (1, 2),
    "All": (1, 2, 3),
}

_LEVEL_NAME_MAP: dict[int, str] = {
    1: "Critical",
    2: "Error",
    3: "Warning",
    4: "Information",
}

CATEGORIE_DIAGNOSTICA: dict[str, str] = {
    "tutti": "Tutti gli eventi",
    "power_sleep": "Sospensione, Schermo & Alimentazione",
    "gpu_display": "GPU, Driver Video & DWM",
    "disk_storage": "Dischi, NVMe & Filesystem",
    "app_crash": "Crash Applicazioni & .NET",
}

_POWER_PROVIDERS = frozenset({
    "microsoft-windows-kernel-power",
    "microsoft-windows-power-troubleshooter",
    "microsoft-windows-kernel-general",
    "microsoft-windows-whea-logger",
    "eventlog",
    "bugcheck",
    "user32",
    "display",
    "nvlddmkm",
    "amdkmdag",
    "amdwddmg",
    "igfx",
    "dwm",
    "desktop window manager",
    "dxgkrnl",
})
_POWER_EVENT_IDS = frozenset({1, 41, 42, 107, 109, 506, 507, 1001, 1074, 4101, 6008})

_GPU_PROVIDERS = frozenset({
    "display",
    "nvlddmkm",
    "amdkmdag",
    "amdwddmg",
    "igfx",
    "dwm",
    "desktop window manager",
    "dxgkrnl",
    "microsoft-windows-windowsupdateclient",
    "microsoft-windows-userpnp",
    "microsoft-windows-kernel-pnp",
})

_DISK_PROVIDERS = frozenset({
    "disk",
    "stornvme",
    "storahci",
    "ntfs",
    "volmgr",
    "partmgr",
    "microsoft-windows-ntfs",
})

_APP_CRASH_PROVIDERS = frozenset({
    "application error",
    "windows error reporting",
    ".net runtime",
    "application hang",
})

_PS_JSON_DATE_RE = re.compile(r"/Date\((\d+)\)/")
_POWERCFG_HEX_RE = re.compile(r":\s*0x([0-9a-fA-F]+)")
_POWERCFG_SCHEME_RE = re.compile(r"GUID.*?:\s*([0-9a-fA-F-]+)\s*\(([^)]+)\)")


def _encode_ps_script(script: str) -> str:
    """Codifica uno script PowerShell in UTF-16LE base64 per -EncodedCommand."""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _normalizza_registro(registro: str) -> tuple[str, tuple[str, ...]]:
    """Valida e normalizza il nome del registro Windows tramite allowlist."""
    chiave = str(registro or "System").strip().lower()
    mappa = {
        "system": ("System", REGISTRI_SUPPORTATI["System"]),
        "application": ("Application", REGISTRI_SUPPORTATI["Application"]),
        "all": ("All", REGISTRI_SUPPORTATI["All"]),
        "system + app": ("All", REGISTRI_SUPPORTATI["All"]),
    }
    return mappa.get(chiave, ("System", REGISTRI_SUPPORTATI["System"]))


def _normalizza_livello(livello: str) -> tuple[str, tuple[int, ...]]:
    """Valida e normalizza il livello eventi tramite allowlist."""
    chiave = str(livello or "Critical,Error").strip().lower()
    mappa = {
        "critical": ("Critical", LIVELLI_SUPPORTATI["Critical"]),
        "solo critical": ("Critical", LIVELLI_SUPPORTATI["Critical"]),
        "error": ("Error", LIVELLI_SUPPORTATI["Error"]),
        "solo error": ("Error", LIVELLI_SUPPORTATI["Error"]),
        "warning": ("Warning", LIVELLI_SUPPORTATI["Warning"]),
        "critical,error": ("Critical,Error", LIVELLI_SUPPORTATI["Critical,Error"]),
        "critical + error": ("Critical,Error", LIVELLI_SUPPORTATI["Critical,Error"]),
        "all": ("All", LIVELLI_SUPPORTATI["All"]),
        "critical + error + warning": ("All", LIVELLI_SUPPORTATI["All"]),
    }
    return mappa.get(chiave, ("Critical,Error", LIVELLI_SUPPORTATI["Critical,Error"]))


def _normalizza_ore(ore: int) -> int:
    """Limita la finestra temporale tra 1 e 720 ore (30 giorni)."""
    try:
        val = int(ore)
    except (TypeError, ValueError):
        return 24
    return max(1, min(val, 720))


def _normalizza_limite(limite: int) -> int:
    """Limita il numero massimo di eventi restituiti tra 1 e 200."""
    try:
        val = int(limite)
    except (TypeError, ValueError):
        return 80
    return max(1, min(val, 200))


def _normalizza_categoria(categoria: str) -> str:
    """Valida la categoria diagnostica tramite allowlist."""
    cat = str(categoria or "tutti").strip().lower()
    return cat if cat in CATEGORIE_DIAGNOSTICA else "tutti"


def _formatta_data_ps(valore) -> str:
    """Converte timestamp PowerShell (/Date(ms)/ o ISO) in stringa leggibile locale."""
    if not valore:
        return _UNKNOWN_STR
    testo = str(valore).strip()
    match = _PS_JSON_DATE_RE.search(testo)
    if match:
        ms = int(match.group(1))
        dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return testo[:19].replace("T", " ")


def _normalizza_record_evento(raw: dict) -> dict:
    """Normalizza un singolo evento JSON restituito da Get-WinEvent."""
    level_raw = raw.get("Level")
    try:
        level_num = int(level_raw)
    except (TypeError, ValueError):
        level_num = 0
    level_name = _LEVEL_NAME_MAP.get(level_num, str(raw.get("LevelDisplayName") or _UNKNOWN_STR))

    try:
        event_id = int(raw.get("Id", 0))
    except (TypeError, ValueError):
        event_id = 0

    msg = str(raw.get("Message") or "").strip()
    if msg:
        msg = maschera_percorso_utente(msg)
    else:
        msg = "(Nessun dettaglio messaggio disponibile)"

    return {
        "time": _formatta_data_ps(raw.get("TimeCreated")),
        "level": level_name,
        "level_num": level_num,
        "log_name": str(raw.get("LogName") or _UNKNOWN_STR),
        "provider": str(raw.get("ProviderName") or _UNKNOWN_STR),
        "id": event_id,
        "message": msg,
    }


def _corrisponde_categoria(evento: dict, categoria: str) -> bool:
    """Verifica se un evento normalizzato appartiene alla categoria diagnostica scelta."""
    if categoria == "tutti":
        return True
    prov = evento.get("provider", "").lower()
    eid = evento.get("id", 0)
    if categoria == "power_sleep":
        return prov in _POWER_PROVIDERS or eid in _POWER_EVENT_IDS
    if categoria == "gpu_display":
        return prov in _GPU_PROVIDERS or eid == 4101
    if categoria == "disk_storage":
        return prov in _DISK_PROVIDERS
    if categoria == "app_crash":
        return prov in _APP_CRASH_PROVIDERS or eid in {1000, 1001, 1002}
    return True


def _costruisci_script_win_event(
    logs: tuple[str, ...],
    levels: tuple[int, ...],
    ore: int,
    fetch_limit: int,
) -> str:
    """Genera lo script PowerShell sicuro (solo parametri da allowlist/int)."""
    logs_ps = ", ".join(f"'{name}'" for name in logs)
    levels_ps = ", ".join(str(lvl) for lvl in levels)
    return (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        f"$since = (Get-Date).AddHours(-{ore})\n"
        f"$filter = @{{LogName=@({logs_ps}); Level=@({levels_ps}); StartTime=$since}}\n"
        f"$ev = @(Get-WinEvent -FilterHashtable $filter -MaxEvents {fetch_limit} | "
        "Select-Object TimeCreated, Level, LevelDisplayName, LogName, ProviderName, Id, Message)\n"
        "$ev | ConvertTo-Json -Compress -Depth 3\n"
    )


def leggi_eventi_windows(
    registro: str = "System",
    livello: str = "Critical,Error",
    ore: int = 24,
    categoria: str = "tutti",
    limite: int = 80,
) -> dict:
    """Interroga i registri eventi di Windows in sola lettura restituendo eventi normalizzati."""
    reg_label, logs = _normalizza_registro(registro)
    lvl_label, levels = _normalizza_livello(livello)
    ore_norm = _normalizza_ore(ore)
    lim_norm = _normalizza_limite(limite)
    cat_norm = _normalizza_categoria(categoria)

    fetch_limit = min(500, lim_norm * 3) if cat_norm != "tutti" else lim_norm
    script = _costruisci_script_win_event(logs, levels, ore_norm, fetch_limit)

    try:
        res = subprocess.run(
            [_POWERSHELL_EXE, "-NoProfile", "-NonInteractive", _PS_ENCODED_FLAG, _encode_ps_script(script)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "ok": False,
            "errore": f"Impossibile interrogare Windows Event Log: {exc}",
            "eventi": [],
            "conteggi": {},
            "filtri": {"registro": reg_label, "livello": lvl_label, "ore": ore_norm, "categoria": cat_norm},
        }

    stdout = (res.stdout or "").strip()
    if not stdout:
        return {
            "ok": True,
            "errore": "",
            "eventi": [],
            "conteggi": {"Critical": 0, "Error": 0, "Warning": 0},
            "filtri": {"registro": reg_label, "livello": lvl_label, "ore": ore_norm, "categoria": cat_norm},
        }

    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "errore": f"Risposta Event Log non valida: {exc}",
            "eventi": [],
            "conteggi": {},
            "filtri": {"registro": reg_label, "livello": lvl_label, "ore": ore_norm, "categoria": cat_norm},
        }

    raw_list = parsed if isinstance(parsed, list) else [parsed]
    eventi = [_normalizza_record_evento(item) for item in raw_list if isinstance(item, dict)]
    if cat_norm != "tutti":
        eventi = [ev for ev in eventi if _corrisponde_categoria(ev, cat_norm)]
    eventi = eventi[:lim_norm]

    conteggi = {"Critical": 0, "Error": 0, "Warning": 0}
    for ev in eventi:
        lvl = ev.get("level", "")
        if lvl in conteggi:
            conteggi[lvl] += 1

    return {
        "ok": True,
        "errore": "",
        "eventi": eventi,
        "conteggi": conteggi,
        "filtri": {"registro": reg_label, "livello": lvl_label, "ore": ore_norm, "categoria": cat_norm},
    }


def _esegui_powercfg(args: list[str]) -> str:
    """Esegue un sottocomando powercfg in sola lettura senza finestre console."""
    try:
        res = subprocess.run(
            [_POWERCFG_EXE, *args],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="replace",
            timeout=6,
            creationflags=NO_WINDOW,
        )
        return (res.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _formatta_secondi_timeout(secondi: int | None) -> str:
    """Formatta un timeout in secondi (0 = Mai) in modo leggibile."""
    if secondi is None:
        return _UNKNOWN_STR
    if secondi == 0:
        return "Mai (0 s)"
    if secondi < 60:
        return f"{secondi} s"
    minuti, resto = divmod(secondi, 60)
    return f"{minuti} min" if resto == 0 else f"{minuti} min {resto} s"


def _estrai_timeout_ac_dc(output: str) -> tuple[int | None, int | None]:
    """Estrae i valori esadecimali AC e DC dall'output di powercfg /query."""
    matches = _POWERCFG_HEX_RE.findall(output or "")
    if not matches:
        return None, None
    ac_sec = int(matches[0], 16)
    dc_sec = int(matches[1], 16) if len(matches) > 1 else None
    return ac_sec, dc_sec


def ottieni_diagnostica_sospensione() -> dict:
    """Raccoglie configurazione timeout schermo/sospensione, lastwake, requests ed eventi Power/Display."""
    scheme_out = _esegui_powercfg(["/getactivescheme"])
    scheme_match = _POWERCFG_SCHEME_RE.search(scheme_out)
    piano_nome = scheme_match.group(2).strip() if scheme_match else (scheme_out or _UNKNOWN_STR)

    video_out = _esegui_powercfg(["/query", "SCHEME_CURRENT", "SUB_VIDEO", "VIDEOIDLE"])
    sleep_out = _esegui_powercfg(["/query", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE"])
    video_ac, video_dc = _estrai_timeout_ac_dc(video_out)
    sleep_ac, sleep_dc = _estrai_timeout_ac_dc(sleep_out)

    lastwake_out = _esegui_powercfg(["/lastwake"])
    requests_out = _esegui_powercfg(["/requests"])

    eventi_res = leggi_eventi_windows(
        registro="System",
        livello="All",
        ore=72,
        categoria="power_sleep",
        limite=25,
    )

    avvisi: list[str] = []
    if video_ac is not None and sleep_ac is not None and sleep_ac > 0 and video_ac >= sleep_ac:
        avvisi.append(
            f"Timeout sospensione PC AC ({_formatta_secondi_timeout(sleep_ac)}) "
            f"<= timeout spegnimento schermo ({_formatta_secondi_timeout(video_ac)}): "
            "il PC entra in sospensione insieme allo schermo."
        )
    if any(ev.get("id") == 41 for ev in eventi_res.get("eventi", [])):
        avvisi.append("Rilevati eventi Kernel-Power ID 41 (arresto/riavvio inatteso) nelle ultime 72 ore.")
    if any(ev.get("id") == 4101 for ev in eventi_res.get("eventi", [])):
        avvisi.append("Rilevati reset del driver video (Display ID 4101 / TDR) nelle ultime 72 ore.")

    return {
        "piano_energetico": piano_nome,
        "schermo_ac": _formatta_secondi_timeout(video_ac),
        "schermo_dc": _formatta_secondi_timeout(video_dc),
        "sospensione_ac": _formatta_secondi_timeout(sleep_ac),
        "sospensione_dc": _formatta_secondi_timeout(sleep_dc),
        "schermo_ac_sec": video_ac,
        "sospensione_ac_sec": sleep_ac,
        "lastwake": lastwake_out or _UNKNOWN_STR,
        "requests": requests_out or _UNKNOWN_STR,
        "avvisi": avvisi,
        "eventi": eventi_res.get("eventi", []),
        "errore_eventi": eventi_res.get("errore", ""),
    }


def formatta_report_sospensione(diag: dict) -> str:
    """Formatta il risultato di ottieni_diagnostica_sospensione in testo leggibile."""
    righe = [
        "=== DIAGNOSTICA SOSPENSIONE & SCHERMO ===",
        f"Piano energetico attivo : {diag.get('piano_energetico', _UNKNOWN_STR)}",
        f"Spegnimento schermo (AC): {diag.get('schermo_ac', _UNKNOWN_STR)} | Batteria (DC): {diag.get('schermo_dc', _UNKNOWN_STR)}",
        f"Sospensione PC (AC)     : {diag.get('sospensione_ac', _UNKNOWN_STR)} | Batteria (DC): {diag.get('sospensione_dc', _UNKNOWN_STR)}",
    ]
    avvisi = diag.get("avvisi") or []
    if avvisi:
        righe.append("")
        righe.append("AVVISI RILEVATI:")
        for avviso in avvisi:
            righe.append(f"  [!] {avviso}")
    else:
        righe.append("\nNessuna anomalia immediata rilevata nei timeout AC o negli eventi critici 41/4101.")

    lastwake = str(diag.get("lastwake") or "").strip()
    if lastwake and lastwake != _UNKNOWN_STR:
        righe.append("")
        righe.append("Ultimo risveglio (powercfg /lastwake):")
        for line in lastwake.splitlines()[:6]:
            righe.append(f"  {line}")

    eventi = diag.get("eventi") or []
    righe.append("")
    righe.append(f"Eventi Power/Display recenti (ultime 72h): {len(eventi)}")
    for ev in eventi[:10]:
        msg_short = ev.get("message", "").replace("\r", " ").replace("\n", " ")[:110]
        righe.append(
            f"  - [{ev.get('time')}] {ev.get('level')} | {ev.get('provider')} (ID {ev.get('id')}): {msg_short}"
        )
    return "\n".join(righe)


def tool_leggi_errori_windows(
    registro: str = "System",
    livello: str = "Critical,Error",
    ore: int = 24,
    categoria: str = "tutti",
    limite: int = 30,
) -> str:
    """Tool AI in sola lettura per consultare gli errori recenti del Registro Eventi di Windows."""
    res = leggi_eventi_windows(
        registro=registro,
        livello=livello,
        ore=ore,
        categoria=categoria,
        limite=limite,
    )
    if not res.get("ok"):
        return res.get("errore", "Errore sconosciuto durante la lettura degli eventi Windows.")
    eventi = res.get("eventi", [])
    if not eventi:
        filtri = res.get("filtri", {})
        return (
            f"Nessun evento trovato (registro={filtri.get('registro')}, "
            f"livello={filtri.get('livello')}, ultime {filtri.get('ore')} ore, "
            f"categoria={filtri.get('categoria')})."
        )
    conteggi = res.get("conteggi", {})
    righe = [
        f"Trovati {len(eventi)} eventi "
        f"(Critical: {conteggi.get('Critical', 0)}, Error: {conteggi.get('Error', 0)}, Warning: {conteggi.get('Warning', 0)}):"
    ]
    for ev in eventi:
        msg_short = ev["message"].replace("\r", " ").replace("\n", " ")[:160]
        righe.append(f"- [{ev['time']}] {ev['level']} | {ev['log_name']} | {ev['provider']} (ID {ev['id']}): {msg_short}")
    return "\n".join(righe)


def tool_diagnostica_sospensione_schermo() -> str:
    """Tool AI in sola lettura per diagnosticare sospensione PC, timeout schermo ed eventi Kernel-Power/Display."""
    return formatta_report_sospensione(ottieni_diagnostica_sospensione())
