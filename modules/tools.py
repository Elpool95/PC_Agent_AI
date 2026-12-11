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
import threading
import time
import uuid
import winreg
import psutil
import config.settings as _cfg_mod
from config.settings import (
    BASE_DIR, SAFE_TO_CLOSE, PROTECTED_PROCESSES, NO_WINDOW,
    DISK_CRIT, GPU_TEMP_WARN, GAMING_PAUSABLE_SERVICES,
    GAMING_PAUSABLE_USER_SERVICE_PREFIXES,
    GAMING_THROTTLE_PROCESSES, GAMING_OPTIONAL_LAUNCHERS,
    GAMING_STATE_FILE, HW_CACHE_FILE, TELEMETRY_INTERVAL_NORMAL, TELEMETRY_INTERVAL_GAMING,
    FPS_CAP_MARGIN_HZ, FPS_CAP_MIN, PSU_WATTAGE,
    ISLC_TIMER_RES_100NS, ISLC_STANDBY_THRESHOLD_MB,
    ISLC_FREE_THRESHOLD_MB, ISLC_POLL_INTERVAL_SEC,
    PING_WARN_MS, GAMING_CLOSE_BACKGROUND_APPS, GAMING_AUTO_GAME_BOOST,
)
from modules import hardware_ports as _hardware_ports
from modules import islc_memory as _islc_memory
from modules import net_tuning as _net_tuning
from modules import nvapi_drs as _nvapi_drs
from modules import state_store
from modules import storage_tools as _storage_tools
from modules import system_audit as _system_audit
from modules.net_tuning import (
    _MMCSS_PROFILE_SUBKEY,
    _NET_GUID_RE,
    _NET_THROTTLING_DISABLED,
    _TCPIP_INTERFACES_SUBKEY,
    _leggi_mmcss_dword,
    _leggi_nagle_interfaccia,
    _rileva_gateway_predefinito,
    _trova_guid_interfacce_rete_attive,
    _valida_guid_rete,
    formatta_velocita_rete,
    info_rete_attiva,
)
from modules.islc_memory import (
    _ISLC_PURGE_COOLDOWN_SEC,
    _LUID,
    _LUID_AND_ATTRIBUTES,
    _PDH_FMT_COUNTERVALUE,
    _TOKEN_PRIVILEGES,
    _ottieni_pdh_standby,
    _svuota_standby_list_in_process,
    ferma_guardiano_islc,
    leggi_timer_resolution_ms,
)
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
    ottimizza_cpu_background_dinamico,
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
    return _storage_tools.elenca_lettere_dischi()


_HW_CACHE_LOCK = _storage_tools._HW_CACHE_LOCK


def carica_hw_cache(path: str | None = None) -> dict:
    """Carica la cache persistente dei metadati hardware statici (dischi fisici, banchi RAM)."""
    return _storage_tools.carica_hw_cache(path=path, default_path=HW_CACHE_FILE)


def salva_hw_cache(aggiornamenti: dict, path: str | None = None) -> None:
    """Aggiorna in modo sicuro e atomico la cache persistente hardware su disco."""
    _storage_tools.salva_hw_cache(aggiornamenti, path=path, default_path=HW_CACHE_FILE)


def mappa_info_dischi_fisici(lettere=None, usa_cache: bool = False) -> dict:
    """Associa ogni lettera di unità a PhysicalDriveX, modello, tipo (SSD/HDD), bus (NVMe/SATA) e HealthStatus Windows."""
    return _storage_tools.mappa_info_dischi_fisici(
        lettere=lettere,
        usa_cache=usa_cache,
        carica_cache_fn=carica_hw_cache,
        salva_cache_fn=salva_hw_cache,
        elenca_lettere_fn=elenca_lettere_dischi,
    )


def _abbina_lhm_disco(modello: str, dischi_lhm: dict) -> dict:
    """Abbina un modello disco di Windows alla relativa voce LHM (match esatto o per sottostringa)."""
    return _storage_tools._abbina_lhm_disco(modello, dischi_lhm)


def _valuta_salute_disco(info_disco: dict, sensori_lhm: dict) -> dict:
    """Calcola stato salute stile CrystalDiskInfo ('Good', 'Caution', 'Bad', 'Unknown') da Health Windows, vita SSD, S.M.A.R.T. e temperatura."""
    return _storage_tools._valuta_salute_disco(info_disco, sensori_lhm)


def stato_salute_dischi(mappa_info: dict | None = None, dischi_lhm: dict | None = None) -> dict:
    """Restituisce temperatura e stato salute stile CrystalDiskInfo (Good/Caution/Bad) per ogni lettera di unità montata."""
    return _storage_tools.stato_salute_dischi(
        mappa_info=mappa_info,
        dischi_lhm=dischi_lhm,
        mappa_info_fn=mappa_info_dischi_fisici,
        leggi_lhm_fn=leggi_sensori_lhm,
    )


def mappa_dischi_fisici(lettere=None) -> dict:
    """Associa le lettere di unità (es. C, D, E, ...) al rispettivo PhysicalDriveX di Windows."""
    return _storage_tools.mappa_dischi_fisici(lettere=lettere)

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
                    "speed_nominale_mhz": int(item.get("Speed") or 0),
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

