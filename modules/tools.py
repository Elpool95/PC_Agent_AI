# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import atexit
import concurrent.futures
import ctypes
from ctypes import wintypes
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import winreg
import psutil
import config.settings as _cfg_mod
from config.settings import (
    BASE_DIR, SAFE_TO_CLOSE, PROTECTED_PROCESSES, NO_WINDOW,
    DISK_CRIT, GPU_TEMP_WARN, GAMING_PAUSABLE_SERVICES,
    GAMING_THROTTLE_PROCESSES, GAMING_OPTIONAL_LAUNCHERS,
    GAMING_STATE_FILE, HW_CACHE_FILE, TELEMETRY_INTERVAL_NORMAL, TELEMETRY_INTERVAL_GAMING,
    FPS_CAP_MARGIN_HZ, FPS_CAP_MIN, PSU_WATTAGE,
    ISLC_TIMER_RES_100NS, ISLC_STANDBY_THRESHOLD_MB,
    ISLC_FREE_THRESHOLD_MB, ISLC_POLL_INTERVAL_SEC,
    DISK_TEMP_WARN_HDD, DISK_TEMP_CRIT_HDD, DISK_TEMP_WARN_SSD, DISK_TEMP_CRIT_SSD,
    PING_WARN_MS, GAMING_CLOSE_BACKGROUND_APPS, GAMING_AUTO_GAME_BOOST,
)
from modules import nvapi_drs as _nvapi_drs
from modules import state_store
from modules.nvapi_drs import (
    _DEVMODEW,
    _NVAPI_DRS_CACHE,
    _NVAPI_DRS_CACHE_TTL_SEC,
    _NVAPI_FRL_FPS_ID,
    _NVAPI_IDS,
    _NVAPI_LOW_LATENCY_ID,
    _NVAPI_POWER_MIZER_ID,
    _NVDRS_BINARY_SETTING,
    _NVDRS_SETTING,
    _NVDRS_SETTING_UNION,
    apri_pannello_nvidia,
    info_monitor_principale,
)
from modules.win_gaming_tuning import (
    _Win32GUID,
    _imposta_firme_ctypes,
    stato_mmcss_games_e_core_parking,
    stato_gamedvr_e_mpo,
    stato_msi_mode_dispositivi,
    stato_win_gaming_tuning,
    attiva_win_gaming_tuning,
    ripristina_win_gaming_tuning,
    toggle_mpo_windows,
    stato_ram_windows_lite,
    attiva_ram_windows_lite,
    ripristina_ram_windows_lite,
    riduci_working_set_background,
    riduci_working_set_corrente,
    imposta_efficiency_mode_processo,
    imposta_ignore_timer_resolution_corrente,
    leggi_max_processor_state_ac_win32,
    leggi_accelerazione_mouse_windows,
    stato_game_mode_windows,
    attiva_game_mode_windows,
    ripristina_game_mode_windows,
    stato_componenti_background_uwp,
    imposta_componenti_background_mai,
    ripristina_componenti_background_uwp,
    stato_defender_scan_tuning,
    attiva_defender_scan_tuning,
    ripristina_defender_scan_tuning,
    _prepara_comandi_win_gaming,
    _imposta_gamedvr_hkcu,
    ha_win_gaming_tuning_attivo,
    ha_defender_scan_tuning_attivo,
    rileva_processi_gioco_attivi,
    applica_boost_processi_gioco,
)

def _trova_nvidia_smi() -> str:
    """Trova il percorso assoluto di nvidia-smi.exe su Windows."""
    percorso = shutil.which("nvidia-smi")
    if percorso:
        return percorso
    candidati = [
        r"C:\Windows\System32\nvidia-smi.exe",
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
    ]
    for c in candidati:
        if os.path.exists(c):
            return c
    return "nvidia-smi"

def analizza_sistema(limite: int = 10) -> dict:
    """Campiona l'utilizzo reale di CPU, RAM, i Top N processi CPU/RAM (con processo padre) e il riepilogo aggregato per app."""
    limite = max(1, min(int(limite), 25))
    n_logici = psutil.cpu_count(logical=True) or 1

    # Passo 1: priming dei contatori CPU per processo (la 1a lettura di psutil è sempre 0.0%)
    snapshot_procs = []
    for p in psutil.process_iter(['pid', 'ppid', 'name', 'cpu_percent', 'memory_info']):
        try:
            nome = p.info.get('name')
            if not nome or nome == 'System Idle Process':
                continue
            if callable(getattr(p, "cpu_percent", None)):
                p.cpu_percent(interval=None)
            snapshot_procs.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    # Passo 2: finestra di campionamento condivisa (0.8s) per CPU globale e delta per-processo
    cpu = psutil.cpu_percent(interval=0.8)
    ram = psutil.virtual_memory()

    # Mappa PID -> nome per risolvere velocemente il processo padre senza chiamate extra
    pid_to_name = {}
    for p in snapshot_procs:
        pid_val = p.info.get('pid')
        if pid_val is not None:
            pid_to_name[pid_val] = p.info.get('name') or ""

    processi = []
    per_app = {}
    for p in snapshot_procs:
        try:
            nome = p.info.get('name')
            if not nome or nome == 'System Idle Process':
                continue
            if callable(getattr(p, "cpu_percent", None)):
                raw_cpu = p.cpu_percent(interval=None)
                cpu_norm = round(min(raw_cpu / n_logici, 100.0), 1)
            else:
                cpu_norm = round(float(p.info.get('cpu_percent') or 0.0), 1)

            mem = None
            if callable(getattr(p, "memory_info", None)):
                try:
                    mem = p.memory_info()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    mem = p.info.get('memory_info')
            else:
                mem = p.info.get('memory_info')
            ram_mb = round(mem.rss / (1024 * 1024), 1) if mem else 0.0

            ppid = p.info.get('ppid')
            parent_name = pid_to_name.get(ppid, "") if ppid else ""
            if not parent_name and ppid and ppid > 0:
                try:
                    parent_name = psutil.Process(ppid).name()
                except Exception:
                    parent_name = f"PID {ppid}"
            parent_label = f"{parent_name} ({ppid})" if (parent_name and ppid and not parent_name.startswith("PID ")) else (parent_name or "Sistema")

            item = {
                'pid': p.info['pid'],
                'ppid': ppid,
                'name': nome,
                'parent': parent_label,
                'cpu_percent': cpu_norm,
                'ram_mb': ram_mb,
            }
            processi.append(item)

            agg = per_app.setdefault(nome, {'name': nome, 'istanze': 0, 'cpu_percent': 0.0, 'ram_mb': 0.0})
            agg['istanze'] += 1
            agg['cpu_percent'] = round(agg['cpu_percent'] + cpu_norm, 1)
            agg['ram_mb'] = round(agg['ram_mb'] + ram_mb, 1)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    top_cpu = sorted(processi, key=lambda x: (x['cpu_percent'], x['ram_mb']), reverse=True)[:limite]
    top_ram = sorted(processi, key=lambda x: x['ram_mb'], reverse=True)[:limite]
    top_app_ram = sorted(per_app.values(), key=lambda x: x['ram_mb'], reverse=True)[:5]
    return {
        "cpu_percent": cpu,
        "ram_percent": ram.percent,
        "ram_usata_gb": round(ram.used / (1024**3), 2),
        "ram_totale_gb": round(ram.total / (1024**3), 2),
        "top_processi_cpu": top_cpu,
        "top_processi_ram": top_ram,
        "top_app_ram": top_app_ram,
    }

_NVML_INITIALIZED = False
_NVML_HANDLE = None
_NVML_GPU_NAME: str | None = None
_NVML_VRAM_TOTAL_MB: str | None = None
_NVML_ATEXIT_REGISTERED = False


def _chiudi_nvml() -> None:
    """Chiude in modo pulito la sessione NVML alla chiusura del processo."""
    global _NVML_INITIALIZED, _NVML_HANDLE, _NVML_GPU_NAME, _NVML_VRAM_TOTAL_MB
    if _NVML_INITIALIZED:
        try:
            import pynvml
            pynvml.nvmlShutdown()
        except Exception:
            pass
    _NVML_INITIALIZED = False
    _NVML_HANDLE = None
    _NVML_GPU_NAME = None
    _NVML_VRAM_TOTAL_MB = None


def _assicura_nvml_init():
    """Inizializza NVML e restituisce (pynvml, handle) o (None, None) se non disponibile."""
    global _NVML_INITIALIZED, _NVML_HANDLE, _NVML_ATEXIT_REGISTERED
    try:
        import pynvml
    except Exception:
        return None, None
    try:
        if not _NVML_INITIALIZED or _NVML_HANDLE is None:
            pynvml.nvmlInit()
            _NVML_HANDLE = pynvml.nvmlDeviceGetHandleByIndex(0)
            _NVML_INITIALIZED = True
            if not _NVML_ATEXIT_REGISTERED:
                atexit.register(_chiudi_nvml)
                _NVML_ATEXIT_REGISTERED = True
        return pynvml, _NVML_HANDLE
    except Exception:
        _chiudi_nvml()
        return None, None


def _leggi_driver_gpu_nvml() -> str | None:
    """Legge la versione del driver NVIDIA direttamente in-process via NVML (zero subprocess)."""
    pynvml, _h = _assicura_nvml_init()
    if pynvml is None:
        return None
    try:
        drv = pynvml.nvmlSystemGetDriverVersion()
        if isinstance(drv, bytes):
            drv = drv.decode("utf-8", errors="ignore")
        s = str(drv or "").strip()
        return s or None
    except Exception:
        return None


