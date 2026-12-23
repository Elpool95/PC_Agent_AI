# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Analisi archiviazione, stato salute dischi (Windows + LHM S.M.A.R.T.), pulizia cache mirata e TRIM SSD."""

import base64
from collections.abc import Callable
import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
try:
    import winreg
except ImportError:
    winreg = None
import psutil
from config.settings import (
    NO_WINDOW,
    GAMING_STATE_FILE,
    HW_CACHE_FILE,
    DISK_TEMP_WARN_HDD,
    DISK_TEMP_CRIT_HDD,
    DISK_TEMP_WARN_SSD,
    DISK_TEMP_CRIT_SSD,
)
from modules import state_store

_HW_CACHE_LOCK = threading.Lock()
_MB_DIVISOR = 1024 * 1024
_GB_DIVISOR = 1024**3


def elenca_lettere_dischi() -> list[str]:
    """Restituisce tutte le lettere di unità disco attualmente montate e accessibili."""
    lettere = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or part.fstype == "":
            continue
        if part.device and len(part.device) >= 1 and part.device[0].isalpha():
            lettera = part.device[0].upper()
            if lettera not in lettere:
                lettere.append(lettera)
    return sorted(lettere)


def carica_hw_cache(path: str | None = None, default_path: str = HW_CACHE_FILE) -> dict:
    """Carica la cache persistente dei metadati hardware statici (dischi fisici, banchi RAM)."""
    return state_store.carica_json_file(path or default_path)


def salva_hw_cache(
    aggiornamenti: dict,
    path: str | None = None,
    default_path: str = HW_CACHE_FILE,
) -> None:
    """Aggiorna in modo sicuro e atomico la cache persistente hardware su disco."""
    if not isinstance(aggiornamenti, dict) or not aggiornamenti:
        return
    target = path or default_path
    with _HW_CACHE_LOCK:
        corrente = state_store.carica_json_file(target)
        corrente.update(aggiornamenti)
        state_store.salva_json_file(target, corrente)


def _leggi_dischi_da_cache(
    lettere,
    carica_cache_fn: Callable[[], dict],
    elenca_lettere_fn: Callable[[], list[str]],
) -> dict | None:
    """Restituisce la mappa dischi dalla cache hardware se completa per le lettere richieste."""
    cached = carica_cache_fn().get("dischi_info")
    if not isinstance(cached, dict) or not cached:
        return None
    attese = list(lettere) if lettere is not None else elenca_lettere_fn()
    if attese and not all(lettera in cached for lettera in attese):
        return None
    if lettere is not None:
        return {lettera: cached[lettera] for lettera in lettere if lettera in cached}
    return dict(cached)


def _normalizza_voce_disco(item: dict) -> tuple[str, dict] | None:
    """Converte un record PowerShell Get-Partition/Get-PhysicalDisk in dizionario normalizzato."""
    lettera = str(item.get("Letter") or "").strip().upper()
    if not lettera:
        return None
    modello = str(item.get("Model") or "").strip()
    media = str(item.get("MediaType") or "").strip()
    bus = str(item.get("BusType") or "").strip()
    if media in ("", "Unspecified"):
        media = "SSD" if ("ssd" in modello.lower() or bus.upper() == "NVME") else "HDD"
    return lettera, {
        "drive": str(item.get("Drive") or "").strip(),
        "modello": modello,
        "tipo": media,
        "bus": bus,
        "health_win": str(item.get("Health") or "Unknown").strip(),
    }


def mappa_info_dischi_fisici(
    lettere=None,
    usa_cache: bool = False,
    carica_cache_fn: Callable[[], dict] | None = None,
    salva_cache_fn: Callable[[dict], None] | None = None,
    elenca_lettere_fn: Callable[[], list[str]] | None = None,
) -> dict:
    """Associa ogni lettera di unità a PhysicalDriveX, modello, tipo (SSD/HDD), bus (NVMe/SATA) e HealthStatus Windows."""
    carica_fn = carica_cache_fn or carica_hw_cache
    salva_fn = salva_cache_fn or salva_hw_cache
    elenca_fn = elenca_lettere_fn or elenca_lettere_dischi

    if usa_cache:
        cached = _leggi_dischi_da_cache(lettere, carica_fn, elenca_fn)
        if cached is not None:
            return cached

    mappa = {}
    try:
        ps_cmd = (
            "$pds = Get-PhysicalDisk; "
            "Get-Partition | Where-Object {$_.DriveLetter} | ForEach-Object { "
            "$num = $_.DiskNumber; "
            "$pd = $pds | Where-Object {$_.DeviceId -eq [string]$num} | Select-Object -First 1; "
            "[PSCustomObject]@{ "
            "Letter = [string]$_.DriveLetter; "
            "Drive = 'PhysicalDrive' + $num; "
            "Model = if($pd){$pd.FriendlyName}else{''}; "
            "MediaType = if($pd){[string]$pd.MediaType}else{''}; "
            "BusType = if($pd){[string]$pd.BusType}else{''}; "
            "Health = if($pd){[string]$pd.HealthStatus}else{'Unknown'} "
            "} } | ConvertTo-Json -Compress"
        )
        output = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8", stderr=subprocess.DEVNULL, timeout=10, creationflags=NO_WINDOW,
        ).strip()
        if output:
            dati = json.loads(output)
            if isinstance(dati, dict):
                dati = [dati]
            for item in dati:
                voce = _normalizza_voce_disco(item)
                if not voce:
                    continue
                lettera, info = voce
                if lettere is None or lettera in lettere:
                    mappa[lettera] = info
    except Exception:
        pass
    if mappa and lettere is None and getattr(subprocess.check_output, "__module__", "") == "subprocess":
        try:
            boot_t = int(psutil.boot_time())
        except Exception:
            boot_t = 0
        salva_fn({"dischi_info": mappa, "boot_time": boot_t})
    return mappa


def _abbina_lhm_disco(modello: str, dischi_lhm: dict) -> dict:
    """Abbina un modello disco di Windows alla relativa voce LHM (match esatto o per sottostringa)."""
    if not modello or not dischi_lhm:
        return {}
    m_low = modello.strip().lower()
    if m_low in dischi_lhm:
        return dischi_lhm[m_low]
    for k, val in dischi_lhm.items():
        if m_low in k or k in m_low:
            return val
    return {}


def _promuovi_caution(stato: str) -> str:
    """Aggiorna lo stato a 'Caution' solo se non è già 'Bad'."""
    return stato if stato == "Bad" else "Caution"