def _chiudi_icmp_handle() -> None:
    """Facciata retrocompatibile per modules.net_tuning._chiudi_icmp_handle."""
    _net_tuning._chiudi_icmp_handle()


def _ping_icmp_in_process(host: str, timeout_ms: int = 1000) -> dict | None:
    """Facciata retrocompatibile per modules.net_tuning._ping_icmp_in_process."""
    return _net_tuning._ping_icmp_in_process(host, timeout_ms=timeout_ms)


def misura_ping(host: str = "1.1.1.1") -> dict:
    """Facciata retrocompatibile per modules.net_tuning.misura_ping."""
    return _net_tuning.misura_ping(host, icmp_fn=_ping_icmp_in_process)


def _ping_multiplo(host: str, count: int = 4) -> dict:
    """Facciata retrocompatibile per modules.net_tuning._ping_multiplo."""
    return _net_tuning._ping_multiplo(host, count=count, icmp_fn=_ping_icmp_in_process)


def analizza_processi_rete(top_n: int = 10) -> dict:
    """Facciata retrocompatibile per modules.net_tuning.analizza_processi_rete."""
    return _net_tuning.analizza_processi_rete(
        top_n=top_n,
        info_rete_fn=info_rete_attiva,
        system_procs=_PROCESSI_SISTEMA_PROTETTI,
    )


def diagnostica_latenza_rete(host_esterno: str = "1.1.1.1") -> dict:
    """Facciata retrocompatibile per modules.net_tuning.diagnostica_latenza_rete."""
    return _net_tuning.diagnostica_latenza_rete(
        host_esterno=host_esterno,
        gateway_fn=_rileva_gateway_predefinito,
        ping_multiplo_fn=_ping_multiplo,
        stato_net_fn=stato_ottimizzazione_rete,
        info_rete_fn=info_rete_attiva,
    )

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
    return _storage_tools._dimensione_cartella_bytes(percorso, max_file=max_file)


def maschera_percorso_utente(testo: str) -> str:
    """Sostituisce la cartella home utente (es. C:\\Users\\Nome) con %USERPROFILE% per tutelare la privacy."""
    return _storage_tools.maschera_percorso_utente(testo)


def analizza_spazio_disco(unita: str = "C:", cache_mb: dict[str, float] | None = None) -> dict:
    """Analizza le principali cartelle cache/utente sul disco indicato (es. 'C:') per individuare cosa occupa spazio."""
    return _storage_tools.analizza_spazio_disco(unita=unita, cache_mb=cache_mb)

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
    return _storage_tools.monitora_archiviazione()

_STARTUP_RUN_SUBKEY = _system_audit._STARTUP_RUN_SUBKEY
_STARTUP_RUN_WOW64_SUBKEY = _system_audit._STARTUP_RUN_WOW64_SUBKEY
_STARTUP_PROTECTED_NAMES = _system_audit._STARTUP_PROTECTED_NAMES
_STARTUP_NAME_SAFE_RE = _system_audit._STARTUP_NAME_SAFE_RE


def elenca_task_avvio_pianificati() -> list[dict]:
    """Elenca i task pianificati non-Microsoft attivi all'avvio o al logon."""
    return _system_audit.elenca_task_avvio_pianificati()


def elenca_app_avvio(includi_task: bool = True) -> dict:
    """Elenca programmi all'avvio da Registro (HKCU/HKLM/WOW64), cartelle Startup e Task Pianificati."""
    return _system_audit.elenca_app_avvio_completo(
        includi_task=includi_task,
        task_fn=elenca_task_avvio_pianificati,
        state_file=GAMING_STATE_FILE,
    )


def _leggi_valore_startup(hive, subkey: str, nome_app: str) -> str | None:
    return _system_audit._leggi_valore_startup(hive, subkey, nome_app)


def _estrai_exe_startup(valore_comando: str) -> str:
    return _system_audit._estrai_exe_startup(valore_comando)


def _e_app_avvio_protetta(nome_app: str, valore_comando: str = "") -> bool:
    return _system_audit._e_app_avvio_protetta(nome_app, valore_comando)


def _rimuovi_startup_hklm_elevato(subkey: str, nome_app: str) -> str:
    _, msg = _system_audit._rimuovi_startup_hklm_elevato(
        subkey,
        nome_app,
        esegui_elevato_fn=esegui_comando_elevato,
    )
    return msg


def disabilita_app_avvio(nome_app: str, tipo: str = "auto") -> str:
    """Rimuove in modo reversibile un'app dall'avvio automatico Windows (Registro, Cartella Startup o Task)."""
    return _system_audit.disabilita_app_avvio_esteso(
        nome_app,
        tipo=tipo,
        state_file=GAMING_STATE_FILE,
        esegui_elevato_fn=esegui_comando_elevato,
    )