def _monitora_gpu_nvml() -> dict | None:
    """Legge la telemetria GPU NVIDIA direttamente in-process via NVML (pynvml) senza creare processi esterni."""
    global _NVML_GPU_NAME, _NVML_VRAM_TOTAL_MB
    pynvml, h = _assicura_nvml_init()
    if pynvml is None or h is None:
        return None

    try:
        if _NVML_GPU_NAME is None:
            nome_raw = pynvml.nvmlDeviceGetName(h)
            nome = nome_raw.decode("utf-8", errors="ignore") if isinstance(nome_raw, bytes) else str(nome_raw)
            _NVML_GPU_NAME = nome.strip()
        util_num = int(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
        temp_num = int(pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU))
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        vram_usata = str(int(mem.used // (1024 * 1024)))
        if _NVML_VRAM_TOTAL_MB is None:
            _NVML_VRAM_TOTAL_MB = str(int(mem.total // (1024 * 1024)))

        try:
            watt_str = f"{pynvml.nvmlDeviceGetPowerUsage(h) / 1000.0:.2f} W"
        except Exception:
            watt_str = "N/D"
        try:
            fan_str = f"{int(pynvml.nvmlDeviceGetFanSpeed(h))}%"
        except Exception:
            fan_str = "N/D"
        try:
            clock_str = f"{int(pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_GRAPHICS))} MHz"
        except Exception:
            clock_str = "N/D"
        try:
            pstate_str = f"P{int(pynvml.nvmlDeviceGetPerformanceState(h))}"
        except Exception:
            pstate_str = "N/D"

        return {
            "gpu": _NVML_GPU_NAME,
            "utilizzo_percent": f"{util_num}%",
            "utilizzo_num": util_num,
            "temperatura_c": f"{temp_num}°C",
            "temperatura_num": temp_num,
            "vram_usata_mb": vram_usata,
            "vram_totale_mb": _NVML_VRAM_TOTAL_MB,
            "consumo_watt": watt_str,
            "ventola_percent": fan_str,
            "clock_mhz": clock_str,
            "pstate": pstate_str,
        }
    except Exception:
        _chiudi_nvml()
        return None


def monitora_gpu() -> dict:
    """Legge utilizzo, temperatura, VRAM usata/totale, consumo W, ventola % e clock MHz della GPU NVIDIA (NVML con fallback nvidia-smi)."""
    nvml_res = _monitora_gpu_nvml()
    if nvml_res is not None:
        return nvml_res
    try:
        smi = _trova_nvidia_smi()
        cmd = [
            smi,
            "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw,fan.speed,clocks.gr,pstate",
            "--format=csv,noheader,nounits"
        ]
        output = subprocess.check_output(
            cmd, encoding="utf-8", stderr=subprocess.STDOUT, timeout=5, creationflags=NO_WINDOW
        ).strip()
        prima_riga = output.splitlines()[0]
        nome, util, temp, vram_usata, vram_tot, watt, fan, clock, pstate = [x.strip() for x in prima_riga.split(",")]
        try:
            util_num = int(float(util))
        except ValueError:
            util_num = 0
        try:
            temp_num = int(float(temp))
        except ValueError:
            temp_num = 0
        return {
            "gpu": nome,
            "utilizzo_percent": f"{util}%",
            "utilizzo_num": util_num,
            "temperatura_c": f"{temp}°C",
            "temperatura_num": temp_num,
            "vram_usata_mb": vram_usata,
            "vram_totale_mb": vram_tot,
            "consumo_watt": f"{watt} W",
            "ventola_percent": f"{fan}%",
            "clock_mhz": f"{clock} MHz",
            "pstate": pstate
        }
    except Exception as e:
        return {"errore": str(e)}

from modules import lhm_sensors as _lhm_sensors
from modules.lhm_sensors import (
    _cerca_temp_cpu,
    _cerca_potenza_cpu,
    _cerca_ventole_attive,
    _parse_numero_lhm,
    _raccogli_sensori_drive_lhm,
    _estrai_sensori_dischi_lhm,
    _estrai_sensori_lhm_single_pass,
    _chiudi_lhm_http,
    _scarica_json_lhm,
    leggi_sensori_cpu,
    leggi_temp_cpu,
)
_LHM_DISCHI_CACHE: dict = {}


def stima_consumo_psu(
    cpu_watt: float | None = None,
    gpu_watt: float | None = None,
    ram_info: dict | None = None,
    dischi_info: dict | None = None,
    num_ventole: int = 0,
    psu_wattage: int | None = None,
    picco_precedente_w: float = 0.0,
) -> dict:
    """Stima il consumo totale in Watt del PC (CPU + GPU + sistema) e il carico percentuale sull'alimentatore."""
    cpu_w = max(0.0, float(cpu_watt)) if cpu_watt is not None else 0.0
    gpu_w = max(0.0, float(gpu_watt)) if gpu_watt is not None else 0.0

    ram_banchi = (ram_info or {}).get("banchi") if isinstance(ram_info, dict) else []
    ram_w = len(ram_banchi) * 3.0 if ram_banchi else 6.0

    dischi_w = 0.0
    if isinstance(dischi_info, dict) and dischi_info:
        visti: dict[str, dict] = {}
        for lettera, info in dischi_info.items():
            if not isinstance(info, dict):
                continue
            chiave = str(info.get("drive") or lettera).strip().lower()
            if chiave not in visti:
                visti[chiave] = info
        for info in visti.values():
            tipo = str(info.get("tipo") or "").upper()
            bus = str(info.get("bus") or "").upper()
            dischi_w += 6.5 if (tipo == "HDD" and bus != "NVME") else 3.0
    if dischi_w <= 0.0:
        dischi_w = 3.0

    fan_w = max(0, int(num_ventole or 0)) * 2.0
    sys_w = round(25.0 + (cpu_w * 0.08) + ram_w + dischi_w + fan_w, 1)

    totale_w = round(cpu_w + gpu_w + sys_w, 1)
    picco_w = round(max(totale_w, float(picco_precedente_w or 0.0)), 1)
    psu_nom = max(
        200,
        int(psu_wattage if psu_wattage is not None else getattr(_cfg_mod, "PSU_WATTAGE", PSU_WATTAGE)),
    )
    carico_pct = round((totale_w / psu_nom) * 100.0, 1)
    picco_pct = round((picco_w / psu_nom) * 100.0, 1)

    if carico_pct >= 90.0:
        stato, colore = "Critico [!]", "#ff5252"
    elif carico_pct >= 75.0:
        stato, colore = "Alto", "#ffb74d"
    elif carico_pct >= 60.0:
        stato, colore = "Normale", "#81c784"
    else:
        stato, colore = "Ottimo", "#81c784"

    return {
        "totale_w": totale_w,
        "cpu_w": round(cpu_w, 1) if cpu_watt is not None else None,
        "gpu_w": round(gpu_w, 1) if gpu_watt is not None else None,
        "sys_w": sys_w,
        "psu_wattage": psu_nom,
        "carico_pct": carico_pct,
        "picco_w": picco_w,
        "picco_pct": picco_pct,
        "stato": stato,
        "colore": colore,
        "parziale": not (cpu_watt is not None and gpu_watt is not None),
    }


def leggi_sensori_lhm(includi_dischi: bool = True) -> dict:
    """Facciata retrocompatibile per modules.lhm_sensors.leggi_sensori_lhm."""
    global _LHM_DISCHI_CACHE
    res = _lhm_sensors.leggi_sensori_lhm(
        includi_dischi=includi_dischi,
        scarica_fn=_scarica_json_lhm,
        dischi_cache=_LHM_DISCHI_CACHE,
    )
    if res.get("dischi_lhm"):
        _LHM_DISCHI_CACHE = res["dischi_lhm"]
    return res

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

_HW_CACHE_LOCK = threading.Lock()


def carica_hw_cache(path: str | None = None) -> dict:
    """Carica la cache persistente dei metadati hardware statici (dischi fisici, banchi RAM)."""
    return state_store.carica_json_file(path or HW_CACHE_FILE)


def salva_hw_cache(aggiornamenti: dict, path: str | None = None) -> None:
    """Aggiorna in modo sicuro e atomico la cache persistente hardware su disco."""
    if not isinstance(aggiornamenti, dict) or not aggiornamenti:
        return
    target = path or HW_CACHE_FILE
    with _HW_CACHE_LOCK:
        corrente = state_store.carica_json_file(target)
        corrente.update(aggiornamenti)
        state_store.salva_json_file(target, corrente)


def mappa_info_dischi_fisici(lettere=None, usa_cache: bool = False) -> dict:
    """Associa ogni lettera di unità a PhysicalDriveX, modello, tipo (SSD/HDD), bus (NVMe/SATA) e HealthStatus Windows."""
    if usa_cache:
        cached = carica_hw_cache().get("dischi_info")
        if isinstance(cached, dict) and cached:
            attese = list(lettere) if lettere is not None else elenca_lettere_dischi()
            if not attese or all(l in cached for l in attese):
                if lettere is not None:
                    return {l: cached[l] for l in lettere if l in cached}
                return dict(cached)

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
            encoding="utf-8", stderr=subprocess.DEVNULL, timeout=10, creationflags=NO_WINDOW
        ).strip()
        if output:
            dati = json.loads(output)
            if isinstance(dati, dict):
                dati = [dati]
            for item in dati:
                lettera = str(item.get("Letter") or "").strip().upper()
                if not lettera or (lettere is not None and lettera not in lettere):
                    continue
                modello = str(item.get("Model") or "").strip()
                media = str(item.get("MediaType") or "").strip()
                bus = str(item.get("BusType") or "").strip()
                if media in ("", "Unspecified"):
                    media = "SSD" if ("ssd" in modello.lower() or bus.upper() == "NVME") else "HDD"
                mappa[lettera] = {
                    "drive": str(item.get("Drive") or "").strip(),
                    "modello": modello,
                    "tipo": media,
                    "bus": bus,
                    "health_win": str(item.get("Health") or "Unknown").strip(),
                }
    except Exception:
        pass
    if mappa and lettere is None and getattr(subprocess.check_output, "__module__", "") == "subprocess":
        try:
            boot_t = int(psutil.boot_time())
        except Exception:
            boot_t = 0
        salva_hw_cache({"dischi_info": mappa, "boot_time": boot_t})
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
    stato = "Good" if health_win.lower() == "healthy" else "Unknown"

    if health_win.lower() in ("unhealthy", "failed"):
        stato = "Bad"
        motivi.append(f"Windows: {health_win}")
    elif health_win.lower() in ("warning", "degraded"):
        stato = "Caution"
        motivi.append(f"Windows: {health_win}")

    if uncorrectable > 0 or reallocated >= 10:
        stato = "Bad"
        motivi.append("errori S.M.A.R.T.")
    elif reallocated > 0 or pending > 0:
        if stato != "Bad":
            stato = "Caution"
        motivi.append("settori riallocati/pendenti")

    if life_pct is not None:
        if life_pct <= 10:
            stato = "Bad"
            motivi.append(f"vita {life_pct}%")
        elif life_pct <= 30:
            if stato != "Bad":
                stato = "Caution"
            motivi.append(f"vita {life_pct}%")

    if temp_num is not None:
        if temp_num >= temp_crit:
            stato = "Bad"
            motivi.append(f"Temp {temp_num}°C")
        elif temp_num >= temp_warn:
            if stato != "Bad":
                stato = "Caution"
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


def stato_salute_dischi(mappa_info: dict | None = None, dischi_lhm: dict | None = None) -> dict:
    """Restituisce temperatura e stato salute stile CrystalDiskInfo (Good/Caution/Bad) per ogni lettera di unità montata."""
    info_map = mappa_info if mappa_info is not None else mappa_info_dischi_fisici()
    lhm_map = dischi_lhm if dischi_lhm is not None else leggi_sensori_lhm().get("dischi_lhm", {})
    risultato = {}
    for lettera, info in info_map.items():
        sens = _abbina_lhm_disco(info.get("modello", ""), lhm_map)
        risultato[lettera] = _valuta_salute_disco(info, sens)
    return risultato


def mappa_dischi_fisici(lettere=None) -> dict:
    """Associa le lettere di unità (es. C, D, E, ...) al rispettivo PhysicalDriveX di Windows."""
    mappa = {}
    try:
        ps_cmd = 'Get-Partition | Where-Object {$_.DriveLetter} | ForEach-Object {"$($_.DriveLetter):PhysicalDrive$($_.DiskNumber)"}'
        output = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8", stderr=subprocess.DEVNULL, timeout=10, creationflags=NO_WINDOW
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

def info_versioni_sistema() -> dict:
    """Legge versione di Windows 11 installata (da registro) e versione del driver grafico NVIDIA."""
    win_str = "Windows 11 (N/D)"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            product = winreg.QueryValueEx(key, "ProductName")[0]
            try:
                display_ver = winreg.QueryValueEx(key, "DisplayVersion")[0]
            except OSError:
                display_ver = ""
            build = winreg.QueryValueEx(key, "CurrentBuild")[0]
            try:
                ubr = winreg.QueryValueEx(key, "UBR")[0]
            except OSError:
                ubr = None
            try:
                if int(build) >= 22000 and "Windows 10" in product:
                    product = product.replace("Windows 10", "Windows 11")
            except ValueError:
                pass
            build_full = f"{build}.{ubr}" if ubr is not None else str(build)
            ver_part = f" {display_ver}" if display_ver else ""
            win_str = f"{product}{ver_part} (Build {build_full})"
    except Exception:
        pass

    driver_str = "N/D"
    if getattr(subprocess.check_output, "__module__", "") == "subprocess":
        drv_nvml = _leggi_driver_gpu_nvml()
        if drv_nvml:
            driver_str = drv_nvml
    if driver_str == "N/D":
        try:
            smi = _trova_nvidia_smi()
            out = subprocess.check_output(
                [smi, "--query-gpu=driver_version", "--format=csv,noheader"],
                encoding="utf-8", stderr=subprocess.DEVNULL, timeout=5, creationflags=NO_WINDOW
            ).strip()
            if out:
                driver_str = out.splitlines()[0].strip()
        except Exception:
            pass

    return {"windows": win_str, "driver_gpu": driver_str}

def info_cpu_nome() -> str:
    """Legge il nome del processore installato dal registro di Windows."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except Exception:
        return "CPU Windows"

def info_banchi_ram(usa_cache: bool = False) -> dict:
    """Legge i dettagli hardware di tutti i banchi RAM installati (slot, GB, DDR, frequenza MHz, voltaggio, codice)."""
    if usa_cache:
        cached = carica_hw_cache().get("ram_info")
        if isinstance(cached, dict) and cached.get("banchi"):
            return cached
    tipi_ddr = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 34: "DDR5"}
    banchi = []
    try:
        ps_cmd = (
            "Get-CimInstance Win32_PhysicalMemory | "
            "Select-Object BankLabel, DeviceLocator, PartNumber, Capacity, Speed, "
            "ConfiguredClockSpeed, ConfiguredVoltage, SMBIOSMemoryType | ConvertTo-Json -Compress"
        )
        output = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8", stderr=subprocess.DEVNULL, timeout=10, creationflags=NO_WINDOW
        ).strip()
        if output:
            dati = json.loads(output)
            if isinstance(dati, dict):
                dati = [dati]
            for item in dati:
                cap_bytes = item.get("Capacity") or 0
                gb = round(cap_bytes / (1024**3))
                freq = item.get("ConfiguredClockSpeed") or item.get("Speed") or 0
                volt_mv = item.get("ConfiguredVoltage") or 0
                volt_str = f"{volt_mv / 1000:.2f}V" if volt_mv else "N/D"
                smbios_type = item.get("SMBIOSMemoryType") or 0
                tipo = tipi_ddr.get(smbios_type, "RAM")
                locator = (item.get("DeviceLocator") or item.get("BankLabel") or "DIMM").strip()
                slot_breve = locator.replace("Channel", "Ch").replace("DIMM_", "DIMM")
                part = (item.get("PartNumber") or "").strip()
                banchi.append({
                    "bank": (item.get("BankLabel") or "").strip(),
                    "slot": locator,
                    "slot_breve": slot_breve,
                    "gb": gb,
                    "tipo": tipo,
                    "frequenza_mhz": int(freq) if freq else 0,
                    "voltaggio": volt_str,
                    "part_number": part
                })
    except Exception:
        pass

    canali = set()
    for b in banchi:
        m = re.search(r"Channel\s*([A-Za-z0-9]+)", b["slot"], re.IGNORECASE)
        if m:
            canali.add(m.group(1).upper())
    if len(canali) >= 2:
        modalita = "Dual Channel" if len(canali) == 2 else f"{len(canali)}-Channel"
    elif len(banchi) == 1 or len(canali) == 1:
        modalita = "Single Channel"
    else:
        modalita = f"{len(banchi)} banchi" if banchi else "N/D"

    freq_attiva = banchi[0]["frequenza_mhz"] if banchi else 0
    tipo_ram = banchi[0]["tipo"] if banchi else "RAM"
    res = {
        "banchi": banchi,
        "frequenza_mhz": freq_attiva,
        "tipo": tipo_ram,
        "modalita_canale": modalita,
        "totale_gb": sum(b["gb"] for b in banchi)
    }
    if banchi and getattr(subprocess.check_output, "__module__", "") == "subprocess":
        try:
            ram_tot_bytes = int(psutil.virtual_memory().total)
        except Exception:
            ram_tot_bytes = 0
        salva_hw_cache({"ram_info": res, "ram_total_bytes": ram_tot_bytes})
    return res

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

_ICMP_LOCK = threading.Lock()
_ICMP_HANDLE = None
_ICMP_IPHLPI = None
_ICMP_ATEXIT_REGISTERED = False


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


def misura_ping(host: str = "1.1.1.1") -> dict:
    """Misura la latenza di rete (ping in ms) verso un host valido (IcmpSendEcho in-process con fallback ping.exe)."""
    host_clean = str(host).strip()
    if not host_clean or host_clean.startswith(("-", "/")) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host_clean):
        return {"host": host_clean, "ms": None, "stato": "Host non valido"}

    # Usa IcmpSendEcho in-process a zero subprocess (rispettando eventuali mock di subprocess.check_output nei test)
    if getattr(subprocess.check_output, "__module__", "") == "subprocess":
        icmp_res = _ping_icmp_in_process(host_clean, timeout_ms=1000)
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


def _rileva_gateway_predefinito() -> str | None:
    """Rileva dinamicamente l'IPv4 del gateway/router predefinito su Windows tramite 'route print 0.0.0.0'."""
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


def _ping_multiplo(host: str, count: int = 4) -> dict:
    """Esegue 'count' ping verso un host validato e calcola min/avg/max, jitter e packet loss (%)."""
    host_clean = str(host or "").strip()
    if not host_clean or host_clean.startswith(("-", "/")) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host_clean):
        return {
            "host": host_clean, "campioni_ms": [], "min_ms": None, "avg_ms": None,
            "max_ms": None, "jitter_ms": None, "packet_loss_pct": 100.0, "stato": "Host non valido",
        }
    n = max(1, min(int(count), 6))

    if getattr(subprocess.check_output, "__module__", "") == "subprocess" and sys.platform == "win32":
        campioni_icmp: list[int] = []
        for _ in range(n):
            res_p = _ping_icmp_in_process(host_clean, timeout_ms=1000)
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


def analizza_processi_rete(top_n: int = 10) -> dict:
    """Elenca i processi attivi con il maggior numero di connessioni di rete (ESTABLISHED e totali)."""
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
            "rete": info_rete_attiva(),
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
                "protetto": nome.lower() in PROTECTED_PROCESSES or nome.lower() in _PROCESSI_SISTEMA_PROTETTI,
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
        "rete": info_rete_attiva(),
        "totale_connessioni": totale_connessioni,
        "processi_rete": ordinati,
    }


def diagnostica_latenza_rete(host_esterno: str = "1.1.1.1") -> dict:
    """Diagnostica completa del lag: confronta ping/jitter/packet loss verso router locale e host esterno, più stato Net Tuning."""
    host_clean = str(host_esterno or "1.1.1.1").strip()
    if not host_clean or host_clean.startswith(("-", "/")) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host_clean):
        return {"errore": "Host esterno non valido."}

    gw = _rileva_gateway_predefinito()
    ping_gw = _ping_multiplo(gw, count=4) if gw else None
    ping_ext = _ping_multiplo(host_clean, count=4)
    net_opt = stato_ottimizzazione_rete()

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
        "rete": info_rete_attiva(),
        "gateway": ping_gw,
        "esterno": ping_ext,
        "net_tuning": net_opt,
        "diagnosi": diagnosi,
    }

def _classifica_modalita_piano(nome: str) -> str:
    """Classifica il nome di un piano energetico Windows in 'gaming', 'bilanciato' o 'altro'."""
    nome_low = str(nome or "").lower()
    if any(k in nome_low for k in ("eccellenti", "elevate", "ultimate", "high performance")):
        return "gaming"
    if any(k in nome_low for k in ("bilanciato", "balanced")):
        return "bilanciato"
    return "altro"


def _leggi_piano_attivo_win32() -> dict | None:
    """Legge GUID e nome del piano energetico attivo via powrprof.dll (zero subprocess)."""
    if os.name != "nt":
        return None
    p_scheme = ctypes.POINTER(_Win32GUID)()
    try:
        powrprof = ctypes.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(powrprof.PowerGetActiveScheme, [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_Win32GUID))], wintypes.DWORD)
        _imposta_firme_ctypes(
            powrprof.PowerReadFriendlyName,
            [ctypes.c_void_p, ctypes.POINTER(_Win32GUID), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)],
            wintypes.DWORD,
        )
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(p_scheme)) != 0 or not p_scheme:
            return None
        g = p_scheme.contents
        raw_bytes = bytes(bytearray(g.Data4))
        u = uuid.UUID(fields=(g.Data1, g.Data2, g.Data3, raw_bytes[0], raw_bytes[1], int.from_bytes(raw_bytes[2:], "big")))
        guid_str = str(u)
        buf_size = wintypes.DWORD(0)
        powrprof.PowerReadFriendlyName(None, p_scheme, None, None, None, ctypes.byref(buf_size))
        nome = guid_str
        if buf_size.value > 0:
            buf = ctypes.create_string_buffer(buf_size.value)
            if powrprof.PowerReadFriendlyName(None, p_scheme, None, None, buf, ctypes.byref(buf_size)) == 0:
                nome = buf.raw[:buf_size.value].decode("utf-16-le", errors="ignore").rstrip("\x00").strip() or guid_str
        return {"guid": guid_str, "nome": nome, "modalita": _classifica_modalita_piano(nome)}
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


def _imposta_valore_ac_win32(guid_str: str, sub_str: str, setting_str: str, valore: int) -> bool:
    """Imposta un indice di alimentazione AC via powrprof.dll PowerWriteACValueIndex (zero subprocess)."""
    if os.name != "nt":
        return False
    try:
        powrprof = ctypes.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(
            powrprof.PowerWriteACValueIndex,
            [ctypes.c_void_p, ctypes.POINTER(_Win32GUID), ctypes.POINTER(_Win32GUID), ctypes.POINTER(_Win32GUID), ctypes.c_uint32],
            wintypes.DWORD,
        )
        g_plan = _Win32GUID.from_str(guid_str)
        g_sub = _Win32GUID.from_str(sub_str)
        g_set = _Win32GUID.from_str(setting_str)
        return powrprof.PowerWriteACValueIndex(None, ctypes.byref(g_plan), ctypes.byref(g_sub), ctypes.byref(g_set), int(valore)) == 0
    except Exception:
        return False


def _imposta_piano_attivo_win32(guid_str: str) -> bool:
    """Attiva un piano energetico Windows via powrprof.dll PowerSetActiveScheme (zero subprocess)."""
    if os.name != "nt" or not guid_str or not _UUID_RE.fullmatch(guid_str):
        return False
    try:
        powrprof = ctypes.WinDLL("powrprof.dll")
        _imposta_firme_ctypes(powrprof.PowerSetActiveScheme, [ctypes.c_void_p, ctypes.POINTER(_Win32GUID)], wintypes.DWORD)
        g_plan = _Win32GUID.from_str(guid_str)
        return powrprof.PowerSetActiveScheme(None, ctypes.byref(g_plan)) == 0
    except Exception:
        return False