def _valuta_salute_disco(info_disco: dict, sensori_lhm: dict) -> dict:
    """Calcola stato salute stile CrystalDiskInfo ('Good', 'Caution', 'Bad', 'Unknown') da Health Windows, vita SSD, S.M.A.R.T. e temperatura."""
    health_win = str(info_disco.get("health_win") or "Unknown")
    tipo = str(info_disco.get("tipo") or "HDD").upper()
    is_ssd = tipo == "SSD" or str(info_disco.get("bus") or "").upper() == "NVME"
    temp_warn = DISK_TEMP_WARN_SSD if is_ssd else DISK_TEMP_WARN_HDD
    temp_crit = DISK_TEMP_CRIT_SSD if is_ssd else DISK_TEMP_CRIT_HDD

    temp_num = sensori_lhm.get("temp_num")
    life_pct = sensori_lhm.get("life_percent")
    reallocated = sensori_lhm.get("reallocated", 0) or 0
    pending = sensori_lhm.get("pending", 0) or 0
    uncorrectable = sensori_lhm.get("uncorrectable", 0) or 0

    motivi = []
    health_low = health_win.lower()
    stato = "Good" if health_low == "healthy" else "Unknown"

    if health_low in ("unhealthy", "failed"):
        stato = "Bad"
        motivi.append(f"Windows: {health_win}")
    elif health_low in ("warning", "degraded"):
        stato = "Caution"
        motivi.append(f"Windows: {health_win}")

    if uncorrectable > 0 or reallocated >= 10:
        stato = "Bad"
        motivi.append("errori S.M.A.R.T.")
    elif reallocated > 0 or pending > 0:
        stato = _promuovi_caution(stato)
        motivi.append("settori riallocati/pendenti")

    if life_pct is not None and life_pct <= 30:
        stato = "Bad" if life_pct <= 10 else _promuovi_caution(stato)
        motivi.append(f"vita {life_pct}%")

    if temp_num is not None and temp_num >= temp_warn:
        stato = "Bad" if temp_num >= temp_crit else _promuovi_caution(stato)
        motivi.append(f"Temp {temp_num}°C")

    if stato == "Good" and life_pct is not None:
        etichetta = f"Good {life_pct}%"
    elif motivi:
        etichetta = f"{stato} ({', '.join(motivi)})"
    else:
        etichetta = stato

    return {
        "stato": stato,
        "etichetta": etichetta,
        "etichetta_breve": f"Good {life_pct}%" if (stato == "Good" and life_pct is not None) else stato,
        "temp_num": temp_num,
        "temperatura_c": sensori_lhm.get("temperatura_c", "N/D"),
        "temp_alta": temp_num is not None and temp_num >= temp_warn,
        "temp_critica": temp_num is not None and temp_num >= temp_crit,
        "life_percent": life_pct,
        "power_on_hours": sensori_lhm.get("power_on_hours"),
        "data_written_gb": sensori_lhm.get("data_written_gb"),
        "modello": info_disco.get("modello", ""),
        "tipo": info_disco.get("tipo", ""),
        "bus": info_disco.get("bus", ""),
        "health_win": health_win,
    }


def stato_salute_dischi(
    mappa_info: dict | None = None,
    dischi_lhm: dict | None = None,
    mappa_info_fn: Callable[[], dict] | None = None,
    leggi_lhm_fn: Callable[[], dict] | None = None,
) -> dict:
    """Restituisce temperatura e stato salute stile CrystalDiskInfo (Good/Caution/Bad) per ogni lettera di unità montata."""
    if mappa_info is not None:
        info_map = mappa_info
    else:
        info_map = (mappa_info_fn or mappa_info_dischi_fisici)()
    if dischi_lhm is not None:
        lhm_map = dischi_lhm
    elif leggi_lhm_fn is not None:
        lhm_map = leggi_lhm_fn().get("dischi_lhm", {})
    else:
        lhm_map = {}
    return {
        lettera: _valuta_salute_disco(info, _abbina_lhm_disco(info.get("modello", ""), lhm_map))
        for lettera, info in info_map.items()
    }


def mappa_dischi_fisici(lettere=None) -> dict:
    """Associa le lettere di unità (es. C, D, E, ...) al rispettivo PhysicalDriveX di Windows."""
    mappa = {}
    try:
        ps_cmd = 'Get-Partition | Where-Object {$_.DriveLetter} | ForEach-Object {"$($_.DriveLetter):PhysicalDrive$($_.DiskNumber)"}'
        output = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8", stderr=subprocess.DEVNULL, timeout=10, creationflags=NO_WINDOW,
        ).strip()
        for riga in output.splitlines():
            if ":" in riga:
                lettera, drive = riga.split(":", 1)
                lettera = lettera.strip().upper()
                if lettere is None or lettera in lettere:
                    mappa[lettera] = drive.strip()
    except Exception:
        pass
    return mappa


def monitora_archiviazione() -> list:
    """Legge spazio usato, libero e percentuale di tutte le partizioni fisse."""
    dischi = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or part.fstype == "":
            continue
        try:
            uso = psutil.disk_usage(part.mountpoint)
            dischi.append({
                "unita": part.device,
                "usati_gb": round(uso.used / _GB_DIVISOR, 1),
                "liberi_gb": round(uso.free / _GB_DIVISOR, 1),
                "totali_gb": round(uso.total / _GB_DIVISOR, 1),
                "percent": uso.percent,
            })
        except PermissionError:
            continue
    return dischi


def _dimensione_cartella_bytes(percorso: str, max_file: int | None = None) -> int:
    """Calcola la dimensione totale in byte di una cartella via os.scandir (con tetto file opzionale)."""
    tot = 0
    contati = 0
    stack = [percorso]
    while stack:
        curr = stack.pop()
        try:
            with os.scandir(curr) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            contati += 1
                            if max_file is not None and contati > max_file:
                                return tot
                            tot += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass
    return tot


def _dimensione_dir_mb(percorso: str, max_file: int = 6000) -> float:
    """Calcola la dimensione approssimativa (in MB) di una cartella limitando il numero di file scansionati."""
    return _dimensione_cartella_bytes(percorso, max_file=max_file) / _MB_DIVISOR


def maschera_percorso_utente(testo: str) -> str:
    """Sostituisce la cartella home utente (es. C:\\Users\\Nome) con %USERPROFILE% per tutelare la privacy."""
    if not testo:
        return testo
    home = os.path.expanduser("~")
    if home and len(home) > 3:
        return re.sub(re.escape(home), "%USERPROFILE%", str(testo), flags=re.IGNORECASE)
    return str(testo)