def ripristina_app_avvio(nome_app: str | None = None) -> str:
    """Ripristina una o tutte le voci di avvio automatico salvate nel backup."""
    return _system_audit.ripristina_app_avvio(
        nome_app=nome_app,
        state_file=GAMING_STATE_FILE,
        esegui_elevato_fn=esegui_comando_elevato,
    )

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
    ("CPU Min State 100%", "54533251-82be-4824-96c1-47b60b740d00", "893dee8e-2bef-41e0-89c6-b55d0929964c", "100"),
    ("CPU Max State 100%", "54533251-82be-4824-96c1-47b60b740d00", "bc5038f7-23e0-4960-96da-33abaf5935ec", "100"),
    ("CPU Boost Aggressive", "54533251-82be-4824-96c1-47b60b740d00", "be337238-0d82-4146-a960-4f3749d470c7", "2"),
    ("Active Cooling", "54533251-82be-4824-96c1-47b60b740d00", "94d3a615-a995-4ac5-82bf-8722f5b41aa8", "1"),
)

_ADVANCED_REG_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
_DWM_REG_SUBKEY = r"Software\Microsoft\Windows\DWM"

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
    ("Animazioni Taskbar OFF", _ADVANCED_REG_SUBKEY, "TaskbarAnimations", 0),
    ("Selezione Traslucida OFF", _ADVANCED_REG_SUBKEY, "ListviewAlphaSelect", 0),
    ("Ombre Icone Desktop OFF", _ADVANCED_REG_SUBKEY, "ListviewShadow", 0),
    ("Aero Peek OFF", _DWM_REG_SUBKEY, "EnableAeroPeek", 0),
    ("Miniature Live DWM OFF", _DWM_REG_SUBKEY, "AlwaysHibernateThumbnails", 0),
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


class _ANIMATIONINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("iMinAnimate", ctypes.c_int)]


_SPI_BOOL_EFFECTS = (
    ("client_anim", 0x1042, 0x1043),
    ("drop_shadow", 0x1024, 0x1025),
    ("menu_anim", 0x1002, 0x1003),
    ("menu_fade", 0x1012, 0x1013),
    ("tooltip_anim", 0x1016, 0x1017),
    ("tooltip_fade", 0x1018, 0x1019),
    ("combo_anim", 0x1004, 0x1005),
    ("listbox_scroll", 0x1006, 0x1007),
    ("selection_fade", 0x1014, 0x1015),
    ("ui_effects", 0x103E, 0x103F),
)


def _notifica_cambio_tema_dwm() -> None:
    """Invia WM_SETTINGCHANGE ('ImmersiveColorSet') con timeout breve per applicare subito EnableTransparency su DWM."""
    if os.name != "nt":
        return
    try:
        res = ctypes.c_size_t(0)
        # HWND_BROADCAST = 0xFFFF, WM_SETTINGCHANGE = 0x001A, SMTO_ABORTIFHUNG = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 150, ctypes.byref(res)
        )
    except Exception:
        pass


def _leggi_stato_effetti_spi() -> dict[str, int]:
    """Legge lo stato corrente delle animazioni finestre ed effetti UI Win32 (zero UAC)."""
    stato: dict[str, int] = {}
    if os.name != "nt":
        return stato
    try:
        user32 = ctypes.windll.user32
        anim = _ANIMATIONINFO(cbSize=ctypes.sizeof(_ANIMATIONINFO), iMinAnimate=1)
        if user32.SystemParametersInfoW(0x0048, ctypes.sizeof(anim), ctypes.byref(anim), 0):
            stato["min_animate"] = 1 if anim.iMinAnimate else 0
        for chiave, spi_get, _ in _SPI_BOOL_EFFECTS:
            val = wintypes.BOOL(0)
            if user32.SystemParametersInfoW(spi_get, 0, ctypes.byref(val), 0):
                stato[chiave] = 1 if val.value else 0
    except Exception:
        pass
    return stato