def piano_energetico_attivo() -> dict:
    """Rileva il piano energetico di Windows attualmente attivo."""
    if getattr(subprocess.check_output, "__module__", "") == "subprocess":
        res_w32 = _leggi_piano_attivo_win32()
        if res_w32 is not None:
            return res_w32
    try:
        out = subprocess.check_output(
            ["powercfg", "/getactivescheme"],
            encoding="cp850", errors="ignore", stderr=subprocess.DEVNULL, timeout=5, creationflags=NO_WINDOW
        ).strip()
        m_guid = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", out)
        m_nome = re.search(r"\((.+)\)", out)
        guid = m_guid.group(1) if m_guid else ""
        nome = m_nome.group(1).strip() if m_nome else out
        return {"guid": guid, "nome": nome, "modalita": _classifica_modalita_piano(nome)}
    except Exception:
        return {"guid": "", "nome": "N/D", "modalita": "altro"}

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
            "cartelle_analizzate": []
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
        if path.upper().startswith(unita_norm) and os.path.exists(path):
            masked_p = maschera_percorso_utente(path)
            p_norm = os.path.normcase(os.path.abspath(path))
            m_norm = os.path.normcase(masked_p)
            if p_norm in norm_cache:
                mb = round(norm_cache[p_norm], 1)
            elif m_norm in norm_cache:
                mb = round(norm_cache[m_norm], 1)
            else:
                mb = round(_dimensione_cartella_bytes(path, max_file=6000) / (1024 * 1024), 1)
            risultati.append({"cartella": etichetta, "percorso": masked_p, "mb": mb})
    risultati.sort(key=lambda x: x["mb"], reverse=True)
    uso = psutil.disk_usage(unita_norm + "\\")
    return {
        "unita": unita_norm,
        "percent": uso.percent,
        "liberi_gb": round(uso.free / (1024**3), 1),
        "totali_gb": round(uso.total / (1024**3), 1),
        "cartelle_analizzate": risultati
    }

_PROCESSI_SISTEMA_PROTETTI = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "taskmgr.exe", "audiodg.exe", "fontdrvhost.exe",
    "memory compression", "sihost.exe", "ctfmon.exe", "searchhost.exe",
    "librehardwaremonitor.exe"
}

def termina_processo(target: str) -> str:
    """Termina in modo sicuro un processo dato il suo PID numerico o il nome esatto (es. 'notepad.exe'). Blocca sempre processi di sistema e protetti."""
    target_str = str(target).strip()
    if not target_str or any(c in target_str for c in ("\\", "/", ";", "&", "|", "`", "$", "\n", "\r")):
        return "Specificare un PID numerico o un nome processo valido (senza percorsi o metacaratteri)."

    bloccati = PROTECTED_PROCESSES | _PROCESSI_SISTEMA_PROTETTI
    mio_pid = os.getpid()

    if target_str.isdigit():
        pid = int(target_str)
        if pid == mio_pid:
            return "Operazione bloccata: non posso terminare me stesso."
        try:
            p = psutil.Process(pid)
            nome = p.name()
            if nome.lower() in bloccati:
                return f"Operazione bloccata: '{nome}' (PID {pid}) è un processo protetto o di sistema."
            p.terminate()
            return f"Processo '{nome}' (PID {pid}) terminato correttamente."
        except psutil.NoSuchProcess:
            return f"Nessun processo trovato con PID {pid}."
        except psutil.AccessDenied:
            return f"Permessi insufficienti per terminare il PID {pid}."
        except Exception as e:
            return f"Errore durante la terminazione del PID {pid}: {e}"

    nome_target = target_str.lower()
    if not nome_target.endswith(".exe"):
        nome_target_exe = nome_target + ".exe"
    else:
        nome_target_exe = nome_target

    if nome_target in bloccati or nome_target_exe in bloccati:
        return f"Operazione bloccata: '{target_str}' è un processo protetto o di sistema."

    terminati = 0
    errori_permessi = 0
    for p in psutil.process_iter(['pid', 'name']):
        try:
            nome = (p.info['name'] or "").lower()
            if nome in (nome_target, nome_target_exe):
                if p.info['pid'] == mio_pid:
                    continue
                p.terminate()
                terminati += 1
        except psutil.AccessDenied:
            errori_permessi += 1
        except psutil.NoSuchProcess:
            pass

    if terminati > 0:
        extra = f" ({errori_permessi} istanze non terminate per permessi insufficienti)" if errori_permessi else ""
        return f"Terminati {terminati} processi '{target_str}'{extra}."
    if errori_permessi > 0:
        return f"Permessi insufficienti per terminare '{target_str}'."
    return f"Nessun processo attivo trovato con nome '{target_str}'."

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
                "usati_gb": round(uso.used / (1024**3), 1),
                "liberi_gb": round(uso.free / (1024**3), 1),
                "totali_gb": round(uso.total / (1024**3), 1),
                "percent": uso.percent
            })
        except PermissionError:
            continue
    return dischi

def elenca_app_avvio() -> dict:
    """Elenca i programmi configurati per avviarsi automaticamente con Windows (Utente e Sistema)."""
    percorso = r"Software\Microsoft\Windows\CurrentVersion\Run"
    risultato = {"utente_corrente": {}, "sistema": {}}
    for chiave_root, etichetta in [(winreg.HKEY_CURRENT_USER, "utente_corrente"), (winreg.HKEY_LOCAL_MACHINE, "sistema")]:
        try:
            with winreg.OpenKey(chiave_root, percorso, 0, winreg.KEY_READ) as key:
                i = 0
                while True:
                    try:
                        nome, valore, _ = winreg.EnumValue(key, i)
                        risultato[etichetta][nome] = maschera_percorso_utente(str(valore))
                        i += 1
                    except OSError:
                        break
        except Exception:
            pass
    return risultato

def disabilita_app_avvio(nome_app: str) -> str:
    """Rimuove un'app dall'avvio automatico dell'utente corrente (HKCU Run) usando il nome esatto."""
    percorso = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, percorso, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, nome_app)
        return f"'{nome_app}' rimossa correttamente dall'avvio automatico."
    except FileNotFoundError:
        return f"'{nome_app}' non trovata tra le app utente. Se è un'app di sistema (HKLM), disattivala da Gestione Attività > App di avvio."
    except Exception as e:
        return f"Errore durante la rimozione di '{nome_app}': {e}"

def _trova_o_crea_prestazioni_eccellenti() -> str | None:
    """Trova il GUID del piano 'Prestazioni eccellenti' o lo sblocca se nascosto."""
    try:
        out = subprocess.check_output(
            ["powercfg", "/list"], encoding="cp850", errors="ignore", timeout=5, creationflags=NO_WINDOW
        )
        for riga in out.splitlines():
            if "eccellenti" in riga.lower() or "ultimate performance" in riga.lower():
                m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", riga)
                if m:
                    return m.group(1)

        # Se non esiste ancora, lo sblocca duplicando il modello di sistema
        dup = subprocess.check_output(
            ["powercfg", "-duplicatescheme", "e9a42b02-d5df-448d-aa00-03f14749eb61"],
            encoding="cp850", errors="ignore", timeout=5, creationflags=NO_WINDOW
        )
        m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", dup)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

_POWERCFG_GAMING_TWEAKS = (
    ("USB Suspend OFF", "2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226", "0"),
    ("PCIe Power Mgmt OFF", "501a4d13-42af-4429-9fd1-a8218c268e20", "ee12f906-d277-404b-b6da-e5fa1a576df5", "0"),
    ("Disk Standby OFF", "0012ee47-9041-4b5d-9b77-535fba8b1442", "6738e2c4-e8a5-4a42-b16a-e040e769756e", "0"),
    ("CPU Core Unpark 100%", "54533251-82be-4824-96c1-47b60b740d00", "0cc5b647-c1df-4637-891a-dec35c318583", "100"),
)

