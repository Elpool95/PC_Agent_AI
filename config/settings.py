# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import json
import os
import re
import subprocess

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.dirname(os.path.abspath(__file__))
REPORTS_DIR = os.path.join(BASE_DIR, "reports")
GAMING_STATE_FILE = os.path.join(REPORTS_DIR, "gaming_state.json")
HW_CACHE_FILE = os.path.join(REPORTS_DIR, "hw_cache.json")
STARTUP_BACKUP_DIR = os.path.join(REPORTS_DIR, "startup_backup")
USER_SETTINGS_FILE = os.path.join(CONFIG_DIR, "user_settings.json")
ENV_FILE = os.path.join(CONFIG_DIR, ".env")

# Versione corrente dell'applicazione (Semantic Versioning: MAJOR.MINOR.PATCH)
APP_VERSION = "1.4.0"

# Carica eventuali variabili da un file .env locale (root o config/.env) senza dipendenze esterne
for _env_path in (
    os.path.join(BASE_DIR, ".env"),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),
):
    if os.path.isfile(_env_path):
        try:
            with open(_env_path, "r", encoding="utf-8") as _f:
                for _line in _f:
                    _line = _line.strip()
                    if not _line or _line.startswith("#") or "=" not in _line:
                        continue
                    _k, _v = _line.split("=", 1)
                    _k = _k.strip()
                    _v = _v.strip().strip('"').strip("'")
                    if _k and _v and _k not in os.environ:
                        os.environ[_k] = _v
        except Exception:
            pass