def _imposta_animazioni_ui(attive: bool, stato_originale: dict[str, int] | None = None) -> bool:
    """Disattiva o ripristina animazioni finestre, ombre, menu, tooltip ed effetti DWM (senza UAC)."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        snap = stato_originale if isinstance(stato_originale, dict) and stato_originale else None
        spif_flags = 0x0003  # SPIF_UPDATEINIFILE | SPIF_SENDCHANGE

        target_min = (1 if snap["min_animate"] else 0) if (attive and snap and "min_animate" in snap) else (1 if attive else 0)
        anim = _ANIMATIONINFO(cbSize=ctypes.sizeof(_ANIMATIONINFO), iMinAnimate=target_min)
        ok_any = bool(user32.SystemParametersInfoW(0x0049, ctypes.sizeof(anim), ctypes.byref(anim), spif_flags))

        for chiave, _, spi_set in _SPI_BOOL_EFFECTS:
            if attive and snap is not None and chiave not in snap:
                continue
            target_val = bool(snap[chiave]) if (attive and snap is not None) else bool(attive)
            res = user32.SystemParametersInfoW(spi_set, 0, ctypes.c_void_p(1 if target_val else 0), spif_flags)
            ok_any = ok_any or bool(res)

        _notifica_cambio_tema_dwm()
        return ok_any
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

    if not isinstance(stato.get("ui_effects_snapshot"), dict) or not stato.get("ui_effects_snapshot"):
        ui_snap = _leggi_stato_effetti_spi()
        if ui_snap:
            stato["ui_effects_snapshot"] = ui_snap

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
        applicati.append("Animazioni, Ombre & Trasparenze UI OFF")

    _notifica_cambio_tema_dwm()

    if abilita_vrr_windows():
        applicati.append("VRR & Windowed Opt ON")

    if _GAMING_REG_SNAPSHOT or stato.get("ui_effects_snapshot"):
        stato["reg_snapshot"] = {
            f"{sub}|{name}": [esisteva, prev_val]
            for (sub, name), (esisteva, prev_val) in _GAMING_REG_SNAPSHOT.items()
        }
        _salva_gaming_state(stato)
    return applicati


def ripristina_ottimizzazioni_registro_gaming() -> int:
    """Ripristina le chiavi HKCU e gli effetti UI modificati dalla Gaming Mode (anche dopo riavvio dell'app)."""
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
    ui_snap = stato.pop("ui_effects_snapshot", None)
    if isinstance(ui_snap, dict) and ui_snap:
        _imposta_animazioni_ui(True, ui_snap)
    else:
        _imposta_animazioni_ui(True)
    _notifica_cambio_tema_dwm()
    if "reg_snapshot" in stato or ui_snap is not None:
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
    """Abbassa a BELOW_NORMAL + I/O Low + Windows 11 Efficiency Mode EcoQoS (o ripristina a NORMAL) i processi background in GAMING_THROTTLE_PROCESSES senza chiuderli."""
    target = psutil.BELOW_NORMAL_PRIORITY_CLASS if bassa else psutil.NORMAL_PRIORITY_CLASS
    io_target = getattr(psutil, "IOPRIO_LOW" if bassa else "IOPRIO_NORMAL", None)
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
                if io_target is not None:
                    try:
                        p.ionice(io_target)
                    except Exception:
                        pass
                pid = p.info.get('pid') or getattr(p, 'pid', 0)
                if pid:
                    imposta_efficiency_mode_processo(pid, abilita=bassa)
                modificati.add(nome)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    return sorted(modificati)


_TIMER_RES_ACTIVE = False
_PDH_STATE: dict | None = None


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


def _rilascia_timer_resolution_atexit() -> None:
    """Rilascia la Timer Resolution 0.5 ms alla chiusura pulita del processo."""
    if _TIMER_RES_ACTIVE:
        imposta_timer_resolution_gaming(False)


def imposta_timer_resolution_gaming(attiva: bool) -> dict:
    """Facciata retrocompatibile per modules.islc_memory.imposta_timer_resolution_gaming."""
    global _TIMER_RES_ACTIVE
    res = _islc_memory.imposta_timer_resolution_gaming(attiva)
    _TIMER_RES_ACTIVE = _islc_memory._TIMER_RES_ACTIVE
    return res


def _chiudi_pdh_standby() -> None:
    """Facciata retrocompatibile per modules.islc_memory._chiudi_pdh_standby."""
    global _PDH_STATE
    _islc_memory._chiudi_pdh_standby()
    _PDH_STATE = None


def leggi_memoria_standby() -> dict:
    """Facciata retrocompatibile per modules.islc_memory.leggi_memoria_standby."""
    global _PDH_STATE
    res = _islc_memory.leggi_memoria_standby()
    _PDH_STATE = _islc_memory._PDH_STATE
    return res


def pulisci_standby_list_ram(consenti_uac: bool = True) -> dict:
    """Facciata retrocompatibile per modules.islc_memory.pulisci_standby_list_ram."""
    return _islc_memory.pulisci_standby_list_ram(
        consenti_uac=consenti_uac,
        is_admin_fn=e_amministratore,
        svuota_fn=_svuota_standby_list_in_process,
        leggi_fn=leggi_memoria_standby,
    )


def avvia_guardiano_islc() -> bool:
    """Facciata retrocompatibile per modules.islc_memory.avvia_guardiano_islc."""
    return _islc_memory.avvia_guardiano_islc(
        is_admin_fn=e_amministratore,
        leggi_fn=leggi_memoria_standby,
        svuota_fn=_svuota_standby_list_in_process,
        trim_bg_fn=riduci_working_set_background,
    )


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
    with state_store.transazione_json(GAMING_STATE_FILE):
        return _attiva_modalita_prestazioni_tx()


def _attiva_modalita_prestazioni_tx() -> str:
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
    standby_auto_msg = ""
    if e_amministratore():
        mem_sb_now = leggi_memoria_standby()
        sb_now = mem_sb_now.get("standby_mb")
        if sb_now is not None and sb_now >= 512:
            res_sb = pulisci_standby_list_ram(consenti_uac=False)
            if res_sb.get("eseguito") and res_sb.get("messaggio"):
                standby_auto_msg = res_sb["messaggio"]
    islc_guard = avvia_guardiano_islc()
    imposta_priorita_processo_corrente(True)
    throttled = imposta_priorita_background_gaming(True)
    dyn_throttle = ottimizza_cpu_background_dinamico(True)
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
    if standby_auto_msg:
        righe.append(standby_auto_msg)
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
    if dyn_throttle.get("messaggio"):
        righe.append(dyn_throttle["messaggio"])
    if auto_boost.get("messaggio"):
        righe.append(auto_boost["messaggio"])
    righe.append(
        f"Overhead PC Agent AI ridotto: telemetria Eco ({getattr(_cfg_mod, 'TELEMETRY_INTERVAL_GAMING', TELEMETRY_INTERVAL_GAMING)}s), priorità BELOW_NORMAL."
    )
    return "\n".join(righe)


def ripristina_modalita_bilanciata() -> str:
    """Riporta Windows al piano energetico precedente (o Bilanciato) e ripristina registro HKCU, limite FPS NVIDIA e priorità normale dell'app."""
    with state_store.transazione_json(GAMING_STATE_FILE):
        return _ripristina_modalita_bilanciata_tx()


def _ripristina_modalita_bilanciata_tx() -> str:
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
    ottimizza_cpu_background_dinamico(False)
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
    "wuauserv": "demand",
    "CDPSvc": "auto",
    "InstallService": "demand",
    "MapsBroker": "delayed-auto",
}
_USER_SVC_NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,80}$")