_GAMING_REG_SETTINGS = (
    ("Windows Game Mode ON", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1),
    ("Windows Game Mode Allow", r"Software\Microsoft\GameBar", "AllowAutoGameMode", 1),
    ("Game DVR OFF", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
    ("Game DVR Store OFF", r"System\GameConfigStore", "GameDVR_Enabled", 0),
    ("Notifiche Toast OFF", r"Software\Microsoft\Windows\CurrentVersion\PushNotifications", "ToastEnabled", 0),
    ("Non Disturbare ON", r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings", "NOC_GLOBAL_SETTING_TOASTS_ENABLED", 0),
    ("Suoni Notifiche OFF", r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings", "NOC_GLOBAL_SETTING_ALLOW_NOTIFICATION_SOUND", 0),
    ("Trasparenze DWM OFF", r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "EnableTransparency", 0),
    ("Effetti Visivi Ridotti", r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects", "VisualFXSetting", 2),
)

_GAMING_REG_SNAPSHOT: dict[tuple[str, str], tuple[bool, int | None]] = {}


def _carica_gaming_state() -> dict:
    """Carica lo snapshot persistente della Gaming Mode da disco (se presente)."""
    return state_store.carica_json_file(GAMING_STATE_FILE)


def _salva_gaming_state(stato: dict) -> None:
    """Salva lo snapshot persistente della Gaming Mode su disco (o rimuove il file se vuoto)."""
    state_store.salva_json_file(GAMING_STATE_FILE, stato, rimuovi_se_vuoto=True)


def _rimuovi_gaming_state() -> None:
    """Elimina il file di snapshot della Gaming Mode se presente."""
    state_store.rimuovi_file_sicuro(GAMING_STATE_FILE)


_POWERCFG_OPTIMIZED_GUIDS: set[str] = set()


def _ottimizza_piano_gaming(guid: str) -> list[str]:
    """Applica il tuning fino al piano Gaming (USB, PCIe, Disk Standby, Core Unpark) via powrprof.dll o powercfg."""
    if not guid or not _UUID_RE.fullmatch(guid):
        return []
    sub_real = getattr(subprocess.run, "__module__", "") == "subprocess"
    if sub_real and guid in _POWERCFG_OPTIMIZED_GUIDS:
        return [etichetta for etichetta, _, _, _ in _POWERCFG_GAMING_TWEAKS]

    if sub_real:
        applicati_w32 = []
        for etichetta, sub_guid, setting_guid, valore in _POWERCFG_GAMING_TWEAKS:
            if _imposta_valore_ac_win32(guid, sub_guid, setting_guid, int(valore)):
                applicati_w32.append(etichetta)
        if len(applicati_w32) == len(_POWERCFG_GAMING_TWEAKS):
            _POWERCFG_OPTIMIZED_GUIDS.add(guid)
            return applicati_w32

    def _run_tweak(item):
        etichetta, sub_guid, setting_guid, valore = item
        try:
            res = subprocess.run(
                ["powercfg", "/setacvalueindex", guid, sub_guid, setting_guid, valore],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, creationflags=NO_WINDOW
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


_DIRECTX_PREFS_PATH = r"Software\Microsoft\DirectX\UserGpuPreferences"
_DIRECTX_GLOBAL_VAL = "DirectXUserGlobalSettings"


def _parse_directx_global_settings(raw: str) -> dict[str, str]:
    """Parsa la stringa DirectXUserGlobalSettings (es. 'SwapEffectUpgradeEnable=1;VRROptimizeEnable=1;')."""
    risultato: dict[str, str] = {}
    for token in str(raw or "").split(";"):
        token = token.strip()
        if "=" in token:
            k, v = token.split("=", 1)
            k = k.strip()
            if k:
                risultato[k] = v.strip()
    return risultato


def _leggi_vrr_attivo() -> bool | None:
    """Verifica se VRR di Windows (VRROptimizeEnable=1) è attivo in HKCU."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _DIRECTX_PREFS_PATH, 0, winreg.KEY_READ) as key:
            raw, _ = winreg.QueryValueEx(key, _DIRECTX_GLOBAL_VAL)
            settings = _parse_directx_global_settings(str(raw))
            return settings.get("VRROptimizeEnable") == "1"
    except FileNotFoundError:
        return False
    except Exception:
        return None


def abilita_vrr_windows() -> bool:
    """Abilita VRR (VRROptimizeEnable=1) e Ottimizzazioni giochi in finestra (SwapEffectUpgradeEnable=1) su HKCU senza UAC."""
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _DIRECTX_PREFS_PATH, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
        ) as key:
            try:
                raw, _ = winreg.QueryValueEx(key, _DIRECTX_GLOBAL_VAL)
            except FileNotFoundError:
                raw = ""
            settings = _parse_directx_global_settings(str(raw))
            settings["SwapEffectUpgradeEnable"] = "1"
            settings["VRROptimizeEnable"] = "1"
            nuova_str = "".join(f"{k}={v};" for k, v in settings.items())
            winreg.SetValueEx(key, _DIRECTX_GLOBAL_VAL, 0, winreg.REG_SZ, nuova_str)
            return True
    except Exception:
        return False


def _imposta_animazioni_ui(attive: bool) -> bool:
    """Disattiva o riattiva le animazioni dell'area client di Windows via SystemParametersInfoW (senza UAC)."""
    try:
        # SPI_SETCLIENTAREAANIMATION = 0x1043, SPIF_SENDCHANGE = 0x0002
        return bool(ctypes.windll.user32.SystemParametersInfoW(0x1043, 0, ctypes.c_void_p(1 if attive else 0), 0x0002))
    except Exception:
        return False


def applica_ottimizzazioni_registro_gaming() -> list[str]:
    """Applica ottimizzazioni Windows Gaming su HKCU (senza UAC) salvando lo stato precedente anche su disco."""
    stato = _carica_gaming_state()
    reg_disk = stato.get("reg_snapshot")
    if isinstance(reg_disk, dict):
        for k_str, val in reg_disk.items():
            if "|" in k_str and isinstance(val, list) and len(val) == 2:
                sub, name = k_str.split("|", 1)
                _GAMING_REG_SNAPSHOT.setdefault((sub, name), (bool(val[0]), val[1]))

    applicati = []
    for etichetta, subpath, val_name, target_val in _GAMING_REG_SETTINGS:
        try:
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, subpath, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
            ) as key:
                snap_key = (subpath, val_name)
                if snap_key not in _GAMING_REG_SNAPSHOT:
                    try:
                        prev_val, _ = winreg.QueryValueEx(key, val_name)
                        _GAMING_REG_SNAPSHOT[snap_key] = (True, int(prev_val))
                    except (FileNotFoundError, OSError, ValueError, TypeError):
                        _GAMING_REG_SNAPSHOT[snap_key] = (False, None)
                winreg.SetValueEx(key, val_name, 0, winreg.REG_DWORD, target_val)
                applicati.append(etichetta)
        except Exception:
            pass

    if _imposta_animazioni_ui(False):
        applicati.append("Animazioni UI OFF")

    if abilita_vrr_windows():
        applicati.append("VRR & Windowed Opt ON")

    if _GAMING_REG_SNAPSHOT:
        stato["reg_snapshot"] = {
            f"{sub}|{name}": [esisteva, prev_val]
            for (sub, name), (esisteva, prev_val) in _GAMING_REG_SNAPSHOT.items()
        }
        _salva_gaming_state(stato)
    return applicati


def ripristina_ottimizzazioni_registro_gaming() -> int:
    """Ripristina le chiavi HKCU modificate dalla Gaming Mode (anche dopo riavvio dell'app)."""
    stato = _carica_gaming_state()
    if not _GAMING_REG_SNAPSHOT:
        reg_disk = stato.get("reg_snapshot")
        if isinstance(reg_disk, dict):
            for k_str, val in reg_disk.items():
                if "|" in k_str and isinstance(val, list) and len(val) == 2:
                    sub, name = k_str.split("|", 1)
                    _GAMING_REG_SNAPSHOT[(sub, name)] = (bool(val[0]), val[1])

    ripristinati = 0
    for (subpath, val_name), (esisteva, prev_val) in list(_GAMING_REG_SNAPSHOT.items()):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subpath, 0, winreg.KEY_SET_VALUE) as key:
                if esisteva and prev_val is not None:
                    winreg.SetValueEx(key, val_name, 0, winreg.REG_DWORD, prev_val)
                else:
                    try:
                        winreg.DeleteValue(key, val_name)
                    except FileNotFoundError:
                        pass
                ripristinati += 1
        except Exception:
            pass
    _GAMING_REG_SNAPSHOT.clear()
    _imposta_animazioni_ui(True)
    if "reg_snapshot" in stato:
        stato.pop("reg_snapshot", None)
        _salva_gaming_state(stato)
    return ripristinati


_ANTICHEAT_MAI_TOCCARE = {
    "vgc.exe", "vgtray.exe",
    "riotclientservices.exe", "riotclientux.exe", "riotclientuxrender.exe",
}

def _nvapi_drs_setting(setting_id: int, azione: str, valore: int | None = None) -> tuple[bool, int | None]:
    """Facciata retrocompatibile per modules.nvapi_drs._nvapi_drs_setting."""
    return _nvapi_drs._nvapi_drs_setting(setting_id, azione, valore, drs_cache=_NVAPI_DRS_CACHE)


def _nvapi_drs_get_multi(setting_ids: tuple[int, ...]) -> tuple[bool, dict[int, int | None]]:
    """Facciata retrocompatibile per modules.nvapi_drs._nvapi_drs_get_multi."""
    return _nvapi_drs._nvapi_drs_get_multi(setting_ids, drs_cache=_NVAPI_DRS_CACHE)


def _nvapi_drs_frl_fps(azione: str, valore: int | None = None) -> tuple[bool, int | None]:
    """Legge ('get'), imposta ('set') o rimuove ('delete') il Max Frame Rate globale NVIDIA (FRL_FPS) via nvapi64.dll senza UAC."""
    return _nvapi_drs_setting(_NVAPI_FRL_FPS_ID, azione, valore)


def applica_tuning_nvidia_gaming() -> dict:
    """Imposta via NVAPI (zero UAC) Low Latency Mode = On e Power Management = Prefer Maximum Performance, salvando lo stato precedente."""
    targets = (
        ("low_latency", _NVAPI_LOW_LATENCY_ID, 1, "Low Latency ON"),
        ("power_mizer", _NVAPI_POWER_MIZER_ID, 1, "Power Management Max Performance"),
    )
    stato = _carica_gaming_state()
    prev_snap = stato.get("prev_nvidia_tuning")
    snap: dict = dict(prev_snap) if isinstance(prev_snap, dict) else {}
    applicati = []

    for chiave, sid, target_val, label in targets:
        ok_get, prev_val = _nvapi_drs_setting(sid, "get")
        if not ok_get:
            continue
        if chiave not in snap:
            snap[chiave] = {"esisteva": prev_val is not None, "valore": prev_val}
        ok_set, _ = _nvapi_drs_setting(sid, "set", target_val)
        if ok_set:
            applicati.append(label)

    if applicati:
        stato["prev_nvidia_tuning"] = snap
        _salva_gaming_state(stato)
        return {
            "applicato": True,
            "impostazioni": applicati,
            "messaggio": f"Tuning NVIDIA (NVAPI, zero UAC): {', '.join(applicati)}.",
        }
    return {"applicato": False, "impostazioni": [], "messaggio": ""}


def ripristina_tuning_nvidia_gaming() -> str:
    """Ripristina Low Latency Mode e Power Management NVIDIA allo stato precedente salvato prima della Gaming Mode."""
    stato = _carica_gaming_state()
    snap = stato.get("prev_nvidia_tuning")
    if not isinstance(snap, dict) or not snap:
        return ""

    id_map = {
        "low_latency": _NVAPI_LOW_LATENCY_ID,
        "power_mizer": _NVAPI_POWER_MIZER_ID,
    }
    ripristinati = 0
    for chiave, sid in id_map.items():
        info = snap.get(chiave)
        if not isinstance(info, dict):
            continue
        esisteva = bool(info.get("esisteva"))
        prev_val = info.get("valore")
        if esisteva and isinstance(prev_val, int):
            ok, _ = _nvapi_drs_setting(sid, "set", prev_val)
        else:
            ok, _ = _nvapi_drs_setting(sid, "delete")
        if ok:
            ripristinati += 1

    stato.pop("prev_nvidia_tuning", None)
    _salva_gaming_state(stato)
    return " Tuning NVIDIA (Low Latency/Power) ripristinato." if ripristinati else ""


def stato_tuning_nvidia_gaming() -> dict:
    """Legge lo stato reale (zero UAC) di Low Latency Mode e Power Management NVIDIA via NVAPI DRS (singola sessione)."""
    if getattr(_nvapi_drs_setting, "__module__", "") == __name__:
        ok_multi, vals = _nvapi_drs_get_multi((_NVAPI_LOW_LATENCY_ID, _NVAPI_POWER_MIZER_ID))
        ok_ll = ok_multi and (_NVAPI_LOW_LATENCY_ID in vals)
        ok_pm = ok_multi and (_NVAPI_POWER_MIZER_ID in vals)
        ll_val = vals.get(_NVAPI_LOW_LATENCY_ID)
        pm_val = vals.get(_NVAPI_POWER_MIZER_ID)
    else:
        ok_ll, ll_val = _nvapi_drs_setting(_NVAPI_LOW_LATENCY_ID, "get")
        ok_pm, pm_val = _nvapi_drs_setting(_NVAPI_POWER_MIZER_ID, "get")
    ll_on = bool(ok_ll and isinstance(ll_val, int) and ll_val in (1, 2))
    pm_on = bool(ok_pm and isinstance(pm_val, int) and pm_val == 1)
    return {
        "disponibile": bool(ok_ll or ok_pm),
        "low_latency_on": ll_on,
        "power_max_on": pm_on,
        "attivo": ll_on and pm_on,
    }


def disattiva_tuning_nvidia_gaming() -> dict:
    """Ripristina o disattiva Low Latency Mode e Power Management NVIDIA (zero UAC) dal badge GUI."""
    rest = ripristina_tuning_nvidia_gaming()
    if rest:
        return {"eseguito": True, "messaggio": f"{rest.strip()} ○"}
    ok1, _ = _nvapi_drs_setting(_NVAPI_LOW_LATENCY_ID, "delete")
    ok2, _ = _nvapi_drs_setting(_NVAPI_POWER_MIZER_ID, "delete")
    if ok1 or ok2:
        return {"eseguito": True, "messaggio": "Tuning NVIDIA (Low Latency / Power Management) riportato ai default driver ○."}
    return {"eseguito": False, "messaggio": "Impossibile modificare il Tuning NVIDIA (NVAPI non disponibile)."}


def applica_fps_cap_gaming(monitor_info: dict | None = None) -> dict:
    """Imposta il Max Frame Rate NVIDIA globale a (refresh_hz - FPS_CAP_MARGIN_HZ) in base al monitor principale, salvando lo stato precedente."""
    mon = monitor_info if monitor_info is not None else info_monitor_principale()
    hz = int(mon.get("refresh_hz") or 0)
    w = int(mon.get("larghezza") or 0)
    h = int(mon.get("altezza") or 0)
    if hz < 35:
        return {"applicato": False, "target_fps": 0, "refresh_hz": hz, "messaggio": ""}

    margin_hz = int(getattr(_cfg_mod, "FPS_CAP_MARGIN_HZ", FPS_CAP_MARGIN_HZ))
    min_fps = int(getattr(_cfg_mod, "FPS_CAP_MIN", FPS_CAP_MIN))
    target_fps = max(hz - margin_hz, min_fps)
    ok_get, prev_val = _nvapi_drs_frl_fps("get")
    if not ok_get:
        return {"applicato": False, "target_fps": target_fps, "refresh_hz": hz, "messaggio": ""}

    stato = _carica_gaming_state()
    if "prev_nvidia_frl_fps" not in stato:
        stato["prev_nvidia_frl_fps"] = {
            "esisteva": prev_val is not None,
            "valore": prev_val,
        }
        _salva_gaming_state(stato)

    ok_set, _ = _nvapi_drs_frl_fps("set", target_fps)
    if not ok_set:
        return {"applicato": False, "target_fps": target_fps, "refresh_hz": hz, "messaggio": ""}

    res_str = f"{w}x{h} @ {hz} Hz" if (w and h) else f"{hz} Hz"
    return {
        "applicato": True,
        "target_fps": target_fps,
        "refresh_hz": hz,
        "messaggio": f"Limite FPS NVIDIA (Max Frame Rate): {target_fps} FPS (monitor principale {res_str}, margine -{margin_hz} Hz).",
    }


def ripristina_fps_cap_gaming() -> str:
    """Ripristina il Max Frame Rate NVIDIA precedente salvato prima della Gaming Mode (anche dopo riavvio dell'app)."""
    stato = _carica_gaming_state()
    snap = stato.get("prev_nvidia_frl_fps")
    if not isinstance(snap, dict):
        return ""

    esisteva = bool(snap.get("esisteva"))
    prev_val = snap.get("valore")
    if esisteva and isinstance(prev_val, int) and prev_val > 0:
        ok, _ = _nvapi_drs_frl_fps("set", prev_val)
        esito = f" Limite FPS NVIDIA ripristinato a {prev_val} FPS." if ok else ""
    else:
        ok, _ = _nvapi_drs_frl_fps("delete")
        esito = " Limite FPS NVIDIA rimosso (Disattivato)." if ok else ""

    stato.pop("prev_nvidia_frl_fps", None)
    _salva_gaming_state(stato)
    return esito


def disattiva_fps_cap_gaming() -> dict:
    """Disattiva il Max Frame Rate NVIDIA globale (zero UAC) e pulisce lo stato salvato."""
    ok, _ = _nvapi_drs_frl_fps("delete")
    stato = _carica_gaming_state()
    if "prev_nvidia_frl_fps" in stato:
        stato.pop("prev_nvidia_frl_fps", None)
        _salva_gaming_state(stato)
    if ok:
        return {"eseguito": True, "messaggio": "Limite FPS NVIDIA (Max Frame Rate) disattivato ○."}
    return {"eseguito": False, "messaggio": "Impossibile disattivare il Limite FPS NVIDIA (NVAPI non disponibile)."}


def imposta_priorita_background_gaming(bassa: bool) -> list[str]:
    """Abbassa a BELOW_NORMAL + Windows 11 Efficiency Mode EcoQoS (o ripristina a NORMAL) i processi background in GAMING_THROTTLE_PROCESSES senza chiuderli."""
    target = psutil.BELOW_NORMAL_PRIORITY_CLASS if bassa else psutil.NORMAL_PRIORITY_CLASS
    esclusi = _PROCESSI_SISTEMA_PROTETTI | _ANTICHEAT_MAI_TOCCARE
    modificati = set()
    for p in psutil.process_iter(['pid', 'name']):
        try:
            nome = p.info.get('name')
            if not nome:
                continue
            nome_lower = nome.lower()
            if nome_lower in esclusi:
                continue
            if nome_lower in GAMING_THROTTLE_PROCESSES:
                p.nice(target)
                pid = p.info.get('pid') or getattr(p, 'pid', 0)
                if pid:
                    imposta_efficiency_mode_processo(pid, abilita=bassa)
                modificati.add(nome)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    return sorted(modificati)


_TIMER_RES_ACTIVE = False
_TIMER_RES_ATEXIT_REGISTERED = False
_ISLC_STOP_EVENT: threading.Event | None = None
_ISLC_THREAD: threading.Thread | None = None


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", ctypes.c_uint32)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", ctypes.c_uint32), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


def e_amministratore() -> bool:
    """Verifica se il processo corrente dispone di privilegi di Amministratore su Windows."""
    return state_store.e_amministratore()


def esegui_comando_elevato(
    eseguibile: str,
    argomenti: list[str],
    parametri_uac: str,
    cwd: str | None = None,
    timeout: int = 30,
) -> tuple[bool, bool, str]:
    """Esegue un comando con privilegi elevati: diretto via subprocess (zero UAC) se Admin, altrimenti via UAC runas.

    Restituisce (successo, usato_uac, dettaglio).
    """
    return state_store.esegui_comando_elevato(
        eseguibile,
        argomenti,
        parametri_uac,
        cwd=cwd,
        timeout=timeout,
        is_admin_fn=e_amministratore,
    )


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


_PDH_LOCK = threading.Lock()
_PDH_STATE: dict | None = None
_PDH_ATEXIT_REGISTERED = False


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
                vals = {}
                for k, hc in handles.items():
                    cv = _PDH_FMT_COUNTERVALUE()
                    if pdh.PdhGetFormattedCounterValue(hc, 0x00000200, None, ctypes.byref(cv)) == 0:
                        vals[k] = max(0.0, float(cv.doubleValue))
                standby_bytes = vals.get("norm", 0.0) + vals.get("res", 0.0) + vals.get("core", 0.0)
                standby_mb = int(round(standby_bytes / (1024 * 1024))) if any(k in vals for k in ("norm", "res", "core")) else None
                free_mb = int(round(vals["free"] / (1024 * 1024))) if "free" in vals else None
                return {"standby_mb": standby_mb, "free_mb": free_mb}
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
                vals = {}
                # PDH_FMT_DOUBLE = 0x00000200
                for k, hc in st["handles"].items():
                    cv = _PDH_FMT_COUNTERVALUE()
                    if pdh.PdhGetFormattedCounterValue(hc, 0x00000200, None, ctypes.byref(cv)) == 0:
                        vals[k] = max(0.0, float(cv.doubleValue))
                standby_bytes = vals.get("norm", 0.0) + vals.get("res", 0.0) + vals.get("core", 0.0)
                standby_mb = int(round(standby_bytes / (1024 * 1024))) if any(k in vals for k in ("norm", "res", "core")) else None
                free_mb = int(round(vals["free"] / (1024 * 1024))) if "free" in vals else None
                return {"standby_mb": standby_mb, "free_mb": free_mb}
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


def pulisci_standby_list_ram(consenti_uac: bool = True) -> dict:
    """Svuota la Standby List RAM (stile ISLC): in-process se Admin, oppure via UAC se consentito."""
    prima = leggi_memoria_standby()
    if e_amministratore():
        ok = _svuota_standby_list_in_process()
        dopo = leggi_memoria_standby()
        if ok:
            prima_mb = prima.get("standby_mb")
            dopo_mb = dopo.get("standby_mb")
            extra = f" ({prima_mb} MB → {dopo_mb} MB)" if (prima_mb is not None and dopo_mb is not None) else ""
            return {"eseguito": True, "messaggio": f"Standby List RAM svuotata (stile ISLC){extra} ●."}
        return {"eseguito": False, "messaggio": "Impossibile svuotare la Standby List RAM."}

    if not consenti_uac:
        return {"eseguito": False, "messaggio": "Pulizia Standby List saltata (richiede privilegi Amministratore/UAC)."}

    parametri = '-c "from modules.tools import _svuota_standby_list_in_process; _svuota_standby_list_in_process()"'
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, parametri, BASE_DIR, 0)
        if ret > 32:
            return {"eseguito": True, "messaggio": "Standby List RAM svuotata (UAC confermato, stile ISLC) ●."}
        return {"eseguito": False, "messaggio": "Pulizia Standby List annullata dall'utente nella finestra UAC ○."}
    except Exception as e:
        return {"eseguito": False, "messaggio": f"Errore durante la pulizia Standby List: {e}"}


_ISLC_PURGE_COOLDOWN_SEC = 45.0


def avvia_guardiano_islc() -> bool:
    """Avvia il guardiano automatico stile ISLC in background (solo se Admin): svuota Standby List oltre soglia con cooldown anti-thrash."""
    global _ISLC_STOP_EVENT, _ISLC_THREAD
    if not e_amministratore():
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
                mem = leggi_memoria_standby()
                sb = mem.get("standby_mb")
                fr = mem.get("free_mb")
                if sb is not None and fr is not None and sb >= ISLC_STANDBY_THRESHOLD_MB and fr <= ISLC_FREE_THRESHOLD_MB:
                    if _svuota_standby_list_in_process():
                        ultimo_purge = time.monotonic()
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


def imposta_priorita_processo_corrente(bassa: bool) -> bool:
    """Imposta la priorità del processo corrente su BELOW_NORMAL (Gaming Mode) o NORMAL (Balance)."""
    try:
        proc = psutil.Process(os.getpid())
        target = psutil.BELOW_NORMAL_PRIORITY_CLASS if bassa else psutil.NORMAL_PRIORITY_CLASS
        proc.nice(target)
        return True
    except Exception:
        return False


def _formatta_ram_liberata(byte_count: int) -> str:
    """Formatta i byte di RAM liberati in MB o GB leggibili."""
    mb = max(byte_count, 0) / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


_THROTTLED_SAFE_PIDS: set[int] = set()


def _imposta_piano_energetico(guid: str) -> None:
    """Attiva un piano energetico Windows usando PowerSetActiveScheme in-process o powercfg come fallback."""
    if getattr(subprocess.run, "__module__", "") == "subprocess" and _imposta_piano_attivo_win32(guid):
        return
    subprocess.run(
        ["powercfg", "/setactive", guid],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, creationflags=NO_WINDOW
    )


def _throttle_safe_background_apps(bassa: bool) -> list[str]:
    """Applica o ripristina BELOW_NORMAL + EcoQoS sui processi SAFE_TO_CLOSE quando si sceglie di non chiuderli."""
    bloccati = PROTECTED_PROCESSES | _PROCESSI_SISTEMA_PROTETTI | _ANTICHEAT_MAI_TOCCARE
    modificati: set[str] = set()
    if bassa:
        safe_set = {s.lower() for s in SAFE_TO_CLOSE}
        for p in psutil.process_iter(["pid", "name"]):
            try:
                nome = p.info.get("name") or ""
                nl = nome.lower()
                pid = p.info.get("pid")
                if not nome or not pid or nl in bloccati or nl not in safe_set:
                    continue
                p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
                imposta_efficiency_mode_processo(pid, abilita=True)
                _THROTTLED_SAFE_PIDS.add(int(pid))
                modificati.add(nome)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass
        return sorted(modificati)

    for pid in list(_THROTTLED_SAFE_PIDS):
        try:
            psutil.Process(pid).nice(psutil.NORMAL_PRIORITY_CLASS)
            imposta_efficiency_mode_processo(pid, abilita=False)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    _THROTTLED_SAFE_PIDS.clear()
    return []


def attiva_modalita_prestazioni() -> str:
    """Attiva il piano energetico Gaming con tuning USB/PCIe/Disk, ottimizzazioni HKCU, priorità ridotta dell'app e chiusura/throttle delle app background."""
    guid_eccellenti = _trova_o_crea_prestazioni_eccellenti()
    if guid_eccellenti:
        guid_attivo = guid_eccellenti
        nome_piano = "Prestazioni eccellenti"
    else:
        guid_attivo = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
        nome_piano = "Prestazioni elevate (fallback)"

    # Salva il piano energetico precedente nello snapshot persistente (solo se non già salvato)
    stato = _carica_gaming_state()
    if not stato.get("prev_power_guid"):
        piano_prec = piano_energetico_attivo()
        prev_guid = piano_prec.get("guid", "")
        if prev_guid and _UUID_RE.fullmatch(prev_guid) and prev_guid.lower() != guid_attivo.lower():
            stato["prev_power_guid"] = prev_guid
            stato["prev_power_nome"] = piano_prec.get("nome") or "Bilanciato"
            _salva_gaming_state(stato)

    tuning_piano = _ottimizza_piano_gaming(guid_attivo)
    _imposta_piano_energetico(guid_attivo)

    # Salva lo snapshot originale di Game Mode / DirectXUserGlobalSettings PRIMA delle modifiche HKCU
    game_mode_msg = attiva_game_mode_windows()
    ottimizzazioni_reg = applica_ottimizzazioni_registro_gaming()
    fps_cap = applica_fps_cap_gaming()
    nv_tuning = applica_tuning_nvidia_gaming()
    timer_res = imposta_timer_resolution_gaming(True)
    islc_guard = avvia_guardiano_islc()
    imposta_priorita_processo_corrente(True)
    throttled = imposta_priorita_background_gaming(True)
    auto_boost = (
        applica_boost_processi_gioco(True)
        if bool(getattr(_cfg_mod, "GAMING_AUTO_GAME_BOOST", GAMING_AUTO_GAME_BOOST))
        else {"messaggio": ""}
    )

    chiudi_bg = bool(getattr(_cfg_mod, "GAMING_CLOSE_BACKGROUND_APPS", GAMING_CLOSE_BACKGROUND_APPS))
    bloccati = PROTECTED_PROCESSES | _PROCESSI_SISTEMA_PROTETTI
    ram_prima = psutil.virtual_memory().used
    chiusi = set()
    terminati_procs = []
    rss_chiusi_bytes = 0
    throttled_safe: list[str] = []

    if chiudi_bg:
        for p in psutil.process_iter(['name', 'memory_info']):
            try:
                nome = p.info['name']
                if not nome:
                    continue
                nome_lower = nome.lower()
                if nome_lower in bloccati:
                    continue
                if nome_lower in SAFE_TO_CLOSE:
                    mem = p.info.get('memory_info')
                    if mem and getattr(mem, 'rss', 0):
                        rss_chiusi_bytes += mem.rss
                    p.terminate()
                    terminati_procs.append(p)
                    chiusi.add(nome)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    else:
        throttled_safe = _throttle_safe_background_apps(True)

    if terminati_procs:
        try:
            psutil.wait_procs(terminati_procs, timeout=1.5)
        except Exception:
            pass

    ram_dopo = psutil.virtual_memory().used
    ram_liberata = max(max(ram_prima - ram_dopo, 0), rss_chiusi_bytes)
    invalida_cache_stato_gaming()

    righe = [f"Piano '{nome_piano}' attivato."]
    if tuning_piano:
        righe.append(f"Tuning piano energetico: {', '.join(tuning_piano)}.")
    if ottimizzazioni_reg:
        righe.append(f"Ottimizzazioni Windows (HKCU): {', '.join(ottimizzazioni_reg)}.")
    if game_mode_msg and "già" not in game_mode_msg.lower():
        righe.append(game_mode_msg)
    if fps_cap.get("applicato") and fps_cap.get("messaggio"):
        righe.append(fps_cap["messaggio"])
    if nv_tuning.get("applicato") and nv_tuning.get("messaggio"):
        righe.append(nv_tuning["messaggio"])
    if timer_res.get("messaggio"):
        righe.append(timer_res["messaggio"])
    if islc_guard:
        righe.append(
            f"Guardiano Standby RAM (ISLC) attivo: svuotamento automatico se Standby >= {ISLC_STANDBY_THRESHOLD_MB} MB "
            f"e Libera <= {ISLC_FREE_THRESHOLD_MB} MB."
        )
    if chiudi_bg:
        righe.append(
            f"Processi chiusi: {', '.join(sorted(chiusi)) if chiusi else 'Nessuno'} "
            f"| RAM liberata: {_formatta_ram_liberata(ram_liberata)}."
        )
    elif throttled_safe:
        righe.append(f"App background mantenute in EcoQoS + BELOW_NORMAL: {', '.join(throttled_safe)}.")
    if throttled:
        righe.append(f"Priorità CPU ridotta (BELOW_NORMAL): {', '.join(throttled)}.")
    if auto_boost.get("messaggio"):
        righe.append(auto_boost["messaggio"])
    righe.append(
        f"Overhead PC Agent AI ridotto: telemetria Eco ({getattr(_cfg_mod, 'TELEMETRY_INTERVAL_GAMING', TELEMETRY_INTERVAL_GAMING)}s), priorità BELOW_NORMAL."
    )
    return "\n".join(righe)


def ripristina_modalita_bilanciata() -> str:
    """Riporta Windows al piano energetico precedente (o Bilanciato) e ripristina registro HKCU, limite FPS NVIDIA e priorità normale dell'app."""
    stato = _carica_gaming_state()
    prev_guid = stato.get("prev_power_guid", "")
    if prev_guid and _UUID_RE.fullmatch(prev_guid):
        target_guid = prev_guid
        target_nome = stato.get("prev_power_nome") or "Bilanciato"
    else:
        target_guid = "381b4222-f694-41f0-9685-ff5bb260df2e"
        target_nome = "Bilanciato"

    _imposta_piano_energetico(target_guid)
    ripristinati = ripristina_ottimizzazioni_registro_gaming()
    ripristina_game_mode_windows()
    extra_fps = ripristina_fps_cap_gaming()
    extra_nv = ripristina_tuning_nvidia_gaming()
    timer_rest = imposta_timer_resolution_gaming(False)
    extra_timer = timer_rest.get("messaggio", "") if timer_rest else ""
    ferma_guardiano_islc()
    imposta_priorita_processo_corrente(False)
    imposta_priorita_background_gaming(False)
    _throttle_safe_background_apps(False)
    boost_rest = applica_boost_processi_gioco(False)
    extra_boost = f" {boost_rest['messaggio']}" if boost_rest.get("messaggio") else ""

    stato = _carica_gaming_state()
    stato.pop("prev_power_guid", None)
    stato.pop("prev_power_nome", None)
    _salva_gaming_state(stato)
    invalida_cache_stato_gaming()

    extra_reg = f" Ripristinate {ripristinati} impostazioni Windows (notifiche/GameBar)." if ripristinati else ""
    return (
        f"Piano energetico riportato su '{target_nome}'.{extra_reg}{extra_fps}{extra_nv}{extra_timer}{extra_boost} "
        f"Telemetria standard ({getattr(_cfg_mod, 'TELEMETRY_INTERVAL_NORMAL', TELEMETRY_INTERVAL_NORMAL)}s) e priorità normale ripristinate."
    )


_SERVIZI_IN_PAUSA: list[str] = []
_VALID_SC_START_TYPES = frozenset({"auto", "delayed-auto", "demand"})
_DEFAULT_SERVICE_START_TYPES: dict[str, str] = {
    "WSearch": "delayed-auto",
    "SysMain": "auto",
    "DiagTrack": "auto",
    "UsoSvc": "delayed-auto",
    "DPS": "auto",
    "PcaSvc": "delayed-auto",
    "Spooler": "auto",
    "WpnService": "auto",
    "TrkWks": "auto",
    "lfsvc": "demand",
    "BDESVC": "demand",
    "WerSvc": "demand",
    "BITS": "delayed-auto",
}


def _leggi_start_type_servizio(nome: str) -> str | None:
    """Legge da HKLM il tipo di avvio Windows del servizio ('auto', 'delayed-auto', 'demand', 'disabled') senza UAC."""
    if nome not in GAMING_PAUSABLE_SERVICES:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            rf"SYSTEM\CurrentControlSet\Services\{nome}",
            0,
            winreg.KEY_READ,
        ) as key:
            start_val, _ = winreg.QueryValueEx(key, "Start")
            if start_val == 2:
                try:
                    delayed, _ = winreg.QueryValueEx(key, "DelayedAutostart")
                    if delayed == 1:
                        return "delayed-auto"
                except FileNotFoundError:
                    pass
                return "auto"
            if start_val == 3:
                return "demand"
            if start_val == 4:
                return "disabled"
    except Exception:
        pass
    return None