def analizza_spazio_disco(unita: str = "C:", cache_mb: dict[str, float] | None = None) -> dict:
    """Analizza le principali cartelle cache/utente sul disco indicato (es. 'C:') per individuare cosa occupa spazio."""
    unita_norm = str(unita).strip().rstrip("\\").upper()
    if len(unita_norm) == 1 and unita_norm.isalpha():
        unita_norm += ":"
    if not re.fullmatch(r"[A-Z]:", unita_norm) or not os.path.exists(unita_norm + "\\"):
        return {
            "unita": unita_norm,
            "errore": f"Unità '{unita}' non valida o non accessibile.",
            "cartelle_analizzate": [],
        }
    user_home = os.path.expanduser("~")
    win_dir = os.environ.get("SystemRoot", r"C:\Windows")
    candidati = [
        ("File Temporanei Utente", tempfile.gettempdir()),
        ("Windows Temp", os.path.join(win_dir, "Temp")),
        ("Windows Update Cache", os.path.join(win_dir, r"SoftwareDistribution\Download")),
        ("NVIDIA DXCache", os.path.join(user_home, r"AppData\Local\NVIDIA\DXCache")),
        ("NVIDIA GLCache", os.path.join(user_home, r"AppData\Local\NVIDIA\GLCache")),
        ("Download Utente", os.path.join(user_home, "Downloads")),
    ]
    norm_cache = {os.path.normcase(str(k)): float(v) for k, v in (cache_mb or {}).items()}
    risultati = []
    for etichetta, path in candidati:
        if not (path.upper().startswith(unita_norm) and os.path.exists(path)):
            continue
        masked_p = maschera_percorso_utente(path)
        p_norm = os.path.normcase(os.path.abspath(path))
        m_norm = os.path.normcase(masked_p)
        if p_norm in norm_cache:
            mb = round(norm_cache[p_norm], 1)
        elif m_norm in norm_cache:
            mb = round(norm_cache[m_norm], 1)
        else:
            mb = round(_dimensione_dir_mb(path, max_file=6000), 1)
        risultati.append({"cartella": etichetta, "percorso": masked_p, "mb": mb})
    risultati.sort(key=lambda x: x["mb"], reverse=True)
    uso = psutil.disk_usage(unita_norm + "\\")
    return {
        "unita": unita_norm,
        "percent": uso.percent,
        "liberi_gb": round(uso.free / _GB_DIVISOR, 1),
        "totali_gb": round(uso.total / _GB_DIVISOR, 1),
        "cartelle_analizzate": risultati,
    }


def pulisci_file_temporanei() -> str:
    """Elimina i file temporanei non in uso dalla cartella TEMP di Windows."""
    temp_dir = tempfile.gettempdir()
    rimossi = 0
    for item in os.listdir(temp_dir):
        path = os.path.join(temp_dir, item)
        try:
            if os.path.isfile(path) or os.path.islink(path):
                os.unlink(path)
                rimossi += 1
            elif os.path.isdir(path):
                shutil.rmtree(path)
                rimossi += 1
        except Exception:
            pass
    return f"Pulizia completata: rimossi {rimossi} elementi temporanei."