def _e_servizio_utente_dinamico(nome: str) -> bool:
    """True se `nome` è un servizio per-utente (*_XXXXX) appartenente ai prefissi consentiti."""
    if not isinstance(nome, str) or not _USER_SVC_NAME_RE.fullmatch(nome):
        return False
    low = nome.lower()
    return any(low.startswith(f"{pref.lower()}_") for pref in GAMING_PAUSABLE_USER_SERVICE_PREFIXES)


def _e_servizio_pausabile_valido(nome: str) -> bool:
    return (nome in GAMING_PAUSABLE_SERVICES) or _e_servizio_utente_dinamico(nome)


def _trova_servizi_utente_attivi() -> list[str]:
    """Individua i servizi per-utente Windows (*_XXXXX) in esecuzione sui prefissi consentiti."""
    if getattr(psutil.win_service_get, "__module__", "") != "psutil":
        return []
    trovati: list[str] = []
    try:
        for svc in psutil.win_service_iter():
            try:
                nome = svc.name()
                if _e_servizio_utente_dinamico(nome) and svc.status() == "running":
                    trovati.append(nome)
            except Exception:
                continue
    except Exception:
        pass
    return sorted(trovati)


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
        if _e_servizio_pausabile_valido(s) and s not in unione:
            unione.append(s)
    return unione


def servizi_gaming_attivi() -> list[str]:
    """Restituisce i servizi dell'allowlist GAMING_PAUSABLE_SERVICES e per-utente (*_XXXXX) attualmente in esecuzione."""
    attivi = []
    for nome in GAMING_PAUSABLE_SERVICES:
        try:
            svc = psutil.win_service_get(nome)
            if svc.status() == "running":
                attivi.append(nome)
        except Exception:
            pass
    for nome_u in _trova_servizi_utente_attivi():
        if nome_u not in attivi:
            attivi.append(nome_u)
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
    "ports": (
        "Scanner & Ottimizzatore Porte Scheda Madre: rileva porte seriali/parallele legacy (COM/LPT), "
        "Microsoft Kernel Debug NIC, NVIDIA Virtual Audio e periferiche PCIe/chipset.\n"
        "Clicca per eseguire la scansione dettagliata e disabilitare/ripristinare in sicurezza i target inutilizzati."
    ),
}


def stato_ottimizzazione_rete() -> dict:
    """Facciata retrocompatibile per modules.net_tuning.stato_ottimizzazione_rete."""
    return _net_tuning.stato_ottimizzazione_rete(
        leggi_mmcss_fn=_leggi_mmcss_dword,
        trova_guid_fn=_trova_guid_interfacce_rete_attive,
        leggi_nagle_fn=_leggi_nagle_interfaccia,
    )


def ha_ottimizzazione_rete_attiva() -> bool:
    """Facciata retrocompatibile per modules.net_tuning.ha_ottimizzazione_rete_attiva."""
    return _net_tuning.ha_ottimizzazione_rete_attiva(load_state_fn=_carica_gaming_state)


def _prepara_comandi_ottimizzazione_rete(attiva: bool) -> tuple[list[str], dict]:
    """Facciata retrocompatibile per modules.net_tuning._prepara_comandi_ottimizzazione_rete."""
    return _net_tuning._prepara_comandi_ottimizzazione_rete(
        attiva,
        load_state_fn=_carica_gaming_state,
        leggi_mmcss_fn=_leggi_mmcss_dword,
        trova_guid_fn=_trova_guid_interfacce_rete_attive,
        leggi_nagle_fn=_leggi_nagle_interfaccia,
    )


def attiva_ottimizzazione_rete() -> str:
    """Facciata retrocompatibile per modules.net_tuning.attiva_ottimizzazione_rete."""
    return _net_tuning.attiva_ottimizzazione_rete(
        prepara_fn=_prepara_comandi_ottimizzazione_rete,
        exec_elevated_fn=esegui_comando_elevato,
        load_state_fn=_carica_gaming_state,
        save_state_fn=_salva_gaming_state,
        invalidate_cache_fn=invalida_cache_stato_gaming,
    )