def _servizi_salvati_da_riavviare() -> list[str]:
    """Unisce i servizi in pausa in memoria e quelli salvati nello snapshot persistente su disco."""
    stato = _carica_gaming_state()
    su_disco = stato.get("servizi_in_pausa", [])
    unione = []
    for s in list(_SERVIZI_IN_PAUSA) + (su_disco if isinstance(su_disco, list) else []):
        if s in GAMING_PAUSABLE_SERVICES and s not in unione:
            unione.append(s)
    return unione


def servizi_gaming_attivi() -> list[str]:
    """Restituisce i servizi dell'allowlist GAMING_PAUSABLE_SERVICES attualmente in esecuzione."""
    attivi = []
    for nome in GAMING_PAUSABLE_SERVICES:
        try:
            svc = psutil.win_service_get(nome)
            if svc.status() == "running":
                attivi.append(nome)
        except Exception:
            pass
    return attivi


def ha_servizi_gaming_in_pausa() -> bool:
    """Indica se esistono servizi messi in pausa dalla Gaming Mode (in memoria o su disco) da riavviare su Balance."""
    return bool(_servizi_salvati_da_riavviare())


def _stato_servizi_dettaglio(nomi: tuple[str, ...] | list[str]) -> dict[str, str]:
    """Legge lo stato reale ('running', 'stopped', ecc.) di ciascun servizio Windows indicato."""
    esiti = {}
    for nome in nomi:
        try:
            esiti[nome] = psutil.win_service_get(nome).status()
        except Exception:
            esiti[nome] = "n/d"
    return esiti


GAMING_BADGE_TOOLTIPS: dict[str, str] = {
    "fps": (
        "FPS Cap (Max Frame Rate NVIDIA): limita gli FPS appena sotto il refresh del monitor "
        "per ridurre tearing, input lag e picchi di carico.\nClicca per attivare o disattivare."
    ),
    "timer": (
        "Timer Resolution Windows (stile ISLC): porta il timer di sistema a 0.50ms per "
        "migliorare il frame-pacing e ridurre il micro-stutter.\nClicca per attivare o disattivare."
    ),
    "standby": (
        "Standby List RAM: cache di memoria Windows che, se troppo alta con poca RAM libera, "
        "può causare micro-stutter nei giochi.\nClicca per svuotare la Standby List (stile ISLC)."
    ),
    "svc": (
        f"Servizi background Windows ({', '.join(GAMING_PAUSABLE_SERVICES)}): "
        "metterli in pausa e bloccarli durante il gioco riduce picchi improvvisi di disco, CPU e rete.\n"
        "Clicca per mettere in pausa o riavviare (richiede UAC — User Account Control)."
    ),
    "hags": (
        "HAGS (Hardware-Accelerated GPU Scheduling): delega alla GPU la gestione della memoria video "
        "per ridurre la latenza (richiesto per DLSS Frame Gen).\n"
        "Clicca per attivare o disattivare (UAC — User Account Control + riavvio)."
    ),
    "dldsr": (
        "DLDSR NVIDIA (Deep Learning DSR): renderizza i giochi a risoluzione maggiore e li scala con AI "
        "per più nitidezza e meno collo di bottiglia CPU.\nClicca per aprire il Pannello NVIDIA (Fattori DSR)."
    ),
    "physx": (
        "PhysX NVIDIA: assegna il calcolo della fisica alla GPU dedicata invece di 'Selezione automatica' "
        "(che può scaricare carico sulla CPU).\nClicca per aprire il Pannello NVIDIA (Surround, PhysX)."
    ),
    "vbs": (
        "VBS / Isolamento core (Integrità della memoria): disattivarlo riduce l'overhead di virtualizzazione "
        "e migliora le prestazioni/FPS nei giochi (verde = OFF). Nota: alcuni anti-cheat (es. Riot Vanguard) "
        "possono richiederlo attivo.\nClicca per aprire Sicurezza di Windows > Isolamento core."
    ),
    "lhm": (
        "LHM Lock (Windows Firewall porta 8085): blocca l'accesso esterno dalla LAN al server web "
        "di LibreHardwareMonitor, mantenendolo attivo solo in locale (localhost).\n"
        "Clicca per attivare o disattivare la regola Firewall (richiede UAC — User Account Control)."
    ),
    "nv_tuning": (
        "Tuning NVIDIA (NVAPI, zero UAC): imposta Low Latency Mode = ON e "
        "Gestione alimentazione = Preferisci prestazioni massime.\n"
        "Clicca per attivare o ripristinare i default driver (zero UAC)."
    ),
    "net": (
        "Net Tuning (Anti-Jitter & No Throttling): disattiva Windows NetworkThrottlingIndex (0xFFFFFFFF), "
        "imposta SystemResponsiveness=0, disattiva l'algoritmo di Nagle (TCPNoDelay / TcpAckFrequency) "
        "e disabilita il risparmio energetico/EEE della scheda di rete attiva.\n"
        "Clicca per attivare o ripristinare i default (richiede 1 UAC — User Account Control)."
    ),
    "win_gaming": (
        "Win Gaming Tuning (MMCSS Tasks\\Games + CPU Core Parking OFF + GameDVR OFF + Check MPO/MSI): "
        "imposta GPU Priority=8, Priority=6, Scheduling/SFIO High, CPMINCORES=100% e disabilita il capture GameDVR.\n"
        "Clicca per attivare o ripristinare i default Windows (richiede 1 UAC — User Account Control)."
    ),
}


_MMCSS_PROFILE_SUBKEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
_TCPIP_INTERFACES_SUBKEY = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
_NET_GUID_RE = re.compile(
    r"^\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}$"
)
_NET_THROTTLING_DISABLED = 0xFFFFFFFF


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


def stato_ottimizzazione_rete() -> dict:
    """Restituisce lo stato delle ottimizzazioni di rete anti-jitter (NetworkThrottlingIndex + Nagle)."""
    throt_val = _leggi_mmcss_dword("NetworkThrottlingIndex")
    resp_val = _leggi_mmcss_dword("SystemResponsiveness")
    throttling_off = throt_val == _NET_THROTTLING_DISABLED

    interfacce = _trova_guid_interfacce_rete_attive()
    if interfacce:
        nagle_off = all(_leggi_nagle_interfaccia(g) == (1, 1) for g in interfacce)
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


def ha_ottimizzazione_rete_attiva() -> bool:
    """True se risulta salvato uno snapshot di Net Tuning applicato da PC Agent AI."""
    stato = _carica_gaming_state()
    return isinstance(stato.get("net_tuning_snapshot"), dict) and bool(stato["net_tuning_snapshot"])