def _cartelle_cache_mirate_c() -> list[tuple[str, str, str]]:
    """Allowlist fissa di cartelle cache sicure pulibili su C: (id, nome leggibile, percorso assoluto)."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    candidati = [
        ("dx_shader", "DirectX Shader Cache", os.path.join(local_app, "D3DSCache") if local_app else ""),
        ("nvidia_dxcache", "NVIDIA DXCache", os.path.join(local_app, "NVIDIA", "DXCache") if local_app else ""),
        ("nvidia_glcache", "NVIDIA GLCache", os.path.join(local_app, "NVIDIA", "GLCache") if local_app else ""),
        ("win_temp", "Windows Temp", os.path.join(win_dir, "Temp")),
        ("user_temp", "Temp Utente", tempfile.gettempdir()),
    ]
    return [(cid, nome, path) for cid, nome, path in candidati if path and os.path.isdir(path)]


def analizza_cache_pulibili_c(
    cartelle_fn: Callable[[], list[tuple[str, str, str]]] | None = None,
) -> dict:
    """Calcola la dimensione (MB) delle principali cache sicure pulibili su C: (DirectX, NVIDIA DX/GLCache, Temp)."""
    cartelle = (cartelle_fn or _cartelle_cache_mirate_c)()
    risultati = []
    totale_mb = 0.0
    for cid, nome, path in cartelle:
        mb = _dimensione_dir_mb(path, max_file=6000)
        totale_mb += mb
        risultati.append({
            "id": cid,
            "nome": nome,
            "mb": round(mb, 1),
            "percorso": maschera_percorso_utente(path),
        })
    risultati.sort(key=lambda x: x["mb"], reverse=True)
    return {"totale_mb": round(totale_mb, 1), "cartelle": risultati}


def _svuota_cartella_cache(path: str) -> tuple[int, int]:
    """Elimina gli elementi non bloccati in `path` restituendo `(rimossi, bytes_liberati)`."""
    try:
        entries = os.listdir(path)
    except Exception:
        return 0, 0
    rimossi = 0
    bytes_liberati = 0
    for item in entries:
        full_p = os.path.join(path, item)
        try:
            if os.path.isfile(full_p) or os.path.islink(full_p):
                sz = os.path.getsize(full_p) if not os.path.islink(full_p) else 0
                os.unlink(full_p)
                bytes_liberati += sz
                rimossi += 1
            elif os.path.isdir(full_p):
                sz = int(_dimensione_dir_mb(full_p, max_file=1500) * _MB_DIVISOR)
                shutil.rmtree(full_p)
                bytes_liberati += sz
                rimossi += 1
        except Exception:
            pass
    return rimossi, bytes_liberati


def pulisci_cache_mirata_c(
    chiavi: list[str] | None = None,
    cartelle_fn: Callable[[], list[tuple[str, str, str]]] | None = None,
) -> dict:
    """Pulisce in modo sicuro file non in uso nelle cache mirate su C: (allowlist fissa: DirectX, NVIDIA, Temp)."""
    disponibili = (cartelle_fn or _cartelle_cache_mirate_c)()
    valid_ids = {cid for cid, _, _ in disponibili}
    selezionate = valid_ids if chiavi is None else {c for c in chiavi if c in valid_ids}
    if not selezionate:
        return {"rimossi": 0, "mb_liberati": 0.0, "messaggio": "Nessuna cartella cache valida selezionata."}

    rimossi = 0
    bytes_liberati = 0
    pulite = []
    for cid, nome, path in disponibili:
        if cid not in selezionate:
            continue
        dir_rimossi, dir_bytes = _svuota_cartella_cache(path)
        rimossi += dir_rimossi
        bytes_liberati += dir_bytes
        if dir_rimossi > 0:
            pulite.append(nome)

    mb_lib = round(bytes_liberati / _MB_DIVISOR, 1)
    dettaglio = f" ({', '.join(pulite)})" if pulite else ""
    return {
        "rimossi": rimossi,
        "mb_liberati": mb_lib,
        "cartelle_pulite": pulite,
        "messaggio": f"Pulizia cache mirata su C: completata{dettaglio}: rimossi {rimossi} elementi (~{mb_lib} MB liberati).",
    }


def _primo_esistente(percorsi: list[str]) -> str:
    for p in percorsi:
        if p and os.path.isdir(p):
            return p
    return ""


def _cartelle_storage_avanzato() -> list[dict]:
    """Allowlist fissa di cache avanzate di sistema (Windows Update/Delivery) e sviluppo."""
    win_dir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    local_app = os.environ.get("LOCALAPPDATA", "")
    app_data = os.environ.get("APPDATA", "")
    user_home = os.path.expanduser("~")

    candidati = [
        (
            "delivery_opt",
            "Windows Delivery Optimization",
            "sistema",
            True,
            [
                os.path.join(
                    win_dir,
                    "ServiceProfiles",
                    "NetworkService",
                    "AppData",
                    "Local",
                    "Microsoft",
                    "Windows",
                    "DeliveryOptimization",
                    "Cache",
                ),
                os.path.join(win_dir, "SoftwareDistribution", "DeliveryOptimization"),
            ],
        ),
        (
            "win_update",
            "Windows Update Cache",
            "sistema",
            True,
            [os.path.join(win_dir, "SoftwareDistribution", "Download")],
        ),
        (
            "pip_cache",
            "Cache Python (pip)",
            "dev",
            False,
            [os.path.join(local_app, "pip", "Cache")] if local_app else [],
        ),
        (
            "npm_cache",
            "Cache Node.js (npm)",
            "dev",
            False,
            [p for p in (os.path.join(local_app, "npm-cache") if local_app else "", os.path.join(app_data, "npm-cache") if app_data else "") if p],
        ),
        (
            "pnpm_cache",
            "Cache Node.js (pnpm)",
            "dev",
            False,
            [p for p in (os.path.join(local_app, "pnpm-store") if local_app else "", os.path.join(local_app, "pnpm", "store") if local_app else "") if p],
        ),
        (
            "cargo_cache",
            "Cache Rust (cargo)",
            "dev",
            False,
            [os.path.join(user_home, ".cargo", "registry", "cache")] if user_home else [],
        ),
        (
            "gradle_cache",
            "Cache Java (Gradle)",
            "dev",
            False,
            [os.path.join(user_home, ".gradle", "caches")] if user_home else [],
        ),
    ]
    risultato = []
    for cid, nome, categoria, req_admin, paths in candidati:
        esistente = _primo_esistente(paths)
        if esistente:
            risultato.append({
                "id": cid,
                "nome": nome,
                "categoria": categoria,
                "richiede_admin": req_admin,
                "path": esistente,
            })
    return risultato


def analizza_storage_avanzato(
    cartelle_fn: Callable[[], list[dict]] | None = None,
) -> dict:
    """Analizza in sola lettura le dimensioni (MB) delle cache avanzate di sistema e sviluppo."""
    voci = (cartelle_fn or _cartelle_storage_avanzato)()
    risultati = []
    tot_sis = 0.0
    tot_dev = 0.0
    for item in voci:
        mb = round(_dimensione_dir_mb(item["path"], max_file=6000), 1)
        if item.get("categoria") == "sistema":
            tot_sis += mb
        else:
            tot_dev += mb
        risultati.append({
            "id": item["id"],
            "nome": item["nome"],
            "categoria": item["categoria"],
            "richiede_admin": bool(item.get("richiede_admin", False)),
            "mb": mb,
            "percorso": maschera_percorso_utente(item["path"]),
        })
    risultati.sort(key=lambda x: x["mb"], reverse=True)
    return {
        "totale_mb": round(tot_sis + tot_dev, 1),
        "totale_sistema_mb": round(tot_sis, 1),
        "totale_dev_mb": round(tot_dev, 1),
        "cartelle": risultati,
        "winsxs_disponibile": True,
    }


def _gestisci_wuauserv(azione: str) -> bool:
    try:
        res = subprocess.run(
            ["sc.exe", azione, "wuauserv"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _pulisci_cartella_windows_update(path: str, is_admin: bool) -> tuple[int, int, str]:
    """Svuota SoftwareDistribution\\Download arrestando temporaneamente wuauserv se Admin."""
    if not is_admin:
        rim, b_lib = _svuota_cartella_cache(path)
        nota = "Windows Update Cache: per pulire i file bloccati dal servizio servono privilegi Admin." if rim == 0 else ""
        return rim, b_lib, nota

    era_attivo = False
    try:
        svc = psutil.win_service_get("wuauserv")
        era_attivo = svc.status() == "running"
    except Exception:
        era_attivo = False

    if era_attivo:
        _gestisci_wuauserv("stop")
    try:
        rim, b_lib = _svuota_cartella_cache(path)
    finally:
        if era_attivo:
            _gestisci_wuauserv("start")
    return rim, b_lib, ""


def pulisci_winsxs_dism(
    is_admin_fn: Callable[[], bool] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> dict:
    """Esegue la pulizia dei componenti Windows obsoleti (WinSxS) tramite DISM /StartComponentCleanup."""
    args = ["/Online", "/Cleanup-Image", "/StartComponentCleanup"]
    param_uac = "/Online /Cleanup-Image /StartComponentCleanup"
    try:
        if esegui_elevato_fn is not None:
            ok, usato_uac, dettaglio = esegui_elevato_fn("dism.exe", args, param_uac, timeout=600)
        else:
            ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                "dism.exe",
                args,
                param_uac,
                timeout=600,
                is_admin_fn=is_admin_fn,
            )
    except OSError as exc:
        return {"ok": False, "usato_uac": False, "messaggio": f"Errore durante la pulizia WinSxS (DISM): {exc}"}

    if ok:
        if usato_uac:
            return {
                "ok": True,
                "usato_uac": True,
                "messaggio": "Richiesta UAC confermata: pulizia WinSxS avviata tramite DISM /StartComponentCleanup.",
            }
        return {
            "ok": True,
            "usato_uac": False,
            "messaggio": "Pulizia WinSxS completata tramite DISM /StartComponentCleanup (Admin, zero UAC) ●.",
        }
    if usato_uac and dettaglio == "annullato":
        return {"ok": False, "usato_uac": True, "messaggio": "Pulizia WinSxS annullata nella finestra UAC."}
    return {
        "ok": False,
        "usato_uac": usato_uac,
        "messaggio": f"Errore pulizia WinSxS (DISM): {dettaglio or 'comando fallito'}.",
    }


def _pulisci_singola_voce_avanzata(item: dict, is_admin: bool) -> tuple[int, int, str]:
    cid = item["id"]
    path = item["path"]
    if cid == "win_update":
        return _pulisci_cartella_windows_update(path, is_admin)
    rim, b_lib = _svuota_cartella_cache(path)
    nota = ""
    if rim == 0 and item.get("richiede_admin") and not is_admin:
        nota = f"{item['nome']}: alcuni file potrebbero richiedere privilegi Admin."
    return rim, b_lib, nota


def pulisci_storage_avanzato(
    chiavi: list[str] | None = None,
    includi_winsxs: bool = False,
    cartelle_fn: Callable[[], list[dict]] | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> dict:
    """Pulisce in modo sicuro (opt-in) le cache avanzate selezionate ed eventualmente WinSxS."""
    disponibili = (cartelle_fn or _cartelle_storage_avanzato)()
    valid_ids = {item["id"] for item in disponibili}
    selezionate = valid_ids if chiavi is None else {c for c in chiavi if c in valid_ids}
    if not selezionate and not includi_winsxs:
        return {
            "rimossi": 0,
            "mb_liberati": 0.0,
            "cartelle_pulite": [],
            "winsxs_eseguito": False,
            "note": [],
            "messaggio": "Nessuna categoria di pulizia avanzata valida selezionata.",
        }

    is_admin = is_admin_fn() if is_admin_fn is not None else state_store.e_amministratore()
    rimossi = 0
    bytes_liberati = 0
    pulite: list[str] = []
    note: list[str] = []

    for item in disponibili:
        if item["id"] not in selezionate:
            continue
        d_rim, d_bytes, nota = _pulisci_singola_voce_avanzata(item, is_admin)
        rimossi += d_rim
        bytes_liberati += d_bytes
        if d_rim > 0:
            pulite.append(item["nome"])
        if nota:
            note.append(nota)

    winsxs_eseguito = False
    if includi_winsxs:
        res_dism = pulisci_winsxs_dism(is_admin_fn=is_admin_fn, esegui_elevato_fn=esegui_elevato_fn)
        winsxs_eseguito = bool(res_dism.get("ok"))
        note.append(res_dism.get("messaggio", ""))

    mb_lib = round(bytes_liberati / _MB_DIVISOR, 1)
    dettaglio = f" ({', '.join(pulite)})" if pulite else ""
    msg = f"Pulizia storage avanzata completata{dettaglio}: rimossi {rimossi} elementi (~{mb_lib} MB liberati)."
    if note:
        msg += " " + " | ".join(note)
    return {
        "rimossi": rimossi,
        "mb_liberati": mb_lib,
        "cartelle_pulite": pulite,
        "winsxs_eseguito": winsxs_eseguito,
        "note": note,
        "messaggio": msg,
    }


def _valida_lettera_disco(
    lettera: str,
    elenca_lettere_fn: Callable[[], list[str]] | None = None,
) -> tuple[str | None, str]:
    """Valida la lettera unità montata (es. 'C', 'D:') restituendo (lettera_pulita, messaggio_errore)."""
    raw = str(lettera or "").strip()
    if not raw:
        return None, "Lettera di unità non valida: specificare una singola lettera di disco (es. 'C')."
    if not re.fullmatch(r"[A-Za-z](?::(?:\\)?)?", raw):
        return None, f"Lettera di unità non valida: '{raw}'. Specificare una singola lettera di disco (es. 'C')."

    lettera_clean = raw[0].upper()
    lettere_montate = (elenca_lettere_fn or elenca_lettere_dischi)()
    if lettera_clean not in lettere_montate:
        disponibili = ", ".join(lettere_montate) if lettere_montate else "nessuna"
        return None, f"L'unità {lettera_clean}: non è presente o non è montata. Unità disponibili: {disponibili}."
    return lettera_clean, ""


def _esegui_defrag_elevato(
    args: list[str],
    parametri_uac: str,
    etichetta_op: str,
    is_admin: bool,
    timeout_sec: int = 300,
) -> str:
    """Esegue defrag.exe direttamente se Admin (zero UAC) oppure tramite ShellExecuteW runas (1 UAC)."""
    if is_admin:
        try:
            res = subprocess.run(
                ["defrag", *args],
                capture_output=True,
                text=True,
                encoding="cp850",
                errors="ignore",
                timeout=timeout_sec,
                creationflags=NO_WINDOW,
            )
            if res.returncode == 0:
                righe = [r.strip() for r in (res.stdout or "").splitlines() if r.strip()]
                riepilogo = " | ".join(righe[-3:]) if righe else "Operazione completata."
                return f"{etichetta_op} completata (Admin, zero UAC). {riepilogo}"
            dettaglio = (res.stderr or res.stdout or "").strip() or f"codice {res.returncode}"
            return f"Errore durante {etichetta_op}: {dettaglio}"
        except subprocess.TimeoutExpired:
            return f"Timeout durante {etichetta_op}."
        except Exception as e:
            return f"Errore durante {etichetta_op}: {e}"

    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "defrag.exe", parametri_uac, None, 0)
        if ret > 32:
            return (
                f"Richiesta UAC confermata: {etichetta_op} avviata tramite defrag.exe ({parametri_uac}). "
                "L'operazione procederà in background."
            )
        return "Operazione annullata dall'utente nella finestra UAC di Windows."
    except Exception as e:
        return f"Errore durante l'avvio elevato ({etichetta_op}): {e}"


def _estrai_frammentazione_pct(stdout: str) -> int | None:
    """Estrae la percentuale di frammentazione totale dall'output di defrag /A /V (IT/EN)."""
    for riga in (stdout or "").splitlines():
        low = riga.lower()
        if "framm" in low or "fragm" in low:
            m = re.search(r"(\d+)\s*%", riga)
            if m:
                return int(m.group(1))
    return None