def ripristina_ottimizzazione_rete() -> str:
    """Facciata retrocompatibile per modules.net_tuning.ripristina_ottimizzazione_rete."""
    return _net_tuning.ripristina_ottimizzazione_rete(
        prepara_fn=_prepara_comandi_ottimizzazione_rete,
        exec_elevated_fn=esegui_comando_elevato,
        load_state_fn=_carica_gaming_state,
        save_state_fn=_salva_gaming_state,
        invalidate_cache_fn=invalida_cache_stato_gaming,
    )


def stato_porte_inutilizzate_rapido() -> dict:
    """Facciata per il rilevamento veloce zero-subprocess delle porte/controller inutilizzati."""
    return _hardware_ports.stato_porte_inutilizzate_rapido()


def scansiona_porte_inutilizzate() -> dict:
    """Facciata per la scansione approfondita delle porte e dei controller della scheda madre."""
    return _hardware_ports.scansiona_porte_inutilizzate()


def disabilita_porte_inutilizzate(
    instance_ids: list[str] | None = None,
    includi_opzionali: bool = False,
) -> str:
    """Disabilita in sicurezza e in modo reversibile le porte/controller inutilizzati della scheda madre."""
    return _hardware_ports.disabilita_porte_inutilizzate(
        instance_ids=instance_ids,
        includi_opzionali=includi_opzionali,
        invalidate_cache_fn=invalida_cache_stato_gaming,
    )


def ripristina_porte_inutilizzate() -> str:
    """Riabilita tutte le porte/controller precedentemente disabilitati con ripristino 1-click."""
    return _hardware_ports.ripristina_porte_inutilizzate(
        invalidate_cache_fn=invalida_cache_stato_gaming,
    )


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
    ports_st = _leggi_con_cache_gaming("ports", stato_porte_inutilizzate_rapido, usa_cache)
    ports_opt = bool(ports_st.get("attivo", True))
    n_ports_att = int(ports_st.get("totale_attivi", 0))
    n_ports_gest = int(ports_st.get("totale_gestiti", 0))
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

    if ports_opt:
        ports_txt = f"Porte HW: OPT ({n_ports_gest}) ●" if n_ports_gest > 0 else "Porte HW: OPT ●"
    else:
        ports_txt = f"Porte HW: {n_ports_att} attive ○"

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
        _badge("ports", ports_txt, ports_opt),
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
        "ports_opt": ports_opt,
        "ports_stato": ports_st,
        "dldsr_attivo": dldsr_on,
        "risoluzioni_dldsr": dldsr_res,
        "badges": badges,
        "testo_barra": f"Gaming: {fps_txt} | {timer_txt} | {standby_txt} | {svc_txt} | {hags_txt} | {dldsr_txt} | {physx_txt} | {vbs_txt} | {lhm_txt} | {nv_tune_txt} | {net_txt} | {win_g_txt} | {ports_txt}",
        "colore": colore,
    }


def pausa_servizi_gaming(servizi: list[str] | None = None) -> str:
    """Mette temporaneamente in pausa i servizi pesanti di Windows (richiede UAC) disabilitandone l'avvio per evitare riavvii automatici."""
    candidati = servizi_gaming_attivi() if servizi is None else [s for s in servizi if _e_servizio_pausabile_valido(s)]
    if not candidati:
        return "Nessun servizio background pesante attivo da mettere in pausa."

    stato = _carica_gaming_state()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}
    fissi = [s for s in candidati if s in GAMING_PAUSABLE_SERVICES]
    for s in fissi:
        if s not in start_types or start_types[s] not in _VALID_SC_START_TYPES:
            cur_type = _leggi_start_type_servizio(s)
            if cur_type in _VALID_SC_START_TYPES:
                start_types[s] = cur_type
            else:
                start_types[s] = _DEFAULT_SERVICE_START_TYPES.get(s, "auto")

    nomi_ps = ",".join(candidati)
    comandi = [f"sc.exe config {s} start= disabled | Out-Null" for s in fissi]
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
        else [s for s in servizi if _e_servizio_pausabile_valido(s)]
    )
    if not da_riavviare:
        return ""

    stato = _carica_gaming_state()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}

    comandi = []
    for s in da_riavviare:
        if s not in GAMING_PAUSABLE_SERVICES:
            continue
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
            if s not in GAMING_PAUSABLE_SERVICES:
                continue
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
        orig_low_prio = "$true" if snap_d.get("enable_low_cpu_priority", False) else "$false"
        comandi.append(
            f"Set-MpPreference -ScanAvgCPULoadFactor {orig_cpu_int} "
            f"-ScanOnlyIfIdleEnabled {orig_idle} -EnableLowCpuPriority {orig_low_prio}"
        )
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
    candidati = [s for s in (servizi or []) if _e_servizio_pausabile_valido(s)]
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
            if s not in GAMING_PAUSABLE_SERVICES:
                continue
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
                "enable_low_cpu_priority": cur_def.get("enable_low_cpu_priority", False),
            }
        comandi.append(
            "Set-MpPreference -ScanAvgCPULoadFactor 20 -ScanOnlyIfIdleEnabled $true -EnableLowCpuPriority $true"
        )
        descrizioni.append("Defender Scan Cap 20% (Low CPU Prio, solo Idle)")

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
    xmp_eval = valuta_profilo_xmp_ram(ram_hw)
    if xmp_eval.get("xmp_sospetto_spento"):
        avvisi.append(xmp_eval["messaggio"])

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

    ram_now = psutil.virtual_memory()
    ram_pct = float(getattr(ram_now, "percent", 0.0) or 0.0)
    ram_crit_thr = int(getattr(_cfg_mod, "RAM_CRIT", 85))
    lite_st = stato_ram_windows_lite()
    ram_lite_attivo = bool(lite_st.get("attivo", False))
    if ram_pct >= ram_crit_thr:
        avvisi.append(
            f"Utilizzo RAM critico prima del gioco ({ram_pct:.0f}%): "
            "attiva 'RAM & Windows Lite' o chiudi app pesanti in background."
        )
    consiglia_ram_lite = (ram_pct >= 75.0 or bool(standby_alta)) and not ram_lite_attivo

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
        "ram_percent": ram_pct,
        "ram_lite_attivo": ram_lite_attivo,
        "consiglia_ram_lite": consiglia_ram_lite,
    }