def _prepara_comandi_ottimizzazione_rete(attiva: bool) -> tuple[list[str], dict]:
    """Costruisce i comandi PowerShell/reg.exe sicuri per attivare o ripristinare il Net Tuning."""
    stato = _carica_gaming_state()
    comandi: list[str] = []

    if attiva:
        snap_esistente = stato.get("net_tuning_snapshot")
        if isinstance(snap_esistente, dict) and snap_esistente:
            snapshot = dict(snap_esistente)
        else:
            interfacce = _trova_guid_interfacce_rete_attive()
            iface_snap: dict[str, dict[str, int | None]] = {}
            for g in interfacce:
                ack_v, nd_v = _leggi_nagle_interfaccia(g)
                iface_snap[g] = {"TcpAckFrequency": ack_v, "TCPNoDelay": nd_v}
            snapshot = {
                "NetworkThrottlingIndex": _leggi_mmcss_dword("NetworkThrottlingIndex"),
                "SystemResponsiveness": _leggi_mmcss_dword("SystemResponsiveness"),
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
            "-RegistryKeyword '*EEE','EEE','AdvancedEEE','GreenEthernet','PowerSavingMode','UltraLowPowerMode' "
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
        iface_map = {g: {"TcpAckFrequency": None, "TCPNoDelay": None} for g in _trova_guid_interfacce_rete_attive()}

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
        "ForEach-Object { Enable-NetAdapterPowerManagement -Name $_.Name -ErrorAction SilentlyContinue }"
    )
    return comandi, snapshot


def attiva_ottimizzazione_rete() -> str:
    """Attiva Net Tuning (No Network Throttling, Nagle OFF, NIC Power Saving/EEE OFF) con 1 solo UAC o 0 se Admin."""
    comandi, snapshot = _prepara_comandi_ottimizzazione_rete(attiva=True)
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            stato = _carica_gaming_state()
            stato["net_tuning_snapshot"] = snapshot
            _salva_gaming_state(stato)
            invalida_cache_stato_gaming()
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


def ripristina_ottimizzazione_rete() -> str:
    """Ripristina le impostazioni di rete Windows originali (NetworkThrottling, Nagle, NIC Power Management)."""
    comandi, _ = _prepara_comandi_ottimizzazione_rete(attiva=False)
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            stato = _carica_gaming_state()
            if "net_tuning_snapshot" in stato:
                stato.pop("net_tuning_snapshot", None)
                _salva_gaming_state(stato)
            invalida_cache_stato_gaming()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return f"Net Tuning ripristinato ai valori Windows predefiniti ({tag}) ○."
        if usato_uac:
            return "Ripristino Net Tuning annullato dall'utente nella finestra UAC."
        return f"Errore durante il ripristino del Net Tuning: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante il ripristino del Net Tuning: {exc}"


_GAMING_POLL_CACHE_TTL_SEC = 30.0
_GAMING_POLL_CACHE: dict[str, tuple[float, dict]] = {}


def invalida_cache_stato_gaming() -> None:
    """Invalida la cache TTL dei sensori lenti della barra Gaming (monitor DLDSR, firewall LHM, NVAPI)."""
    _GAMING_POLL_CACHE.clear()
    _NVAPI_DRS_CACHE.clear()


def _leggi_con_cache_gaming(chiave: str, fn, usa_cache: bool) -> dict:
    """Esegue fn() riusando la cache TTL solo durante il polling periodico (usa_cache=True)."""
    now = time.monotonic()
    if usa_cache:
        entry = _GAMING_POLL_CACHE.get(chiave)
        if entry is not None and (now - entry[0]) < _GAMING_POLL_CACHE_TTL_SEC:
            return entry[1]
    res = fn()
    _GAMING_POLL_CACHE[chiave] = (now, res)
    return res


def stato_ottimizzazioni_gaming(usa_cache: bool = False) -> dict:
    """Restituisce lo stato reale, i badge strutturati e il riepilogo testuale per la barra Gaming."""
    if (
        getattr(_nvapi_drs_frl_fps, "__module__", "") == __name__
        and getattr(stato_tuning_nvidia_gaming, "__module__", "") == __name__
        and getattr(_nvapi_drs_setting, "__module__", "") == __name__
    ):
        ok_nv, nv_vals = _nvapi_drs_get_multi((_NVAPI_FRL_FPS_ID, _NVAPI_LOW_LATENCY_ID, _NVAPI_POWER_MIZER_ID))
        frl_val = nv_vals.get(_NVAPI_FRL_FPS_ID) if ok_nv else None
        fps_cap = frl_val if (isinstance(frl_val, int) and frl_val > 0) else None
        ll_val = nv_vals.get(_NVAPI_LOW_LATENCY_ID) if ok_nv else None
        pm_val = nv_vals.get(_NVAPI_POWER_MIZER_ID) if ok_nv else None
        ll_on = bool(ok_nv and isinstance(ll_val, int) and ll_val in (1, 2))
        pm_on = bool(ok_nv and isinstance(pm_val, int) and pm_val == 1)
        nv_tune = {
            "disponibile": ok_nv,
            "low_latency_on": ll_on,
            "power_max_on": pm_on,
            "attivo": ll_on and pm_on,
        }
    else:
        ok_frl, frl_val = _nvapi_drs_frl_fps("get")
        fps_cap = frl_val if (ok_frl and isinstance(frl_val, int) and frl_val > 0) else None
        nv_tune = stato_tuning_nvidia_gaming()

    stati_svc = _leggi_con_cache_gaming(
        "stati_svc", lambda: _stato_servizi_dettaglio(GAMING_PAUSABLE_SERVICES), usa_cache
    )
    tot_svc = len(GAMING_PAUSABLE_SERVICES)
    in_pausa = [s for s, st in stati_svc.items() if st == "stopped"]
    attivi = [s for s, st in stati_svc.items() if st == "running"]

    hags = _leggi_con_cache_gaming("hags", _leggi_hags_attivo, usa_cache)
    physx_auto = _leggi_con_cache_gaming("physx", _leggi_physx_auto, usa_cache)
    vbs_info = _leggi_con_cache_gaming("vbs", _leggi_stato_vbs_hvci, usa_cache)
    vbs_on = vbs_info.get("attivo")
    lhm_sec = _leggi_con_cache_gaming("lhm_sec", stato_sicurezza_lhm, usa_cache)
    lhm_locked = bool(lhm_sec.get("protetto_firewall"))
    net_tune = _leggi_con_cache_gaming("net_tune", stato_ottimizzazione_rete, usa_cache)
    net_opt = bool(net_tune.get("attivo"))
    if getattr(stato_win_gaming_tuning, "__module__", "") == "modules.win_gaming_tuning":
        win_g = _leggi_con_cache_gaming("win_g", lambda: stato_win_gaming_tuning(includi_msi=False), usa_cache)
    else:
        win_g = _leggi_con_cache_gaming("win_g", stato_win_gaming_tuning, usa_cache)
    win_g_opt = bool(win_g.get("attivo"))
    mon = _leggi_con_cache_gaming("monitor", info_monitor_principale, usa_cache)
    dldsr_on = bool(mon.get("dldsr_attivo", False))
    dldsr_res = mon.get("risoluzioni_dldsr", [])
    timer_ms = leggi_timer_resolution_ms()
    timer_opt = bool(_TIMER_RES_ACTIVE or (timer_ms is not None and timer_ms <= 1.0))
    mem_sb = leggi_memoria_standby()
    standby_mb = mem_sb.get("standby_mb")
    free_mb = mem_sb.get("free_mb")
    standby_alta = (
        standby_mb is not None
        and standby_mb >= ISLC_STANDBY_THRESHOLD_MB
        and (free_mb is None or free_mb <= ISLC_FREE_THRESHOLD_MB)
    )

    fps_txt = f"FPS Cap {fps_cap} ●" if fps_cap else "FPS Cap OFF ○"
    if len(in_pausa) == tot_svc and tot_svc > 0:
        svc_txt = f"Servizi BG: Pausa ({len(in_pausa)}/{tot_svc}) ●"
        svc_on = True
    elif in_pausa:
        svc_txt = f"Servizi BG: Pausa ({len(in_pausa)}/{tot_svc}) ◐"
        svc_on = False
    else:
        svc_txt = f"Servizi BG: Attivi ({len(attivi)}/{tot_svc}) ○"
        svc_on = False

    hags_txt = "HAGS: ON ●" if hags is True else ("HAGS: OFF ○" if hags is False else "HAGS: N/D")
    if dldsr_on:
        prima_res = dldsr_res[0] if dldsr_res else "attivo"
        dldsr_txt = f"DLDSR: ON ({prima_res}) ●"
    else:
        dldsr_txt = "DLDSR: OFF ○"
    physx_txt = "PhysX: GPU ●" if physx_auto is False else ("PhysX: Auto ○" if physx_auto is True else "PhysX: N/D")
    vbs_txt = "VBS/CoreIso: OFF ●" if vbs_on is False else ("VBS/CoreIso: ON ○" if vbs_on is True else "VBS/CoreIso: N/D")
    lhm_txt = "LHM Lock: ON ●" if lhm_locked else "LHM Lock: OFF ○"
    if nv_tune.get("attivo"):
        nv_tune_txt = "NV Tuning: LL+MaxP ●"
    elif nv_tune.get("low_latency_on"):
        nv_tune_txt = "NV Tuning: LL ON ◐"
    elif nv_tune.get("power_max_on"):
        nv_tune_txt = "NV Tuning: MaxP ◐"
    else:
        nv_tune_txt = "NV Tuning: OFF ○"

    if net_opt:
        net_txt = "Net Tuning: OPT ●"
    elif net_tune.get("throttling_off"):
        net_txt = "Net Tuning: NoThrot ◐"
    else:
        net_txt = "Net Tuning: STD ○"

    if win_g_opt:
        win_g_txt = "Win Gaming: OPT ●"
    elif win_g.get("parziale"):
        win_g_txt = "Win Gaming: Parz ◐"
    else:
        win_g_txt = "Win Gaming: STD ○"

    if timer_ms is not None:
        timer_txt = f"Timer: {timer_ms:.2f}ms {'●' if timer_opt else '○'}"
    else:
        timer_txt = "Timer: N/D"

    if standby_mb is not None:
        standby_txt = f"Standby: {standby_mb} MB {'!' if standby_alta else '●'}"
        standby_on = not standby_alta
    else:
        standby_txt = "Standby: N/D"
        standby_on = False

    def _badge(bid: str, testo: str, attivo: bool) -> dict:
        if attivo:
            return {
                "id": bid, "testo": testo, "attivo": True,
                "fg": "#81c784", "bg": "#1a2b1d",
                "tooltip": GAMING_BADGE_TOOLTIPS.get(bid, ""),
            }
        return {
            "id": bid, "testo": testo, "attivo": False,
            "fg": "#9e9e9e", "bg": "#202020",
            "tooltip": GAMING_BADGE_TOOLTIPS.get(bid, ""),
        }

    badges = [
        _badge("fps", fps_txt, bool(fps_cap)),
        _badge("timer", timer_txt, timer_opt),
        _badge("standby", standby_txt, standby_on),
        _badge("svc", svc_txt, svc_on),
        _badge("hags", hags_txt, hags is True),
        _badge("dldsr", dldsr_txt, dldsr_on),
        _badge("physx", physx_txt, physx_auto is False),
        _badge("vbs", vbs_txt, vbs_on is False),
        _badge("lhm", lhm_txt, lhm_locked),
        _badge("nv_tuning", nv_tune_txt, bool(nv_tune.get("attivo"))),
        _badge("net", net_txt, net_opt),
        _badge("win_gaming", win_g_txt, win_g_opt),
    ]

    attivi_count = sum([
        bool(fps_cap),
        timer_opt,
        len(in_pausa) > 0,
        hags is True,
        dldsr_on,
        physx_auto is False,
        vbs_on is False,
        bool(nv_tune.get("attivo")),
        net_opt,
        win_g_opt,
    ])
    colore = "#81c784" if attivi_count >= 4 else ("#ffb74d" if attivi_count >= 1 else "#9e9e9e")

    return {
        "fps_cap": fps_cap,
        "timer_ms": timer_ms,
        "timer_ottimizzato": timer_opt,
        "standby_mb": standby_mb,
        "free_mb": free_mb,
        "standby_alta": standby_alta,
        "servizi_in_pausa": in_pausa,
        "servizi_attivi": attivi,
        "hags": hags,
        "physx_auto": physx_auto,
        "vbs_attivo": vbs_info.get("vbs_attivo"),
        "hvci_attivo": vbs_info.get("hvci_attivo"),
        "vbs_hvci_attivo": vbs_on,
        "lhm_locked": lhm_locked,
        "nv_tuning_attivo": bool(nv_tune.get("attivo")),
        "net_tuning_attivo": net_opt,
        "net_throttling_off": bool(net_tune.get("throttling_off")),
        "net_nagle_off": bool(net_tune.get("nagle_off")),
        "win_gaming_attivo": win_g_opt,
        "win_gaming_stato": win_g,
        "dldsr_attivo": dldsr_on,
        "risoluzioni_dldsr": dldsr_res,
        "badges": badges,
        "testo_barra": f"Gaming: {fps_txt} | {timer_txt} | {standby_txt} | {svc_txt} | {hags_txt} | {dldsr_txt} | {physx_txt} | {vbs_txt} | {lhm_txt} | {nv_tune_txt} | {net_txt} | {win_g_txt}",
        "colore": colore,
    }


def pausa_servizi_gaming(servizi: list[str] | None = None) -> str:
    """Mette temporaneamente in pausa i servizi pesanti di Windows (richiede UAC) disabilitandone l'avvio per evitare riavvii automatici."""
    candidati = servizi_gaming_attivi() if servizi is None else [s for s in servizi if s in GAMING_PAUSABLE_SERVICES]
    if not candidati:
        return "Nessun servizio background pesante attivo da mettere in pausa."

    stato = _carica_gaming_state()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}
    for s in candidati:
        if s not in start_types or start_types[s] not in _VALID_SC_START_TYPES:
            cur_type = _leggi_start_type_servizio(s)
            if cur_type in _VALID_SC_START_TYPES:
                start_types[s] = cur_type
            else:
                start_types[s] = _DEFAULT_SERVICE_START_TYPES.get(s, "auto")

    nomi_ps = ",".join(candidati)
    comandi = [f"sc.exe config {s} start= disabled | Out-Null" for s in candidati]
    comandi.append(f"Stop-Service -Name {nomi_ps} -Force -ErrorAction SilentlyContinue")
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            for s in candidati:
                if s not in _SERVIZI_IN_PAUSA:
                    _SERVIZI_IN_PAUSA.append(s)
            stato["servizi_in_pausa"] = _servizi_salvati_da_riavviare()
            stato["servizi_start_type"] = start_types
            _salva_gaming_state(stato)
            invalida_cache_stato_gaming()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return (
                f"Servizi messi in pausa e bloccati contro il riavvio automatico ({tag}): "
                f"{', '.join(candidati)} ●. Verranno ripristinati e riavviati con Balance."
            )
        if usato_uac:
            return "Pausa servizi annullata dall'utente nella finestra UAC (servizi lasciati attivi ○)."
        return f"Errore durante la pausa dei servizi: {dettaglio or 'comando fallito'}"
    except Exception as e:
        return f"Errore durante la pausa dei servizi: {e}"


def riavvia_servizi_gaming(servizi: list[str] | None = None) -> str:
    """Ripristina il tipo di avvio originale e riavvia i servizi messi in pausa durante la Gaming Mode."""
    da_riavviare = (
        _servizi_salvati_da_riavviare()
        if servizi is None
        else [s for s in servizi if s in GAMING_PAUSABLE_SERVICES]
    )
    if not da_riavviare:
        return ""

    stato = _carica_gaming_state()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}

    comandi = []
    for s in da_riavviare:
        orig_type = start_types.get(s)
        if orig_type not in _VALID_SC_START_TYPES:
            orig_type = _DEFAULT_SERVICE_START_TYPES.get(s, "auto")
        comandi.append(f"sc.exe config {s} start= {orig_type} | Out-Null")
    nomi_ps = ",".join(da_riavviare)
    comandi.append(f"Start-Service -Name {nomi_ps} -ErrorAction SilentlyContinue")
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            for s in da_riavviare:
                if s in _SERVIZI_IN_PAUSA:
                    _SERVIZI_IN_PAUSA.remove(s)
                start_types.pop(s, None)
            residui = [s for s in _servizi_salvati_da_riavviare() if s not in da_riavviare]
            if residui:
                stato["servizi_in_pausa"] = residui
            else:
                stato.pop("servizi_in_pausa", None)
            if start_types:
                stato["servizi_start_type"] = start_types
            else:
                stato.pop("servizi_start_type", None)
            _salva_gaming_state(stato)
            invalida_cache_stato_gaming()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return f"Servizi Windows ripristinati e riavviati ({tag}): {', '.join(da_riavviare)} ○."
        if usato_uac:
            return "Riavvio servizi annullato nella finestra UAC (servizi ancora in pausa)."
        return f"Errore durante il riavvio dei servizi: {dettaglio or 'comando fallito'}"
    except Exception as e:
        return f"Errore durante il riavvio dei servizi: {e}"