def _media_e_azione(info: dict) -> tuple[str, str, str]:
    tipo = str(info.get("tipo") or "").upper()
    bus = str(info.get("bus") or "").upper()
    modello = str(info.get("modello") or "").strip()
    is_ssd = tipo == "SSD" or bus == "NVME"
    azione = "TRIM (ReTrim)" if is_ssd else ("Deframmentazione" if tipo == "HDD" else "Ottimizzazione (/O)")
    return tipo, modello, azione


def _analizza_singola_unita(
    lettera_clean: str,
    info: dict,
    is_admin: bool,
) -> dict:
    tipo, modello, azione = _media_e_azione(info)
    mod_label = modello or f"unità {lettera_clean}:"
    if not is_admin:
        return {
            "ok": True,
            "unita": lettera_clean,
            "tipo": tipo or "N/D",
            "modello": mod_label,
            "azione_consigliata": azione,
            "frammentazione_pct": None,
            "messaggio": (
                f"{lettera_clean}: ({mod_label}, {tipo or 'N/D'}) — Azione consigliata: {azione}. "
                "L'analisi dettagliata della frammentazione (defrag /A) richiede privilegi Admin."
            ),
        }

    try:
        res = subprocess.run(
            ["defrag", f"{lettera_clean}:", "/A", "/V"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=120,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or f"codice {res.returncode}").strip()
            return {
                "ok": False,
                "unita": lettera_clean,
                "tipo": tipo or "N/D",
                "modello": mod_label,
                "azione_consigliata": azione,
                "frammentazione_pct": None,
                "messaggio": f"Errore analisi {lettera_clean}: ({mod_label}): {err}",
            }
        pct = _estrai_frammentazione_pct(res.stdout or "")
        pct_str = f" | Frammentazione rilevata: {pct}%" if pct is not None else ""
        righe = [r.strip() for r in (res.stdout or "").splitlines() if r.strip()]
        dettaglio = " | ".join(righe[-2:]) if righe else "Analisi completata."
        return {
            "ok": True,
            "unita": lettera_clean,
            "tipo": tipo or "N/D",
            "modello": mod_label,
            "azione_consigliata": azione,
            "frammentazione_pct": pct,
            "messaggio": f"{lettera_clean}: ({mod_label}, {tipo or 'N/D'}){pct_str} — Consigliato: {azione}. {dettaglio}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "unita": lettera_clean,
            "tipo": tipo or "N/D",
            "modello": mod_label,
            "azione_consigliata": azione,
            "frammentazione_pct": None,
            "messaggio": f"Errore analisi {lettera_clean}: ({mod_label}): {exc}",
        }


def analizza_ottimizzazione_disco(
    lettera: str = "C",
    elenca_lettere_fn: Callable[[], list[str]] | None = None,
    mappa_info_fn: Callable[[list[str]], dict] | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
) -> dict:
    """Analizza lo stato di frammentazione/ottimizzazione di una o tutte le unità montate."""
    raw = str(lettera or "").strip().upper()
    is_admin = is_admin_fn() if is_admin_fn is not None else state_store.e_amministratore()
    if raw in ("TUTTI", "ALL", "*"):
        lettere = (elenca_lettere_fn or elenca_lettere_dischi)()
        if not lettere:
            return {"ok": False, "messaggio": "Nessuna unità disco montata rilevata."}
        info_map = (mappa_info_fn or mappa_info_dischi_fisici)(lettere)
        dettagli = [_analizza_singola_unita(l, info_map.get(l, {}), is_admin) for l in lettere]
        return {
            "ok": all(d["ok"] for d in dettagli),
            "unita": "TUTTI",
            "dettagli": dettagli,
            "messaggio": "\n".join(d["messaggio"] for d in dettagli),
        }

    lettera_clean, err = _valida_lettera_disco(lettera, elenca_lettere_fn=elenca_lettere_fn)
    if not lettera_clean:
        return {"ok": False, "unita": raw, "messaggio": err}
    info_map = (mappa_info_fn or mappa_info_dischi_fisici)([lettera_clean])
    return _analizza_singola_unita(lettera_clean, info_map.get(lettera_clean, {}), is_admin)


def _ottimizza_singola_media(
    lettera_clean: str,
    mod: str,
    info: dict,
    is_admin: bool,
    elenca_lettere_fn,
    mappa_info_fn,
    is_admin_fn,
) -> str:
    tipo = str(info.get("tipo") or "").upper()
    bus = str(info.get("bus") or "").upper()
    modello = info.get("modello") or f"unità {lettera_clean}:"
    is_ssd = bool(info and (tipo == "SSD" or bus == "NVME"))

    if mod == "trim":
        return esegui_trim_ssd(
            lettera_clean,
            elenca_lettere_fn=elenca_lettere_fn,
            mappa_info_fn=mappa_info_fn,
            is_admin_fn=is_admin_fn,
        )
    if mod == "defrag":
        if is_ssd:
            return (
                f"Operazione bloccata: l'unità {lettera_clean}: ({modello}) è un SSD/NVMe. "
                "La deframmentazione tradizionale è sconsigliata sugli SSD: usa TRIM/ReTrim (modalita='trim' o 'auto')."
            )
        return _esegui_defrag_elevato(
            [f"{lettera_clean}:", "/D", "/V"],
            f"{lettera_clean}: /D /V",
            f"Deframmentazione su {lettera_clean}: ({modello})",
            is_admin,
            timeout_sec=600,
        )

    # Modalità 'auto' media-aware
    if is_ssd:
        return esegui_trim_ssd(
            lettera_clean,
            elenca_lettere_fn=elenca_lettere_fn,
            mappa_info_fn=mappa_info_fn,
            is_admin_fn=is_admin_fn,
        )
    if tipo == "HDD":
        return _esegui_defrag_elevato(
            [f"{lettera_clean}:", "/D", "/V"],
            f"{lettera_clean}: /D /V",
            f"Deframmentazione su {lettera_clean}: ({modello})",
            is_admin,
            timeout_sec=600,
        )
    return _esegui_defrag_elevato(
        [f"{lettera_clean}:", "/O", "/V"],
        f"{lettera_clean}: /O /V",
        f"Ottimizzazione disco (/O) su {lettera_clean}: ({modello})",
        is_admin,
        timeout_sec=600,
    )


def ottimizza_disco(
    lettera: str = "C",
    modalita: str = "auto",
    elenca_lettere_fn: Callable[[], list[str]] | None = None,
    mappa_info_fn: Callable[[list[str]], dict] | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
) -> str:
    """Ottimizza in modo sicuro dischi HDD (deframmentazione /D) o SSD (TRIM /L).

    lettera: singola lettera ('C', 'D') oppure 'TUTTI'.
    modalita: 'auto' (media-aware), 'defrag' (solo HDD), 'trim' (solo SSD) o 'analizza'.
    """
    mod = str(modalita or "auto").strip().lower()
    if mod not in ("auto", "defrag", "trim", "analizza"):
        return f"Modalità non valida: '{modalita}'. Usa 'auto', 'defrag', 'trim' oppure 'analizza'."
    if mod == "analizza":
        return analizza_ottimizzazione_disco(
            lettera=lettera,
            elenca_lettere_fn=elenca_lettere_fn,
            mappa_info_fn=mappa_info_fn,
            is_admin_fn=is_admin_fn,
        )["messaggio"]

    raw = str(lettera or "").strip().upper()
    is_admin = is_admin_fn() if is_admin_fn is not None else state_store.e_amministratore()
    if raw in ("TUTTI", "ALL", "*"):
        lettere = (elenca_lettere_fn or elenca_lettere_dischi)()
        if not lettere:
            return "Nessuna unità disco montata da ottimizzare."
        if not is_admin and mod == "auto":
            return _esegui_defrag_elevato(
                ["/C", "/O", "/V"],
                "/C /O /V",
                "Ottimizzazione automatica di tutti i dischi (/C /O)",
                False,
                timeout_sec=600,
            )
        info_map = (mappa_info_fn or mappa_info_dischi_fisici)(lettere)
        risultati = [
            _ottimizza_singola_media(l, mod, info_map.get(l, {}), is_admin, elenca_lettere_fn, mappa_info_fn, is_admin_fn)
            for l in lettere
        ]
        return "\n".join(risultati)

    lettera_clean, err = _valida_lettera_disco(lettera, elenca_lettere_fn=elenca_lettere_fn)
    if not lettera_clean:
        return err
    info_map = (mappa_info_fn or mappa_info_dischi_fisici)([lettera_clean])
    return _ottimizza_singola_media(
        lettera_clean,
        mod,
        info_map.get(lettera_clean, {}),
        is_admin,
        elenca_lettere_fn,
        mappa_info_fn,
        is_admin_fn,
    )


def _esegui_trim_elevato_in_process(lettera_clean: str, modello: str) -> str:
    """Esegue defrag.exe /L /V direttamente quando il processo dispone già di privilegi amministrativi."""
    try:
        res = subprocess.run(
            ["defrag", f"{lettera_clean}:", "/L", "/V"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=120,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0:
            righe = [r.strip() for r in (res.stdout or "").splitlines() if r.strip()]
            riepilogo = " | ".join(righe[-3:]) if righe else "Operazione completata."
            return f"TRIM (ReTrim) completato su {lettera_clean}: ({modello}). {riepilogo}"
        dettaglio = (res.stderr or res.stdout or "").strip() or f"codice {res.returncode}"
        return f"Errore durante il TRIM su {lettera_clean}: ({modello}): {dettaglio}"
    except subprocess.TimeoutExpired:
        return f"Timeout durante l'esecuzione del TRIM su {lettera_clean}: ({modello})."
    except Exception as e:
        return f"Errore durante l'esecuzione del TRIM su {lettera_clean}:: {e}"


def esegui_trim_ssd(
    lettera: str = "C",
    elenca_lettere_fn: Callable[[], list[str]] | None = None,
    mappa_info_fn: Callable[[list[str]], dict] | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
) -> str:
    """Esegue il comando TRIM (ReTrim) su un'unità SSD Windows tramite defrag.exe /L (richiede privilegi Admin o UAC)."""
    lettera_clean, err = _valida_lettera_disco(lettera, elenca_lettere_fn=elenca_lettere_fn)
    if not lettera_clean:
        return err

    info_dischi = (mappa_info_fn or mappa_info_dischi_fisici)([lettera_clean])
    info = info_dischi.get(lettera_clean, {})
    tipo = str(info.get("tipo") or "").upper()
    bus = str(info.get("bus") or "").upper()
    modello = info.get("modello") or f"unità {lettera_clean}:"

    if info and tipo == "HDD" and bus != "NVME":
        return (
            f"Operazione bloccata: l'unità {lettera_clean}: ({modello}) è un HDD meccanico, non un SSD. "
            "Il comando TRIM è riservato agli SSD."
        )

    is_admin = is_admin_fn() if is_admin_fn is not None else state_store.e_amministratore()
    if is_admin:
        return _esegui_trim_elevato_in_process(lettera_clean, modello)

    parametri = f"{lettera_clean}: /L /V"
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "defrag.exe", parametri, None, 0)
        if ret > 32:
            return (
                f"Richiesta UAC confermata: comando TRIM (ReTrim) avviato su {lettera_clean}: ({modello}) "
                "tramite defrag.exe /L. L'operazione si completerà in background in pochi secondi."
            )
        return "Operazione annullata dall'utente nella finestra UAC di Windows."
    except Exception as e:
        return f"Errore durante l'avvio elevato del TRIM su {lettera_clean}:: {e}"


_NTFS_FS_SUBKEY = r"SYSTEM\CurrentControlSet\Control\FileSystem"
_NTFS_SNAPSHOT_KEY = "ntfs_tuning_snapshot"


def _leggi_ntfs_reg_valore(nome: str) -> int | None:
    """Legge un DWORD NTFS da HKLM\\...\\FileSystem mascherando i bit alti di sistema."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _NTFS_FS_SUBKEY) as key:
            val, _ = winreg.QueryValueEx(key, nome)
            if isinstance(val, int):
                return val & 0xF
    except OSError:
        return None
    return None


def stato_ntfs_tuning() -> dict:
    """Legge lo stato di NtfsDisableLastAccessUpdate e NtfsDisable8dot3NameCreation (zero subprocess)."""
    last_access = _leggi_ntfs_reg_valore("NtfsDisableLastAccessUpdate")
    dot3 = _leggi_ntfs_reg_valore("NtfsDisable8dot3NameCreation")
    last_access_off = last_access in (1, 3)
    dot3_off = dot3 == 1
    attivo = last_access_off and dot3_off
    return {
        "attivo": attivo,
        "last_access_raw": last_access,
        "disable_8dot3_raw": dot3,
        "last_access_disabilitato": last_access_off,
        "disable_8dot3_disabilitato": dot3_off,
        "messaggio": (
            f"NTFS SSD Tuning: {'ATTIVO ●' if attivo else 'PARZIALE/DEFAULT ○'} "
            f"(LastAccess={'OFF' if last_access_off else f'val={last_access}'}, "
            f"8dot3={'OFF' if dot3_off else f'val={dot3}'})."
        ),
    }


def _esegui_fsutil_batch(comandi: list[str], azione_label: str, is_admin_fn=None, esegui_elevato_fn=None) -> tuple[bool, bool, str]:
    """Esegue una lista di comandi fsutil in un unico prompt elevato."""
    ps_cmd = "; ".join(comandi)
    b64 = base64.b64encode(ps_cmd.encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
    param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"
    try:
        if esegui_elevato_fn is not None:
            return esegui_elevato_fn("powershell.exe", args, param_uac, timeout=15)
        return state_store.esegui_comando_elevato(
            "powershell.exe", args, param_uac, timeout=15, is_admin_fn=is_admin_fn
        )
    except OSError as exc:
        return False, False, f"Errore {azione_label}: {exc}"


def attiva_ntfs_tuning(
    state_file: str | None = None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Disabilita NTFS LastAccessUpdate (1) e creazione nomi brevi 8.3 (1) per ridurre scritture SSD/NVMe."""
    prima = stato_ntfs_tuning()
    if prima["attivo"]:
        return "NTFS SSD Tuning già attivo (LastAccess OFF e 8.3 OFF) ●."

    comandi = [
        "fsutil behavior set disablelastaccess 1 | Out-Null",
        "fsutil behavior set disable8dot3 1 | Out-Null",
    ]
    ok, usato_uac, dettaglio = _esegui_fsutil_batch(
        comandi, "attivazione NTFS SSD Tuning", is_admin_fn=is_admin_fn, esegui_elevato_fn=esegui_elevato_fn
    )
    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Attivazione NTFS SSD Tuning annullata nella finestra UAC."
        return f"Errore attivazione NTFS SSD Tuning: {dettaglio or 'comando fallito'}"

    target = state_file or GAMING_STATE_FILE
    with state_store.transazione_json(target):
        stato = state_store.carica_json_file(target)
        if _NTFS_SNAPSHOT_KEY not in stato:
            stato[_NTFS_SNAPSHOT_KEY] = {
                "last_access": prima["last_access_raw"] if prima["last_access_raw"] is not None else 2,
                "disable_8dot3": prima["disable_8dot3_raw"] if prima["disable_8dot3_raw"] is not None else 2,
            }
            state_store.salva_json_file(target, stato)

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    return f"NTFS SSD Tuning attivato ({tag}): LastAccess OFF e nomi brevi 8.3 OFF ●."


def ripristina_ntfs_tuning(
    state_file: str | None = None,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Ripristina i valori originali di NTFS LastAccessUpdate e 8.3 salvati in gaming_state.json."""
    target = state_file or GAMING_STATE_FILE
    stato = state_store.carica_json_file(target)
    snap = stato.get(_NTFS_SNAPSHOT_KEY) or {}
    orig_la = int(snap.get("last_access", 2))
    orig_83 = int(snap.get("disable_8dot3", 2))
    if orig_la not in (0, 1, 2, 3):
        orig_la = 2
    if orig_83 not in (0, 1, 2, 3):
        orig_83 = 2

    comandi = [
        f"fsutil behavior set disablelastaccess {orig_la} | Out-Null",
        f"fsutil behavior set disable8dot3 {orig_83} | Out-Null",
    ]
    ok, usato_uac, dettaglio = _esegui_fsutil_batch(
        comandi, "ripristino NTFS SSD Tuning", is_admin_fn=is_admin_fn, esegui_elevato_fn=esegui_elevato_fn
    )
    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Ripristino NTFS SSD Tuning annullato nella finestra UAC."
        return f"Errore ripristino NTFS SSD Tuning: {dettaglio or 'comando fallito'}"

    with state_store.transazione_json(target):
        stato_agg = state_store.carica_json_file(target)
        stato_agg.pop(_NTFS_SNAPSHOT_KEY, None)
        state_store.salva_json_file(target, stato_agg, rimuovi_se_vuoto=True)

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    return f"NTFS SSD Tuning ripristinato ai valori originali (LastAccess={orig_la}, 8.3={orig_83}, {tag}) ○."


_HIBER_POWER_SUBKEY = r"SYSTEM\CurrentControlSet\Control\Power"
_HIBERFIL_PATH = r"C:\hiberfil.sys"


def stato_ibernazione() -> dict:
    """Restituisce lo stato dell'ibernazione Windows e la dimensione stimata di C:\\hiberfil.sys."""
    abilitata = None
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _HIBER_POWER_SUBKEY, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "HibernateEnabled")
                abilitata = bool(int(val) == 1)
        except OSError:
            pass

    hiber_gb = 0.0
    file_presente = False
    try:
        if os.path.exists(_HIBERFIL_PATH):
            file_presente = True
            hiber_gb = round(os.path.getsize(_HIBERFIL_PATH) / (1024 ** 3), 2)
    except OSError:
        pass

    return {
        "abilitata": abilitata if abilitata is not None else file_presente,
        "hiberfil_presente": file_presente,
        "hiberfil_gb": hiber_gb,
    }


def imposta_ibernazione(
    abilita: bool,
    is_admin_fn=None,
    esegui_elevato_fn=None,
) -> str:
    """Attiva o disattiva l'ibernazione Windows (powercfg /h off|on) liberando hiberfil.sys su C:."""
    stato_prima = stato_ibernazione()
    flag = "on" if abilita else "off"
    comandi = [f"powercfg.exe /hibernate {flag} | Out-Null"]
    ok, usato_uac, dettaglio = _esegui_fsutil_batch(
        comandi,
        "ibernazione Windows",
        is_admin_fn=is_admin_fn,
        esegui_elevato_fn=esegui_elevato_fn,
    )
    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Modifica ibernazione annullata nella finestra UAC."
        return f"Errore modifica ibernazione: {dettaglio or 'comando fallito'}"

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    if not abilita:
        gb = stato_prima.get("hiberfil_gb") or 0.0
        extra = f" (~{gb:.2f} GB liberati da hiberfil.sys)" if gb > 0 else ""
        return f"Ibernazione Windows disattivata{extra} ({tag}) ●."
    return f"Ibernazione Windows riattivata ({tag}) ○."