def pulisci_file_temporanei() -> str:
    """Elimina i file temporanei non in uso dalla cartella TEMP di Windows."""
    return _storage_tools.pulisci_file_temporanei()


def _dimensione_dir_mb(percorso: str, max_file: int = 6000) -> float:
    """Calcola la dimensione approssimativa (in MB) di una cartella limitando il numero di file scansionati."""
    return _storage_tools._dimensione_dir_mb(percorso, max_file=max_file)


def _cartelle_cache_mirate_c() -> list[tuple[str, str, str]]:
    """Allowlist fissa di cartelle cache sicure pulibili su C: (id, nome leggibile, percorso assoluto)."""
    return _storage_tools._cartelle_cache_mirate_c()


def analizza_cache_pulibili_c() -> dict:
    """Calcola la dimensione (MB) delle principali cache sicure pulibili su C: (DirectX, NVIDIA DX/GLCache, Temp)."""
    return _storage_tools.analizza_cache_pulibili_c(cartelle_fn=_cartelle_cache_mirate_c)


def pulisci_cache_mirata_c(chiavi: list[str] | None = None) -> dict:
    """Pulisce in modo sicuro file non in uso nelle cache mirate su C: (allowlist fissa: DirectX, NVIDIA, Temp)."""
    return _storage_tools.pulisci_cache_mirata_c(chiavi=chiavi, cartelle_fn=_cartelle_cache_mirate_c)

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
    return _storage_tools.esegui_trim_ssd(
        lettera=lettera,
        elenca_lettere_fn=elenca_lettere_dischi,
        mappa_info_fn=mappa_info_dischi_fisici,
        is_admin_fn=e_amministratore,
    )


def analizza_ottimizzazione_disco(lettera: str = "C") -> dict:
    """Analizza lo stato di frammentazione/ottimizzazione di una o tutte le unità montate."""
    return _storage_tools.analizza_ottimizzazione_disco(
        lettera=lettera,
        elenca_lettere_fn=elenca_lettere_dischi,
        mappa_info_fn=mappa_info_dischi_fisici,
        is_admin_fn=e_amministratore,
    )


def ottimizza_disco(lettera: str = "C", modalita: str = "auto") -> str:
    """Ottimizza dischi HDD (deframmentazione /D) o SSD (TRIM /L) in modo sicuro e media-aware."""
    return _storage_tools.ottimizza_disco(
        lettera=lettera,
        modalita=modalita,
        elenca_lettere_fn=elenca_lettere_dischi,
        mappa_info_fn=mappa_info_dischi_fisici,
        is_admin_fn=e_amministratore,
    )


def analizza_storage_avanzato() -> dict:
    """Analizza le cache avanzate di sistema (Windows Update, Delivery Optimization) e sviluppo (pip/npm/cargo/gradle)."""
    return _storage_tools.analizza_storage_avanzato()


def pulisci_storage_avanzato(chiavi: list[str] | None = None, includi_winsxs: bool = False) -> dict:
    """Pulisce in modo sicuro (opt-in) le cache avanzate selezionate ed eventualmente WinSxS."""
    return _storage_tools.pulisci_storage_avanzato(
        chiavi=chiavi,
        includi_winsxs=includi_winsxs,
        is_admin_fn=e_amministratore,
    )


def pulisci_winsxs_dism() -> dict:
    """Esegue la pulizia sicura dei componenti WinSxS obsoleti tramite DISM /StartComponentCleanup."""
    return _storage_tools.pulisci_winsxs_dism(is_admin_fn=e_amministratore)


def leggi_info_bios() -> dict:
    """Legge produttore, versione, data BIOS e scheda madre dal Registro Windows."""
    return _system_audit.leggi_info_bios()


def scansiona_errori_gestione_dispositivi() -> list[dict]:
    """Individua dispositivi Windows con errori in Gestione Dispositivi (escluso codice 22 disabilitato)."""
    return _system_audit.scansiona_errori_gestione_dispositivi()