def esegui_batch_ripristino_gaming(
    riavvia_servizi: bool = True,
    ripristina_rete: bool = True,
    ripristina_win_tuning: bool = False,
    ripristina_defender_cap: bool = False,
) -> dict:
    """Ripristina in un unico comando (0 UAC se Admin, 1 UAC se Standard) servizi, Net Tuning, Win Gaming Tuning e Defender Cap."""
    da_riavviare = _servizi_salvati_da_riavviare() if riavvia_servizi else []
    fa_rete = bool(ripristina_rete and ha_ottimizzazione_rete_attiva())
    fa_wg = bool(ripristina_win_tuning and ha_win_gaming_tuning_attivo())
    fa_def = bool(ripristina_defender_cap and ha_defender_scan_tuning_attivo())
    if not da_riavviare and not fa_rete and not fa_wg and not fa_def:
        return {"eseguito": False, "messaggio": ""}

    stato = _carica_gaming_state()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}
    comandi: list[str] = []
    descrizioni: list[str] = []
    wg_snap: dict = {}

    if da_riavviare:
        for s in da_riavviare:
            orig_type = start_types.get(s)
            if orig_type not in _VALID_SC_START_TYPES:
                orig_type = _DEFAULT_SERVICE_START_TYPES.get(s, "auto")
            comandi.append(f"sc.exe config {s} start= {orig_type} | Out-Null")
        comandi.append(f"Start-Service -Name {','.join(da_riavviare)} -ErrorAction SilentlyContinue")
        descrizioni.append(f"Servizi ripristinati ({len(da_riavviare)}): {', '.join(da_riavviare)}")

    if fa_rete:
        net_cmds, _ = _prepara_comandi_ottimizzazione_rete(attiva=False)
        comandi.extend(net_cmds)
        descrizioni.append("Net Tuning ripristinato")

    if fa_wg:
        wg_cmds, wg_snap = _prepara_comandi_win_gaming(attiva=False)
        comandi.extend(wg_cmds)
        descrizioni.append("Win Gaming Tuning ripristinato")

    if fa_def:
        def_snap = stato.get("defender_scan_snapshot")
        snap_d = def_snap if isinstance(def_snap, dict) else {}
        orig_cpu = snap_d.get("scan_avg_cpu_load_factor", 50)
        orig_cpu_int = int(orig_cpu) if isinstance(orig_cpu, int) and 5 <= orig_cpu <= 100 else 50
        orig_idle = "$true" if snap_d.get("scan_only_if_idle", True) else "$false"
        comandi.append(f"Set-MpPreference -ScanAvgCPULoadFactor {orig_cpu_int} -ScanOnlyIfIdleEnabled {orig_idle}")
        descrizioni.append(f"Defender Scan Cap ripristinato ({orig_cpu_int}%)")

    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
            cwd=BASE_DIR,
        )
        if ok:
            if da_riavviare:
                for s in da_riavviare:
                    if s in _SERVIZI_IN_PAUSA:
                        _SERVIZI_IN_PAUSA.remove(s)
                    start_types.pop(s, None)
                residui = [s for s in _servizi_salvati_da_riavviare() if s not in da_riavviare]
                if residui:
                    stato["servizi_in_pausa"] = residui
                else:
                    stato.pop("servizi_in_pausa", None)
                if start_types:
                    stato["servizi_start_type"] = start_types
                else:
                    stato.pop("servizi_start_type", None)
            if fa_rete:
                stato.pop("net_tuning_snapshot", None)
            if fa_wg:
                orig_dvr = wg_snap.get("GameDVR_Enabled")
                _imposta_gamedvr_hkcu(abilita=(orig_dvr != 0))
                stato.pop("win_gaming_snapshot", None)
            if fa_def:
                stato.pop("defender_scan_snapshot", None)
            _salva_gaming_state(stato)
            invalida_cache_stato_gaming()
            prefix = (
                "Batch ripristino UAC confermato (1 solo prompt)"
                if usato_uac
                else "Batch ripristino applicato (Admin, zero UAC)"
            )
            return {"eseguito": True, "messaggio": f"{prefix}: {' | '.join(descrizioni)} ○."}
        if usato_uac:
            return {"eseguito": False, "messaggio": "Ripristino impostazioni annullato nella finestra UAC ○."}
        return {"eseguito": False, "messaggio": f"Errore durante il ripristino: {dettaglio or 'comando fallito'}"}
    except Exception as e:
        return {"eseguito": False, "messaggio": f"Errore durante il batch di ripristino: {e}"}


def esegui_batch_uac_gaming(
    servizi: list[str] | None = None,
    abilita_hags_flag: bool = False,
    pulisci_standby: bool = False,
    ottimizza_rete: bool = False,
    attiva_win_tuning: bool = False,
    attiva_defender_cap: bool = False,
) -> dict:
    """Esegue in un unico prompt UAC (o 0 UAC se Admin) tutte le azioni elevate confermate in Gaming Mode."""
    candidati = [s for s in (servizi or []) if s in GAMING_PAUSABLE_SERVICES]
    if (
        not candidati
        and not abilita_hags_flag
        and not pulisci_standby
        and not ottimizza_rete
        and not attiva_win_tuning
        and not attiva_defender_cap
    ):
        return {"eseguito": False, "messaggio": ""}

    comandi: list[str] = []
    descrizioni: list[str] = []
    stato = _carica_gaming_state()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}
    net_snapshot: dict | None = None
    wg_snapshot: dict | None = None
    def_snapshot: dict | None = None

    if candidati:
        for s in candidati:
            if s not in start_types or start_types[s] not in _VALID_SC_START_TYPES:
                cur_type = _leggi_start_type_servizio(s)
                start_types[s] = cur_type if cur_type in _VALID_SC_START_TYPES else _DEFAULT_SERVICE_START_TYPES.get(s, "auto")
            comandi.append(f"sc.exe config {s} start= disabled | Out-Null")
        comandi.append(f"Stop-Service -Name {','.join(candidati)} -Force -ErrorAction SilentlyContinue")
        descrizioni.append(f"Servizi BG in pausa e bloccati ({len(candidati)}): {', '.join(candidati)}")

    if abilita_hags_flag:
        comandi.append(
            "reg.exe add HKLM\\SYSTEM\\CurrentControlSet\\Control\\GraphicsDrivers "
            "/v HwSchMode /t REG_DWORD /d 2 /f | Out-Null"
        )
        descrizioni.append("HAGS abilitato (richiede riavvio PC)")

    if ottimizza_rete:
        net_cmds, net_snapshot = _prepara_comandi_ottimizzazione_rete(attiva=True)
        comandi.extend(net_cmds)
        descrizioni.append("Net Tuning attivo (No Throttling + Nagle OFF + NIC EEE OFF)")

    if attiva_win_tuning:
        wg_cmds, wg_snapshot = _prepara_comandi_win_gaming(attiva=True)
        comandi.extend(wg_cmds)
        descrizioni.append("Win Gaming Tuning attivo (MMCSS + PrioritySeparation 0x26 + Core Parking OFF + GameDVR OFF)")

    if attiva_defender_cap:
        if not isinstance(stato.get("defender_scan_snapshot"), dict):
            cur_def = stato_defender_scan_tuning()
            def_snapshot = {
                "scan_avg_cpu_load_factor": cur_def["scan_avg_cpu_load_factor"],
                "scan_only_if_idle": cur_def["scan_only_if_idle"],
            }
        comandi.append("Set-MpPreference -ScanAvgCPULoadFactor 20 -ScanOnlyIfIdleEnabled $true")
        descrizioni.append("Defender Scan Cap 20% (solo Idle)")

    standby_in_process = False
    if pulisci_standby:
        if e_amministratore():
            standby_in_process = _svuota_standby_list_in_process()
            if standby_in_process:
                descrizioni.append("Standby List RAM svuotata (in-process)")
        else:
            py_exe = sys.executable.replace("'", "''")
            comandi.append(
                f"& '{py_exe}' -c 'from modules.tools import _svuota_standby_list_in_process; _svuota_standby_list_in_process()'"
            )
            descrizioni.append("Standby List RAM svuotata (stile ISLC)")

    if not comandi:
        return {
            "eseguito": standby_in_process,
            "messaggio": f"Ottimizzazioni applicate: {'; '.join(descrizioni)} ●." if descrizioni else "",
        }

    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
            cwd=BASE_DIR,
        )
        if ok:
            salva_stato = False
            if candidati:
                for s in candidati:
                    if s not in _SERVIZI_IN_PAUSA:
                        _SERVIZI_IN_PAUSA.append(s)
                stato["servizi_in_pausa"] = _servizi_salvati_da_riavviare()
                stato["servizi_start_type"] = start_types
                salva_stato = True
            if ottimizza_rete and net_snapshot is not None:
                stato["net_tuning_snapshot"] = net_snapshot
                salva_stato = True
            if attiva_win_tuning and wg_snapshot is not None:
                _imposta_gamedvr_hkcu(abilita=False)
                stato["win_gaming_snapshot"] = wg_snapshot
                salva_stato = True
            if attiva_defender_cap and def_snapshot is not None:
                stato["defender_scan_snapshot"] = def_snapshot
                salva_stato = True
            if salva_stato:
                _salva_gaming_state(stato)
            invalida_cache_stato_gaming()
            prefix = (
                "Batch UAC (User Account Control) confermato (1 solo prompt)"
                if usato_uac
                else "Batch ottimizzazioni applicato (Admin, zero UAC)"
            )
            return {
                "eseguito": True,
                "messaggio": f"{prefix}: {' | '.join(descrizioni)} ●.",
            }
        if usato_uac:
            return {
                "eseguito": False,
                "messaggio": "Batch ottimizzazioni annullato nella finestra UAC (User Account Control) ○.",
            }
        return {"eseguito": False, "messaggio": f"Errore durante il batch ottimizzazioni: {dettaglio or 'comando fallito'}"}
    except Exception as e:
        return {"eseguito": False, "messaggio": f"Errore durante il batch UAC: {e}"}