# Modello Gemini principale, fallback automatici e timeout (in millisecondi)
GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_FALLBACK_MODELS = [
    "gemini-3.7-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
GEMINI_TIMEOUT_MS = 15000

# Soglie di allerta per la telemetria live
CPU_WARN = 70
CPU_CRIT = 90
GPU_TEMP_WARN = 70
GPU_TEMP_CRIT = 90
RAM_CRIT = 85
DISK_WARN = 50
DISK_CRIT = 65
DISK_TEMP_WARN_HDD = 50
DISK_TEMP_CRIT_HDD = 60
DISK_TEMP_WARN_SSD = 60
DISK_TEMP_CRIT_SSD = 70
PING_WARN_MS = 100
PING_CRIT_MS = 150

# Intervalli di aggiornamento telemetria live (secondi)
TELEMETRY_INTERVAL_NORMAL = 1
TELEMETRY_INTERVAL_GAMING = 2.5

# Limite FPS NVIDIA automatico in Gaming Mode (refresh_hz - margine, minimo 30 FPS)
FPS_CAP_MARGIN_HZ = 3
FPS_CAP_MIN = 30
PSU_WATTAGE = 650
START_MINIMIZED = False
CHAT_MAX_LINES = 500

# Ottimizzazione stile ISLC in Gaming Mode (Timer Resolution 0.5 ms + Standby List RAM)
ISLC_TIMER_RES_100NS = 5000
ISLC_STANDBY_THRESHOLD_MB = 1024
ISLC_FREE_THRESHOLD_MB = 1024
ISLC_POLL_INTERVAL_SEC = 5.0
ISLC_PURGE_IGNORE_FREE_RAM = False

# Profilo predefinito per Gaming Mode (configurabile da Settings)
GAMING_INCLUDE_SERVICES = True
GAMING_INCLUDE_NET_TUNING = True
GAMING_INCLUDE_WIN_TUNING = True
GAMING_INCLUDE_DEFENDER_CAP = False
GAMING_CLOSE_BACKGROUND_APPS = True
GAMING_AUTO_GAME_BOOST = True
GAMING_CREATE_RESTORE_POINT = False
GAMING_DISABLE_MOUSE_ACCEL = False

GAMING_PRESETS: dict[str, dict[str, bool]] = {
    "Competitivo": {
        "GAMING_INCLUDE_SERVICES": True,
        "GAMING_INCLUDE_NET_TUNING": True,
        "GAMING_INCLUDE_WIN_TUNING": True,
        "GAMING_INCLUDE_DEFENDER_CAP": True,
        "GAMING_CLOSE_BACKGROUND_APPS": True,
        "GAMING_AUTO_GAME_BOOST": True,
        "GAMING_CREATE_RESTORE_POINT": False,
        "GAMING_DISABLE_MOUSE_ACCEL": True,
    },
    "Bilanciato": {
        "GAMING_INCLUDE_SERVICES": True,
        "GAMING_INCLUDE_NET_TUNING": True,
        "GAMING_INCLUDE_WIN_TUNING": True,
        "GAMING_INCLUDE_DEFENDER_CAP": False,
        "GAMING_CLOSE_BACKGROUND_APPS": True,
        "GAMING_AUTO_GAME_BOOST": True,
        "GAMING_CREATE_RESTORE_POINT": False,
        "GAMING_DISABLE_MOUSE_ACCEL": False,
    },
    "Leggero": {
        "GAMING_INCLUDE_SERVICES": False,
        "GAMING_INCLUDE_NET_TUNING": True,
        "GAMING_INCLUDE_WIN_TUNING": False,
        "GAMING_INCLUDE_DEFENDER_CAP": False,
        "GAMING_CLOSE_BACKGROUND_APPS": False,
        "GAMING_AUTO_GAME_BOOST": True,
        "GAMING_CREATE_RESTORE_POINT": False,
        "GAMING_DISABLE_MOUSE_ACCEL": False,
    },
}

KNOWN_GAME_PROCESSES = frozenset({
    "valorant-win64-shipping.exe",
    "tslgame.exe",
    "cs2.exe",
    "dota2.exe",
    "r5apex.exe",
    "fortniteclient-win64-shipping.exe",
    "cyberpunk2077.exe",
    "eldenring.exe",
    "cod.exe",
    "gtav.exe",
    "rdr2.exe",
    "starfield.exe",
    "palworld-win64-shipping.exe",
    "hogwartslegacy.exe",
    "escapefromtarkov.exe",
    "bf2042.exe",
    "fc24.exe",
    "fc25.exe",
    "rustclient.exe",
    "javaw.exe",
    "dayz_x64.exe",
    "monsterhunterwilds.exe",
    "forzahorizon5.exe",
    "thefinals.exe",
    "marvel-win64-shipping.exe",
    "league of legends.exe",
    "overwatch.exe",
    "ravenswatch.exe",
    "helldivers2.exe",
    "bg3.exe",
    "bg3_dx11.exe",
    "rocketleague.exe",
    "destiny2.exe",
    "warframe.x64.exe",
    "pathofexile_x64.exe",
    "diablo iv.exe",
    "minecraft.windows.exe",
})

# Processi sicuri da chiudere in Modalità Gaming (browser, cloud, chat, widget, overlay superflui)
SAFE_TO_CLOSE = [
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe",
    "onedrive.exe", "googledrivesync.exe", "dropbox.exe",
    "spotify.exe", "teams.exe", "ms-teams.exe", "slack.exe",
    "widgets.exe", "widgetservice.exe", "phoneexperiencehost.exe", "yourphone.exe",
    "ccxprocess.exe", "adobe desktop service.exe",
    "gamebar.exe", "gamebarftserver.exe",
    "overwolf.exe", "overwolfbrowser.exe",
    "nvidia share.exe", "nvidia overlay.exe",
    "medal.exe", "medalencoder.exe",
]

# Processi PROTETTI che non verranno MAI chiusi
PROTECTED_PROCESSES = {
    "vgtray.exe", "vgc.exe",
    "riotclientservices.exe", "riotclientux.exe", "riotclientuxrender.exe",
    "discord.exe",
    "steam.exe", "steamwebhelper.exe", "steamservice.exe"
}

# Servizi Windows non essenziali mettibili temporaneamente in pausa in Gaming Mode (allowlist fissa)
GAMING_PAUSABLE_SERVICES = (
    "WSearch",
    "SysMain",
    "DiagTrack",
    "UsoSvc",
    "DPS",
    "PcaSvc",
    "Spooler",
    "WpnService",
    "TrkWks",
    "lfsvc",
    "BDESVC",
    "WerSvc",
    "BITS",
    "wuauserv",
    "CDPSvc",
    "InstallService",
    "MapsBroker",
)

# Prefissi dei servizi per-utente Windows (*_XXXXX) pausabili in Gaming Mode senza toccare il template
GAMING_PAUSABLE_USER_SERVICE_PREFIXES = (
    "WpnUserService",
    "CDPUserSvc",
    "cbdhsvc",
)

# Launcher secondari segnalati nel check-up pre-partita e messi a priorità ridotta (non chiusi forzatamente)
GAMING_OPTIONAL_LAUNCHERS = (
    "epicgameslauncher.exe",
    "eadesktop.exe",
    "upc.exe",
    "battle.net.exe",
    "galaxyclient.exe",
    "xboxpcapp.exe",
)

# Processi background tenuti aperti in Gaming Mode ma impostati a priorità CPU/I-O ridotta (mai anti-cheat, Riot o sistema)
GAMING_THROTTLE_PROCESSES = {
    "steamwebhelper.exe",
    "discord.exe",
    "epicwebhelper.exe",
    "easteamproxy.exe",
    "eabackgroundservice.exe",
    "wallpaper32.exe",
    "wallpaper64.exe",
    "lghub_agent.exe",
    "lghub.exe",
    "icue.exe",
    "razercentral.exe",
    "steelseriesgg.exe",
    "steelseriesprism.exe",
    "armourycrate.exe",
    "msicenter.exe",
    "nzxt cam.exe",
    "whatsapp.exe",
    "telegram.exe",
    "signal.exe",
    "msedgewebview2.exe",
    "crashpad_handler.exe",
    *GAMING_OPTIONAL_LAUNCHERS,
}

NO_WINDOW = subprocess.CREATE_NO_WINDOW

# Schema dei parametri modificabili dalla finestra Settings (chiave -> tipo, min, max, default)
USER_SETTINGS_SCHEMA = {
    "GEMINI_MODEL": {"type": str, "default": GEMINI_MODEL},
    "CPU_WARN": {"type": int, "min": 30, "max": 100, "default": CPU_WARN},
    "CPU_CRIT": {"type": int, "min": 40, "max": 105, "default": CPU_CRIT},
    "GPU_TEMP_WARN": {"type": int, "min": 30, "max": 100, "default": GPU_TEMP_WARN},
    "GPU_TEMP_CRIT": {"type": int, "min": 40, "max": 105, "default": GPU_TEMP_CRIT},
    "RAM_CRIT": {"type": int, "min": 50, "max": 99, "default": RAM_CRIT},
    "DISK_WARN": {"type": int, "min": 50, "max": 98, "default": DISK_WARN},
    "DISK_CRIT": {"type": int, "min": 60, "max": 99, "default": DISK_CRIT},
    "PING_WARN_MS": {"type": int, "min": 20, "max": 500, "default": PING_WARN_MS},
    "PING_CRIT_MS": {"type": int, "min": 50, "max": 1000, "default": PING_CRIT_MS},
    "TELEMETRY_INTERVAL_NORMAL": {"type": float, "min": 0.5, "max": 10.0, "default": float(TELEMETRY_INTERVAL_NORMAL)},
    "TELEMETRY_INTERVAL_GAMING": {"type": float, "min": 1.0, "max": 15.0, "default": float(TELEMETRY_INTERVAL_GAMING)},
    "FPS_CAP_MARGIN_HZ": {"type": int, "min": 0, "max": 30, "default": FPS_CAP_MARGIN_HZ},
    "FPS_CAP_MIN": {"type": int, "min": 15, "max": 240, "default": FPS_CAP_MIN},
    "PSU_WATTAGE": {"type": int, "min": 200, "max": 2000, "default": PSU_WATTAGE},
    "START_MINIMIZED": {"type": bool, "default": START_MINIMIZED},
    "GAMING_INCLUDE_SERVICES": {"type": bool, "default": GAMING_INCLUDE_SERVICES},
    "GAMING_INCLUDE_NET_TUNING": {"type": bool, "default": GAMING_INCLUDE_NET_TUNING},
    "GAMING_INCLUDE_WIN_TUNING": {"type": bool, "default": GAMING_INCLUDE_WIN_TUNING},
    "GAMING_INCLUDE_DEFENDER_CAP": {"type": bool, "default": GAMING_INCLUDE_DEFENDER_CAP},
    "GAMING_CLOSE_BACKGROUND_APPS": {"type": bool, "default": GAMING_CLOSE_BACKGROUND_APPS},
    "GAMING_AUTO_GAME_BOOST": {"type": bool, "default": GAMING_AUTO_GAME_BOOST},
    "GAMING_CREATE_RESTORE_POINT": {"type": bool, "default": GAMING_CREATE_RESTORE_POINT},
    "GAMING_DISABLE_MOUSE_ACCEL": {"type": bool, "default": GAMING_DISABLE_MOUSE_ACCEL},
    "ISLC_STANDBY_THRESHOLD_MB": {"type": int, "min": 256, "max": 16384, "default": ISLC_STANDBY_THRESHOLD_MB},
    "ISLC_FREE_THRESHOLD_MB": {"type": int, "min": 256, "max": 16384, "default": ISLC_FREE_THRESHOLD_MB},
    "ISLC_PURGE_IGNORE_FREE_RAM": {"type": bool, "default": ISLC_PURGE_IGNORE_FREE_RAM},
}
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")


def valida_e_normalizza_settings(valori: dict) -> tuple[bool, dict, str]:
    """Valida e normalizza i parametri modificabili dall'utente contro USER_SETTINGS_SCHEMA."""
    if not isinstance(valori, dict):
        return False, {}, "Formato impostazioni non valido."

    puliti: dict = {}
    for chiave, spec in USER_SETTINGS_SCHEMA.items():
        if chiave not in valori:
            continue
        raw = valori[chiave]
        tipo = spec["type"]
        if tipo is str:
            val = str(raw).strip()
            if not _MODEL_NAME_RE.match(val):
                return False, {}, f"Valore non valido per {chiave}."
            puliti[chiave] = val
        elif tipo is int:
            try:
                val = int(str(raw).strip())
            except (TypeError, ValueError):
                return False, {}, f"{chiave} deve essere un numero intero."
            if val < spec["min"] or val > spec["max"]:
                return False, {}, f"{chiave} deve essere compreso tra {spec['min']} e {spec['max']}."
            puliti[chiave] = val
        elif tipo is bool:
            if isinstance(raw, bool):
                puliti[chiave] = raw
            elif str(raw).strip().lower() in ("1", "true", "yes", "si", "on"):
                puliti[chiave] = True
            elif str(raw).strip().lower() in ("0", "false", "no", "off"):
                puliti[chiave] = False
            else:
                return False, {}, f"{chiave} deve essere un valore booleano."
        elif tipo is float:
            try:
                val = float(str(raw).strip().replace(",", "."))
            except (TypeError, ValueError):
                return False, {}, f"{chiave} deve essere un numero valido."
            if val < spec["min"] or val > spec["max"]:
                return False, {}, f"{chiave} deve essere compreso tra {spec['min']} e {spec['max']}."
            puliti[chiave] = round(val, 2)

    cpu_w = puliti.get("CPU_WARN", CPU_WARN)
    cpu_c = puliti.get("CPU_CRIT", CPU_CRIT)
    if cpu_w >= cpu_c:
        return False, {}, "CPU_WARN deve essere inferiore a CPU_CRIT."

    gpu_w = puliti.get("GPU_TEMP_WARN", GPU_TEMP_WARN)
    gpu_c = puliti.get("GPU_TEMP_CRIT", GPU_TEMP_CRIT)
    if gpu_w >= gpu_c:
        return False, {}, "GPU_TEMP_WARN deve essere inferiore a GPU_TEMP_CRIT."

    disk_w = puliti.get("DISK_WARN", DISK_WARN)
    disk_c = puliti.get("DISK_CRIT", DISK_CRIT)
    if disk_w >= disk_c:
        return False, {}, "DISK_WARN deve essere inferiore a DISK_CRIT."

    ping_w = puliti.get("PING_WARN_MS", PING_WARN_MS)
    ping_c = puliti.get("PING_CRIT_MS", PING_CRIT_MS)
    if ping_w >= ping_c:
        return False, {}, "PING_WARN_MS deve essere inferiore a PING_CRIT_MS."

    return True, puliti, "OK"


def applica_settings_in_memoria(valori: dict) -> None:
    """Aggiorna le variabili globali del modulo settings in memoria."""
    g = globals()
    for chiave, val in valori.items():
        if chiave in USER_SETTINGS_SCHEMA:
            g[chiave] = val


def carica_user_settings(path: str = USER_SETTINGS_FILE) -> dict:
    """Carica eventuali override utente da config/user_settings.json e li applica in memoria."""
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            dati = json.load(f)
        ok, puliti, _ = valida_e_normalizza_settings(dati)
        if ok and puliti:
            applica_settings_in_memoria(puliti)
            return puliti
    except Exception:
        pass
    return {}


def salva_user_settings(valori: dict, path: str = USER_SETTINGS_FILE) -> tuple[bool, str]:
    """Valida, salva su disco in config/user_settings.json e applica subito le impostazioni."""
    ok, puliti, err = valida_e_normalizza_settings(valori)
    if not ok:
        return False, err
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(puliti, f, indent=2, ensure_ascii=False)
        applica_settings_in_memoria(puliti)
        return True, "Impostazioni salvate correttamente."
    except Exception as exc:
        return False, f"Impossibile salvare le impostazioni: {exc}"


def esporta_user_settings_json(dest_path: str, valori: dict | None = None) -> tuple[bool, str]:
    """Esporta un profilo JSON portabile (soglie e preferenze Gaming Mode, senza segreti/API key)."""
    if not isinstance(dest_path, str) or not dest_path.strip():
        return False, "Percorso di esportazione non valido."
    sorgente = valori if isinstance(valori, dict) else {
        k: globals().get(k, spec["default"]) for k, spec in USER_SETTINGS_SCHEMA.items()
    }
    ok, puliti, err = valida_e_normalizza_settings(sorgente)
    if not ok:
        return False, err
    payload = {
        "app": "PC Agent AI",
        "app_version": APP_VERSION,
        "settings": puliti,
    }
    try:
        parent = os.path.dirname(os.path.abspath(dest_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(dest_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        return True, f"Profilo esportato in {os.path.basename(dest_path)}."
    except Exception as exc:
        return False, f"Impossibile esportare il profilo: {exc}"


def importa_user_settings_json(src_path: str) -> tuple[bool, dict, str]:
    """Importa e valida un profilo JSON portabile senza applicarlo finché l'utente non salva."""
    if not isinstance(src_path, str) or not os.path.isfile(src_path):
        return False, {}, "File profilo JSON non trovato."
    try:
        with open(src_path, "r", encoding="utf-8") as f:
            dati = json.load(f)
    except Exception as exc:
        return False, {}, f"File JSON non valido: {exc}"

    raw_settings = dati.get("settings") if isinstance(dati, dict) and "settings" in dati else dati
    ok, puliti, err = valida_e_normalizza_settings(raw_settings)
    if not ok:
        return False, {}, err
    if not puliti:
        return False, {}, "Il file JSON non contiene parametri riconosciuti."
    return True, puliti, f"Profilo importato ({len(puliti)} parametri)."


def stato_gemini_api_key() -> dict:
    """Restituisce lo stato della GEMINI_API_KEY in forma sicura (mascherata)."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return {"configurata": False, "mascherata": ""}
    if len(key) <= 8:
        masked = "•" * len(key)
    else:
        masked = f"{key[:4]}••••{key[-4:]}"
    return {"configurata": True, "mascherata": masked}


def salva_gemini_api_key(api_key: str, env_path: str = ENV_FILE) -> tuple[bool, str]:
    """Salva o aggiorna GEMINI_API_KEY in config/.env e in os.environ senza mai esporre la chiave."""
    if not isinstance(api_key, str):
        return False, "API Key non valida."
    cleaned = api_key.strip()
    if not cleaned:
        return False, "Inserisci una GEMINI_API_KEY non vuota."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return False, "La GEMINI_API_KEY contiene caratteri non consentiti."
    if len(cleaned) < 10 or len(cleaned) > 256:
        return False, "Lunghezza della GEMINI_API_KEY non valida."

    try:
        os.makedirs(os.path.dirname(env_path), exist_ok=True)
        righe: list[str] = []
        if os.path.isfile(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                righe = f.read().splitlines()

        trovata = False
        nuove_righe: list[str] = []
        for riga in righe:
            if riga.strip().startswith("GEMINI_API_KEY="):
                nuove_righe.append(f"GEMINI_API_KEY={cleaned}")
                trovata = True
            else:
                nuove_righe.append(riga)
        if not trovata:
            nuove_righe.append(f"GEMINI_API_KEY={cleaned}")

        with open(env_path, "w", encoding="utf-8") as f:
            f.write("\n".join(nuove_righe) + "\n")

        os.environ["GEMINI_API_KEY"] = cleaned
        return True, "GEMINI_API_KEY salvata in config\\.env."
    except Exception as exc:
        return False, f"Impossibile salvare GEMINI_API_KEY: {exc}"


# Applica eventuali override utente già salvati all'import del modulo
carica_user_settings()