def valuta_profilo_xmp_ram(ram_info: dict | None) -> dict:
    """Valuta se la RAM è a frequenza base JEDEC / sotto nominale rispetto a XMP/DOCP/EXPO."""
    return _system_audit.valuta_profilo_xmp_ram(ram_info)


def audit_driver_e_hardware(ram_info: dict | None = None, versioni: dict | None = None) -> dict:
    """Esegue un audit completo di BIOS, driver GPU, errori Gestione Dispositivi, RAM XMP/EXPO e salute dischi."""
    ram_eff = ram_info if isinstance(ram_info, dict) and ram_info.get("banchi") else info_banchi_ram(usa_cache=True)
    ver_eff = versioni if isinstance(versioni, dict) else info_versioni_sistema()
    salute = stato_salute_dischi()
    return _system_audit.audit_driver_e_hardware(
        ram_info=ram_eff,
        versioni=ver_eff,
        salute_dischi=salute,
        bios_fn=leggi_info_bios,
        dev_err_fn=scansiona_errori_gestione_dispositivi,
    )


def ha_punto_ripristino_recente() -> bool:
    """Verifica se esiste già un punto di ripristino creato nelle ultime 24 ore."""
    return _system_audit.ha_punto_ripristino_recente(state_file=GAMING_STATE_FILE)


def crea_punto_ripristino(descrizione: str = "PC Agent AI - Pre-Tuning") -> dict:
    """Crea un Punto di Ripristino Windows in sicurezza prima di modifiche profonde."""
    return _system_audit.crea_punto_ripristino(
        descrizione=descrizione,
        state_file=GAMING_STATE_FILE,
        is_admin_fn=e_amministratore,
    )


def attiva_msi_mode_dispositivi(target: str = "tutti") -> str:
    """Abilita MSI Mode (MSISupported=1) su GPU NVIDIA e/o NIC PCI con snapshot reversibile."""
    from modules import win_gaming_tuning as _wgt
    res = _wgt.attiva_msi_mode_dispositivi(
        target=target,
        state_file=GAMING_STATE_FILE,
        is_admin_fn=e_amministratore,
    )
    invalida_cache_stato_gaming()
    return res


def ripristina_msi_mode_dispositivi() -> str:
    """Ripristina i valori MSISupported originali salvati nello snapshot."""
    from modules import win_gaming_tuning as _wgt
    res = _wgt.ripristina_msi_mode_dispositivi(
        state_file=GAMING_STATE_FILE,
        is_admin_fn=e_amministratore,
    )
    invalida_cache_stato_gaming()
    return res


def stato_dns_attivo() -> dict:
    """Legge i server DNS IPv4 configurati sull'interfaccia di rete attiva."""
    return _net_tuning.stato_dns_attivo(info_rete_fn=info_rete_attiva)


def svuota_cache_dns() -> str:
    """Svuota la cache locale del resolver DNS di Windows (ipconfig /flushdns)."""
    return _net_tuning.svuota_cache_dns()


def imposta_dns_rapido(preset: str = "cloudflare", flush_dns: bool = True) -> str:
    """Imposta rapidamente un preset DNS ('cloudflare', 'google', 'quad9', 'opendns', 'dhcp') sulla NIC attiva."""
    return _net_tuning.imposta_dns_rapido(
        preset=preset,
        flush_dns=flush_dns,
        info_rete_fn=info_rete_attiva,
        is_admin_fn=e_amministratore,
    )


def stato_esclusioni_defender() -> dict:
    """Legge le esclusioni cartella attive su Windows Defender e quelle aggiunte da PC Agent AI."""
    from modules import win_gaming_tuning as _wgt
    return _wgt.stato_esclusioni_defender(state_file=GAMING_STATE_FILE)


def aggiungi_esclusione_defender(percorso: str) -> str:
    """Aggiunge in opt-in una cartella fidata alle esclusioni di Windows Defender."""
    from modules import win_gaming_tuning as _wgt
    return _wgt.aggiungi_esclusione_defender(
        percorso, state_file=GAMING_STATE_FILE, is_admin_fn=e_amministratore
    )


def rimuovi_esclusione_defender(percorso: str) -> str:
    """Rimuove una cartella dalle esclusioni di Windows Defender."""
    from modules import win_gaming_tuning as _wgt
    return _wgt.rimuovi_esclusione_defender(
        percorso, state_file=GAMING_STATE_FILE, is_admin_fn=e_amministratore
    )


def esegui_fix_sistema(azione: str = "check_health") -> dict:
    """Esegue un fix di sistema guidato non distruttivo ('check_health', 'scan_health', 'restore_health', 'sfc', 'winsock_reset')."""
    return _system_audit.esegui_fix_sistema(
        azione=azione,
        is_admin_fn=e_amministratore,
    )


def elenca_punti_ripristino() -> dict:
    """Elenca gli ultimi punti di ripristino Windows e l'ultimo salvato da PC Agent AI."""
    return _system_audit.elenca_punti_ripristino(
        state_file=GAMING_STATE_FILE,
        is_admin_fn=e_amministratore,
    )