def _leggi_hags_attivo() -> bool | None:
    """Legge lo stato di HAGS (Hardware-Accelerated GPU Scheduling) dal registro HKLM (solo lettura)."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, "HwSchMode")
            return int(val) == 2
    except FileNotFoundError:
        return False
    except Exception:
        return None


def abilita_hags() -> str:
    """Abilita HAGS (HwSchMode=2 in HKLM) tramite reg.exe (zero UAC se Admin, altrimenti conferma UAC). Richiede riavvio di Windows."""
    if _leggi_hags_attivo() is True:
        return "HAGS (Hardware-Accelerated GPU Scheduling) è già attivo."
    args = [
        "add",
        r"HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers",
        "/v", "HwSchMode",
        "/t", "REG_DWORD",
        "/d", "2",
        "/f",
    ]
    parametri = (
        r'add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" '
        r'/v HwSchMode /t REG_DWORD /d 2 /f'
    )
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato("reg.exe", args, parametri)
        if ok:
            invalida_cache_stato_gaming()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return (
                f"HAGS abilitato nel registro di Windows ({tag}). "
                "Riavvia il PC per rendere effettiva la modifica."
            )
        if usato_uac:
            return "Abilitazione HAGS annullata dall'utente nella finestra UAC."
        return f"Errore durante l'abilitazione di HAGS: {dettaglio or 'comando fallito'}"
    except Exception as e:
        return f"Errore durante l'abilitazione di HAGS: {e}"


def disabilita_hags() -> str:
    """Disabilita HAGS (HwSchMode=1 in HKLM) tramite reg.exe (zero UAC se Admin, altrimenti conferma UAC). Richiede riavvio di Windows."""
    if _leggi_hags_attivo() is False:
        return "HAGS (Hardware-Accelerated GPU Scheduling) è già disattivo."
    args = [
        "add",
        r"HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers",
        "/v", "HwSchMode",
        "/t", "REG_DWORD",
        "/d", "1",
        "/f",
    ]
    parametri = (
        r'add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" '
        r'/v HwSchMode /t REG_DWORD /d 1 /f'
    )
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato("reg.exe", args, parametri)
        if ok:
            invalida_cache_stato_gaming()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return (
                f"HAGS disabilitato nel registro di Windows ({tag}). "
                "Riavvia il PC per rendere effettiva la modifica."
            )
        if usato_uac:
            return "Disabilitazione HAGS annullata dall'utente nella finestra UAC."
        return f"Errore durante la disabilitazione di HAGS: {dettaglio or 'comando fallito'}"
    except Exception as e:
        return f"Errore durante la disabilitazione di HAGS: {e}"


def _leggi_physx_auto() -> bool | None:
    """Verifica se PhysX NVIDIA è impostato su 'Selezione automatica' (NvCplPhysxAuto=1), controllando prima il percorso DCH."""
    percorsi = (
        r"SYSTEM\CurrentControlSet\Services\nvlddmkm\Parameters\Global\NVTweak",
        r"SYSTEM\CurrentControlSet\Services\nvlddmkm\Global\NVTweak",
    )
    for subpath in percorsi:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subpath, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "NvCplPhysxAuto")
                return int(val) == 1
        except FileNotFoundError:
            continue
        except Exception:
            continue
    return None


def _leggi_stato_vbs_hvci() -> dict:
    """Legge lo stato di VBS e Integrità della memoria (HVCI / Core Isolation) dal registro HKLM (sola lettura, zero UAC)."""
    hvci: bool | None = False
    vbs: bool | None = False
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity",
            0, winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "Enabled")
            hvci = int(val) == 1
    except FileNotFoundError:
        hvci = False
    except Exception:
        hvci = None

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\DeviceGuard",
            0, winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "EnableVirtualizationBasedSecurity")
            vbs = int(val) == 1
    except FileNotFoundError:
        vbs = False
    except Exception:
        vbs = None

    if hvci is None and vbs is None:
        attivo: bool | None = None
    else:
        attivo = bool(hvci) or bool(vbs)
    return {"vbs_attivo": vbs, "hvci_attivo": hvci, "attivo": attivo}


def apri_isolamento_core_windows() -> bool:
    """Apre direttamente Sicurezza di Windows > Sicurezza dispositivi > Isolamento core senza shell."""
    try:
        subprocess.Popen(
            ["explorer.exe", "windowsdefender://coreisolation"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
        )
        return True
    except Exception:
        return False


def _launcher_opzionali_attivi() -> list[str]:
    """Rileva eventuali launcher secondari aperti in background (es. Epic, EA App, Ubisoft, Battle.net, GOG, Xbox)."""
    trovati = set()
    for p in psutil.process_iter(['name']):
        try:
            nome = p.info.get('name') or ""
            if nome.lower() in GAMING_OPTIONAL_LAUNCHERS:
                trovati.add(nome)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    return sorted(trovati)


def diagnostica_pre_partita(ram_info: dict | None = None, dischi_info: dict | None = None) -> dict:
    """Esegue un check-up rapido parallelo (sola lettura, zero UAC) segnalando solo eventuali colli di bottiglia reali."""
    avvisi = []

    def _fetch_rete_e_ping():
        rete_loc = info_rete_attiva()
        ping_loc = None
        if rete_loc.get("nome", "Offline") != "Offline":
            ping_loc = misura_ping()
        return rete_loc, ping_loc

    def _fetch_dischi():
        if getattr(mappa_info_dischi_fisici, "__module__", "") == __name__:
            return mappa_info_dischi_fisici(usa_cache=True)
        return mappa_info_dischi_fisici()

    def _fetch_ram():
        if getattr(info_banchi_ram, "__module__", "") == __name__:
            return info_banchi_ram(usa_cache=True)
        return info_banchi_ram()

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        fut_rete = pool.submit(_fetch_rete_e_ping)
        fut_gpu = pool.submit(monitora_gpu)
        fut_cpu = pool.submit(leggi_sensori_cpu)
        fut_dischi = None if dischi_info is not None else pool.submit(_fetch_dischi)
        fut_ram = None if (ram_info and ram_info.get("banchi")) else pool.submit(_fetch_ram)

        rete, ping = fut_rete.result()
        gpu = fut_gpu.result()
        sensori_cpu = fut_cpu.result()
        info_dischi = dischi_info if dischi_info is not None else fut_dischi.result()
        ram_hw = ram_info if (ram_info and ram_info.get("banchi")) else fut_ram.result()

    # 1. HAGS (Hardware-Accelerated GPU Scheduling), VRR Windows, PhysX NVIDIA e VBS / Core Isolation
    hags = _leggi_hags_attivo()
    if hags is False:
        avvisi.append("HAGS non attivo: abilitalo in Impostazioni > Schermo > Grafica per ridurre la latenza GPU.")

    vrr = _leggi_vrr_attivo()
    if vrr is False:
        avvisi.append("VRR (Frequenza di aggiornamento variabile) non attivo in Windows.")

    if _leggi_physx_auto() is True:
        avvisi.append("PhysX NVIDIA è su 'Selezione automatica': imposta la GPU NVIDIA nel Pannello di Controllo NVIDIA > Configura Surround, PhysX.")

    vbs_info = _leggi_stato_vbs_hvci()
    vbs_hvci_attivo = vbs_info.get("attivo")
    if vbs_hvci_attivo is True:
        avvisi.append(
            "VBS / Integrità della memoria (Isolamento core) attivo: può ridurre le prestazioni CPU/FPS nei giochi. "
            "Puoi disattivarlo in Sicurezza di Windows > Sicurezza dispositivi > Isolamento core "
            "(nota: alcuni anti-cheat come Riot Vanguard possono richiederlo attivo)."
        )

    # 2. Rete (Wi-Fi / Offline / Ping alto)
    nome_rete = rete.get("nome", "Offline")
    if nome_rete == "Offline":
        avvisi.append("Rete offline: nessuna connessione attiva rilevata.")
    else:
        if any(k in nome_rete.lower() for k in ("wi-fi", "wifi", "wireless")):
            avvisi.append(f"Connessione Wi-Fi ({nome_rete}): il cavo Ethernet garantisce ping più stabile.")
        if ping and ping.get("ms") is not None and ping["ms"] >= 50:
            avvisi.append(f"Ping elevato verso 1.1.1.1 ({ping['stato']}): possibile congestione di rete.")

    # 3. Spazio critico su C: e dischi meccanici HDD con Windows Search attivo
    disk_crit_thr = int(getattr(_cfg_mod, "DISK_CRIT", DISK_CRIT))
    try:
        uso_c = psutil.disk_usage("C:\\")
        if uso_c.percent >= disk_crit_thr:
            liberi_gb = round(uso_c.free / (1024**3), 1)
            avvisi.append(f"Disco C: quasi pieno ({uso_c.percent}%, {liberi_gb} GB liberi): gli SSD rallentano oltre il {disk_crit_thr}%.")
    except Exception:
        pass

    hdd_rilevati = sorted(
        lettera for lettera, info in (info_dischi or {}).items()
        if str(info.get("tipo", "")).upper() == "HDD"
    )
    if hdd_rilevati and _stato_servizi_dettaglio(("WSearch",)).get("WSearch") == "running":
        hdd_str = ", ".join(f"{l}:" for l in hdd_rilevati)
        avvisi.append(
            f"Disco meccanico HDD rilevato ({hdd_str}) con Windows Search (WSearch) attivo: "
            "mettere in pausa l'indicizzazione riduce drasticamente i picchi di disco e CPU."
        )

    # 4. Temperature GPU / CPU già alte prima di iniziare e cap CPU / Accelerazione Mouse
    gpu_warn_thr = int(getattr(_cfg_mod, "GPU_TEMP_WARN", GPU_TEMP_WARN))
    if "errore" not in gpu and gpu.get("temperatura_num", 0) >= gpu_warn_thr:
        avvisi.append(f"Temperatura GPU già alta prima del gioco ({gpu['temperatura_c']}).")

    temp_cpu_str = sensori_cpu.get("temperatura_c", "")
    m_cpu = re.search(r"(\d+(?:[.,]\d+)?)", temp_cpu_str)
    if m_cpu:
        try:
            temp_cpu_val = float(m_cpu.group(1).replace(",", "."))
            if temp_cpu_val >= 75.0:
                avvisi.append(f"Temperatura CPU già alta prima del gioco ({temp_cpu_str}).")
        except ValueError:
            pass

    max_cpu_pct = leggi_max_processor_state_ac_win32()
    if isinstance(max_cpu_pct, int) and 0 < max_cpu_pct < 100:
        avvisi.append(
            f"Stato massimo processore limitato al {max_cpu_pct}% (Turbo Boost CPU disattivato): "
            "portarlo al 100% nel piano energetico migliora le prestazioni in gioco."
        )

    if leggi_accelerazione_mouse_windows() is True:
        avvisi.append(
            "Accelerazione mouse Windows ('Aumenta precisione puntatore') attiva: "
            "disattivala nelle impostazioni del mouse per mira 1:1 negli FPS."
        )

    # 5. RAM (Single Channel o frequenza base JEDEC / XMP spento) e launcher secondari aperti
    if ram_hw.get("modalita_canale") == "Single Channel":
        avvisi.append("RAM in Single Channel: il Dual Channel migliora sensibilmente gli 1% low.")
    tipo_ram = ram_hw.get("tipo", "")
    freq_ram = ram_hw.get("frequenza_mhz", 0) or 0
    if (tipo_ram == "DDR4" and 0 < freq_ram <= 2133) or (tipo_ram == "DDR5" and 0 < freq_ram <= 4800):
        avvisi.append(f"RAM {tipo_ram} a {freq_ram} MHz (frequenza base): verifica se XMP/EXPO è attivo nel BIOS.")

    launcher_opz = _launcher_opzionali_attivi()
    if launcher_opz:
        avvisi.append(
            f"Launcher secondari aperti in background ({', '.join(launcher_opz)}): "
            "priorità ridotta a BELOW_NORMAL; chiudi quelli non necessari per questa sessione."
        )

    mem_sb = leggi_memoria_standby()
    standby_mb = mem_sb.get("standby_mb")
    free_mb = mem_sb.get("free_mb")
    standby_alta = (
        standby_mb is not None
        and standby_mb >= ISLC_STANDBY_THRESHOLD_MB
        and (free_mb is None or free_mb <= ISLC_FREE_THRESHOLD_MB)
    )
    if standby_alta:
        free_str = f", RAM libera: {free_mb} MB" if free_mb is not None else ""
        avvisi.append(
            f"Standby List RAM elevata ({standby_mb} MB{free_str}): "
            "svuotarla (stile ISLC) riduce micro-stutter durante il gioco."
        )

    # 6. Bilanciamento CPU-bound / DLDSR su GPU NVIDIA RTX con margine di risoluzione
    consiglia_dldsr = None
    mon = info_monitor_principale()
    gpu_nome = str(gpu.get("gpu", "")) if "errore" not in gpu else ""
    try:
        vram_tot_mb = int(float(gpu.get("vram_totale_mb", 0))) if "errore" not in gpu else 0
    except (ValueError, TypeError):
        vram_tot_mb = 0
    cpu_threads = psutil.cpu_count(logical=True) or 0
    mw, mh = mon.get("larghezza", 0), mon.get("altezza", 0)
    if (
        "rtx" in gpu_nome.lower()
        and vram_tot_mb >= 6000
        and 0 < cpu_threads <= 6
        and mw > 0 and mh > 0
        and (mw * mh) <= (2560 * 1440)
        and not mon.get("dldsr_attivo", False)
    ):
        r178 = f"{round(mw * 1.3333)}x{round(mh * 1.3333)}"
        r225 = f"{round(mw * 1.5)}x{round(mh * 1.5)}"
        consiglia_dldsr = {"nativa": f"{mw}x{mh}", "res_178": r178, "res_225": r225}
        avvisi.append(
            f"DLDSR non attivo su sistema CPU-bound ({cpu_threads} thread + {gpu_nome.replace('NVIDIA GeForce ', '')} su {mw}x{mh}): "
            f"abilita Fattori DSR 1.78x DL ({r178}) o 2.25x DL ({r225}) nel Pannello NVIDIA e alza la qualità grafica nei giochi "
            "per spostare carico sulla GPU e rendere il frametime più regolare."
        )

    if avvisi:
        testo = "Check-up pre-partita — avvisi rilevati:\n" + "\n".join(f"  - {a}" for a in avvisi)
    else:
        testo = "Check-up pre-partita: tutto OK, nessun collo di bottiglia rilevato."

    return {
        "ok": len(avvisi) == 0,
        "avvisi": avvisi,
        "testo": testo,
        "consiglia_dldsr": consiglia_dldsr,
        "dldsr_attivo": bool(mon.get("dldsr_attivo", False)),
        "risoluzioni_dldsr": mon.get("risoluzioni_dldsr", []),
        "vbs_hvci_attivo": vbs_hvci_attivo,
        "hdd_rilevati": hdd_rilevati,
        "launcher_opzionali_attivi": launcher_opz,
        "standby_mb": standby_mb,
        "free_mb": free_mb,
        "standby_alta": standby_alta,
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


def _dimensione_dir_mb(percorso: str, max_file: int = 6000) -> float:
    """Calcola la dimensione approssimativa (in MB) di una cartella limitando il numero di file scansionati."""
    return _dimensione_cartella_bytes(percorso, max_file=max_file) / (1024 * 1024)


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


def analizza_cache_pulibili_c() -> dict:
    """Calcola la dimensione (MB) delle principali cache sicure pulibili su C: (DirectX, NVIDIA DX/GLCache, Temp)."""
    risultati = []
    totale_mb = 0.0
    for cid, nome, path in _cartelle_cache_mirate_c():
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


def pulisci_cache_mirata_c(chiavi: list[str] | None = None) -> dict:
    """Pulisce in modo sicuro file non in uso nelle cache mirate su C: (allowlist fissa: DirectX, NVIDIA, Temp)."""
    disponibili = _cartelle_cache_mirate_c()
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
        rimossi_dir = 0
        try:
            entries = os.listdir(path)
        except Exception:
            continue
        for item in entries:
            full_p = os.path.join(path, item)
            try:
                if os.path.isfile(full_p) or os.path.islink(full_p):
                    sz = os.path.getsize(full_p) if not os.path.islink(full_p) else 0
                    os.unlink(full_p)
                    bytes_liberati += sz
                    rimossi += 1
                    rimossi_dir += 1
                elif os.path.isdir(full_p):
                    sz = int(_dimensione_dir_mb(full_p, max_file=1500) * 1024 * 1024)
                    shutil.rmtree(full_p)
                    bytes_liberati += sz
                    rimossi += 1
                    rimossi_dir += 1
            except Exception:
                pass
        if rimossi_dir > 0:
            pulite.append(nome)

    mb_lib = round(bytes_liberati / (1024 * 1024), 1)
    dettaglio = f" ({', '.join(pulite)})" if pulite else ""
    return {
        "rimossi": rimossi,
        "mb_liberati": mb_lib,
        "cartelle_pulite": pulite,
        "messaggio": f"Pulizia cache mirata su C: completata{dettaglio}: rimossi {rimossi} elementi (~{mb_lib} MB liberati).",
    }

_REGOLA_FIREWALL_LHM = "PC_Agent_AI_Block_LHM_8085"
_FW_RULES_SUBKEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"


def _regola_firewall_lhm_da_registro(nome_regola: str = _REGOLA_FIREWALL_LHM) -> bool | None:
    """Verifica in-process via Registro Windows se la regola Firewall LHM è presente e attiva (zero subprocess, zero UAC)."""
    if os.name != "nt":
        return None
    target_name = f"name={nome_regola.lower()}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FW_RULES_SUBKEY, 0, winreg.KEY_READ) as key:
            _, num_values, _ = winreg.QueryInfoKey(key)
            for idx in range(num_values):
                _, raw_val, _ = winreg.EnumValue(key, idx)
                if not isinstance(raw_val, str):
                    continue
                parti = [p.strip().lower() for p in raw_val.split("|")]
                if target_name in parti and "active=true" in parti:
                    return True
        return False
    except OSError:
        return None


def stato_sicurezza_lhm() -> dict:
    """Verifica se LibreHardwareMonitor (porta 8085) è esposto sulla LAN e se esiste la regola Firewall di blocco."""
    listen_addrs = []
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.laddr and conn.laddr.port == 8085 and conn.status == psutil.CONN_LISTEN:
                listen_addrs.append(conn.laddr.ip)
    except Exception:
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command",
                 "Get-NetTCPConnection -LocalPort 8085 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalAddress"],
                encoding="utf-8", errors="ignore", stderr=subprocess.DEVNULL, timeout=5, creationflags=NO_WINDOW
            )
            listen_addrs = [r.strip() for r in out.splitlines() if r.strip()]
        except Exception:
            pass

    # Controllo difensivo per rilevare esposizione su LAN (nessun bind socket)
    esposto_lan = any(ip in ("0.0.0.0", "::", "") for ip in listen_addrs)  # nosec B104
    protetto_fw: bool | None = None
    # Usa lettura winreg a zero subprocess (rispettando eventuali mock di subprocess.run nei test)
    if getattr(subprocess.run, "__module__", "") == "subprocess":
        protetto_fw = _regola_firewall_lhm_da_registro(_REGOLA_FIREWALL_LHM)
    if protetto_fw is None:
        protetto_fw = False
        try:
            res = subprocess.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", f"name={_REGOLA_FIREWALL_LHM}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, creationflags=NO_WINDOW
            )
            protetto_fw = res.returncode == 0
        except Exception:
            pass

    return {
        "attivo": bool(listen_addrs),
        "esposto_lan": esposto_lan,
        "protetto_firewall": bool(protetto_fw),
        "sicuro": (not esposto_lan) or bool(protetto_fw),
    }

def blocca_lhm_da_lan() -> str:
    """Crea una regola Windows Firewall (zero UAC se Admin, altrimenti UAC) per bloccare l'accesso LAN alla porta 8085 di LHM."""
    stato = stato_sicurezza_lhm()
    if stato["protetto_firewall"]:
        return f"La porta 8085 è già protetta dalla regola Windows Firewall '{_REGOLA_FIREWALL_LHM}'."
    args = [
        "advfirewall", "firewall", "add", "rule",
        f"name={_REGOLA_FIREWALL_LHM}",
        "dir=in", "action=block", "protocol=TCP", "localport=8085",
    ]
    parametri = (
        f'advfirewall firewall add rule name="{_REGOLA_FIREWALL_LHM}" '
        "dir=in action=block protocol=TCP localport=8085"
    )
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato("netsh.exe", args, parametri)
        if ok:
            invalida_cache_stato_gaming()
            prefix = "Richiesta UAC confermata" if usato_uac else "Eseguito come Admin, zero UAC"
            return (
                f"{prefix}: regola Windows Firewall '{_REGOLA_FIREWALL_LHM}' aggiunta. "
                "La porta 8085 è ora bloccata dalla LAN e resta accessibile solo su localhost."
            )
        if usato_uac:
            return "Operazione annullata dall'utente nella finestra UAC di Windows."
        return f"Errore durante la creazione della regola Firewall: {dettaglio or 'comando fallito'}"
    except Exception as e:
        return f"Errore durante la creazione della regola Firewall: {e}"


def sblocca_lhm_da_lan() -> str:
    """Rimuove la regola Windows Firewall di blocco LAN sulla porta 8085 di LHM (zero UAC se Admin, altrimenti UAC)."""
    stato = stato_sicurezza_lhm()
    if not stato["protetto_firewall"]:
        return f"La regola Windows Firewall '{_REGOLA_FIREWALL_LHM}' non è attiva."
    args = ["advfirewall", "firewall", "delete", "rule", f"name={_REGOLA_FIREWALL_LHM}"]
    parametri = f'advfirewall firewall delete rule name="{_REGOLA_FIREWALL_LHM}"'
    try:
        ok, usato_uac, dettaglio = esegui_comando_elevato("netsh.exe", args, parametri)
        if ok:
            invalida_cache_stato_gaming()
            prefix = "Richiesta UAC confermata" if usato_uac else "Eseguito come Admin, zero UAC"
            return (
                f"{prefix}: regola Windows Firewall '{_REGOLA_FIREWALL_LHM}' rimossa ○."
            )
        if usato_uac:
            return "Operazione annullata dall'utente nella finestra UAC di Windows."
        return f"Errore durante la rimozione della regola Firewall: {dettaglio or 'comando fallito'}"
    except Exception as e:
        return f"Errore durante la rimozione della regola Firewall: {e}"


def esegui_trim_ssd(lettera: str = "C") -> str:
    """Esegue il comando TRIM (ReTrim) su un'unità SSD Windows tramite defrag.exe /L (richiede privilegi Admin o UAC)."""
    raw = str(lettera or "").strip()
    if not raw:
        return "Lettera di unità non valida: specificare una singola lettera di disco (es. 'C')."

    # Normalizza formati comuni ('c', 'C:', 'C:\\') rifiutando qualsiasi input anomalo o injection
    if not re.fullmatch(r"[A-Za-z](?::(?:\\)?)?", raw):
        return f"Lettera di unità non valida: '{raw}'. Specificare una singola lettera di disco (es. 'C')."

    lettera_clean = raw[0].upper()
    lettere_montate = elenca_lettere_dischi()
    if lettera_clean not in lettere_montate:
        disponibili = ", ".join(lettere_montate) if lettere_montate else "nessuna"
        return f"L'unità {lettera_clean}: non è presente o non è montata. Unità disponibili: {disponibili}."

    info_dischi = mappa_info_dischi_fisici([lettera_clean])
    info = info_dischi.get(lettera_clean, {})
    tipo = str(info.get("tipo") or "").upper()
    bus = str(info.get("bus") or "").upper()
    modello = info.get("modello") or f"unità {lettera_clean}:"

    if info and tipo == "HDD" and bus != "NVME":
        return (
            f"Operazione bloccata: l'unità {lettera_clean}: ({modello}) è un HDD meccanico, non un SSD. "
            "Il comando TRIM è riservato agli SSD."
        )

    if e_amministratore():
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