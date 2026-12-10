# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Client HTTP Keep-Alive e parser single-pass per sensori LibreHardwareMonitor (localhost:8085)."""

import atexit
import http.client
import json
import re
import threading
import time
import urllib.request


_LHM_HTTP_LOCK = threading.Lock()
_LHM_HTTP_CONN: http.client.HTTPConnection | None = None
_LHM_DISCHI_CACHE: dict = {}
_LHM_OFFLINE_BACKOFF_SEC = 3.0
_LHM_STARTUP_BACKOFF_SEC = 0.35
_LHM_FAIL_UNTIL = 0.0
_LHM_STARTUP_UNTIL = 0.0


_LHM_NUM_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)")
_LHM_INT_RE = re.compile(r"(\d+)")


def reset_lhm_backoff() -> None:
    """Azzera il backoff LHM offline (chiamata quando LHM viene avviato)."""
    global _LHM_FAIL_UNTIL, _LHM_STARTUP_UNTIL
    _LHM_FAIL_UNTIL = 0.0
    _LHM_STARTUP_UNTIL = 0.0


def segnala_lhm_avviato(finestra_sec: float = 8.0) -> None:
    """Abilita il retry rapido (0.35 s) per alcuni secondi mentre LHM sta aprendo la porta 8085."""
    global _LHM_FAIL_UNTIL, _LHM_STARTUP_UNTIL
    _LHM_FAIL_UNTIL = 0.0
    _LHM_STARTUP_UNTIL = time.monotonic() + max(0.0, float(finestra_sec))


def _parse_numero_lhm(valore: str) -> float | None:
    """Estrae un valore numerico float da una stringa sensore LHM (es. '41,0 °C' -> 41.0)."""
    m = _LHM_NUM_RE.search(str(valore or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def _raccogli_sensori_drive_lhm(nodo, acc: dict) -> None:
    """Raccoglie ricorsivamente temperatura, vita residua e metriche S.M.A.R.T. di un singolo drive nel JSON LHM."""
    if isinstance(nodo, dict):
        testo = str(nodo.get("Text", "")).strip()
        valore = str(nodo.get("Value", "")).strip()
        tl = testo.lower()
        if valore:
            num = _parse_numero_lhm(valore)
            if "°c" in valore.lower() and num is not None:
                if "composite" in tl:
                    acc["temp_composite"] = num
                elif tl == "temperature":
                    acc["temp_main"] = num
                elif tl == "temperature #1" and "temp_alt" not in acc:
                    acc["temp_alt"] = num
            elif "%" in valore and num is not None:
                if tl in ("life", "remaining life", "health"):
                    acc["life_percent"] = max(0.0, min(100.0, num))
                elif "percentage used" in tl and "life_percent" not in acc:
                    acc["life_percent"] = max(0.0, min(100.0, 100.0 - num))
                elif "available spare" in tl and "threshold" not in tl:
                    acc["available_spare"] = num
            elif num is not None:
                if "power on hours" in tl:
                    acc["power_on_hours"] = int(round(num))
                elif "data written" in tl or "total lbas written" in tl:
                    if "tb" in valore.lower():
                        acc["data_written_gb"] = round(num * 1024.0, 1)
                    elif "gb" in valore.lower():
                        acc["data_written_gb"] = round(num, 1)
                elif "reallocated" in tl and "event" not in tl:
                    acc["reallocated"] = int(round(num))
                elif "pending" in tl:
                    acc["pending"] = int(round(num))
                elif "uncorrectable" in tl or "media errors" in tl:
                    acc["uncorrectable"] = int(round(num))
        for figlio in nodo.get("Children", []):
            _raccogli_sensori_drive_lhm(figlio, acc)
    elif isinstance(nodo, list):
        for elem in nodo:
            _raccogli_sensori_drive_lhm(elem, acc)


_GPU_NODE_MARKERS = ("nvidia", "geforce", "radeon", "rtx ", "gtx ", "gpu")


def _is_gpu_lhm_node(testo: str, img_low: str) -> bool:
    """Riconosce i rami GPU nel JSON di LibreHardwareMonitor per escludere le ventole della scheda video."""
    t_low = testo.lower()
    if any(m in t_low for m in _GPU_NODE_MARKERS):
        return True
    return "nvidia" in img_low or "ati." in img_low or "gpu" in img_low


def _componi_etichette_ventole(
    fans_rpm: list[tuple[str, str]],
    controls_map: dict[str, tuple[str, int]],
) -> list[str]:
    """Abbina le ventole attive (> 0 RPM) alle rispettive % PWM (con fallback RPM o soli Control > 0%)."""
    if fans_rpm:
        risultato = []
        for etichetta, rpm in fans_rpm:
            ctrl = controls_map.get(etichetta.lower())
            if ctrl is not None:
                risultato.append(f"{etichetta}: {ctrl[1]}%")
            else:
                risultato.append(f"{etichetta}: {rpm} RPM")
        return risultato
    return [f"{etichetta}: {pct}%" for etichetta, pct in controls_map.values() if pct > 0]


def _estrai_sensori_lhm_single_pass(nodo, includi_dischi: bool = True) -> dict:
    """Estrae temperatura CPU, potenza CPU, ventole attive (%) e (opz.) S.M.A.R.T. dischi in una singola visita del JSON LHM."""
    acc: dict = {
        "temp_cpu": None,
        "watt_pkg": None,
        "watt_cores": None,
        "ventole": [],
        "dischi_lhm": {},
    }
    fans_rpm: list[tuple[str, str]] = []
    controls_map: dict[str, tuple[str, int]] = {}

    def _visita(n, in_controls: bool = False, in_gpu: bool = False) -> None:
        if isinstance(n, dict):
            img = str(n.get("ImageURL", "")).lower()
            if "hdd.png" in img:
                if includi_dischi:
                    nome = str(n.get("Text", "")).strip()
                    if nome:
                        d_acc: dict = {}
                        _raccogli_sensori_drive_lhm(n, d_acc)
                        temp_num = d_acc.get("temp_composite")
                        if temp_num is None:
                            temp_num = d_acc.get("temp_main")
                        if temp_num is None:
                            temp_num = d_acc.get("temp_alt")
                        acc["dischi_lhm"][nome.lower()] = {
                            "modello_lhm": nome,
                            "temp_num": int(round(temp_num)) if temp_num is not None else None,
                            "temperatura_c": f"{int(round(temp_num))}°C" if temp_num is not None else "N/D",
                            "life_percent": int(round(d_acc["life_percent"])) if "life_percent" in d_acc else None,
                            "available_spare": int(round(d_acc["available_spare"])) if "available_spare" in d_acc else None,
                            "power_on_hours": d_acc.get("power_on_hours"),
                            "data_written_gb": d_acc.get("data_written_gb"),
                            "reallocated": d_acc.get("reallocated", 0),
                            "pending": d_acc.get("pending", 0),
                            "uncorrectable": d_acc.get("uncorrectable", 0),
                        }
                return

            testo = str(n.get("Text", "") or "")
            valore = str(n.get("Value", "") or "")
            nodo_gpu = in_gpu or _is_gpu_lhm_node(testo, img)
            nodo_controls = in_controls or testo.strip().lower() == "controls" or n.get("Type") == "Control"

            if acc["temp_cpu"] is None and ("CPU Package" in testo or "Core Average" in testo) and "°C" in valore:
                acc["temp_cpu"] = valore
            if "W" in valore:
                if acc["watt_pkg"] is None and "CPU Package" in testo:
                    acc["watt_pkg"] = valore
                elif acc["watt_cores"] is None and "CPU Cores" in testo:
                    acc["watt_cores"] = valore
            if not nodo_gpu:
                etichetta = testo.replace("Fan #", "F").strip()
                if "RPM" in valore:
                    m = _LHM_INT_RE.search(valore)
                    if m and int(m.group(1)) > 0:
                        fans_rpm.append((etichetta, m.group(1)))
                elif nodo_controls and "%" in valore:
                    pct_num = _parse_numero_lhm(valore)
                    if pct_num is not None and 0.0 <= pct_num <= 100.0:
                        controls_map.setdefault(etichetta.lower(), (etichetta, int(round(pct_num))))

            for figlio in n.get("Children", []):
                _visita(figlio, in_controls=nodo_controls, in_gpu=nodo_gpu)
        elif isinstance(n, list):
            for elem in n:
                _visita(elem, in_controls=in_controls, in_gpu=in_gpu)

    _visita(nodo)
    acc["ventole"] = _componi_etichette_ventole(fans_rpm, controls_map)
    return acc


def _cerca_temp_cpu(nodo) -> str | None:
    """Cerca il sensore temperatura CPU Package (°C) nel JSON di LibreHardwareMonitor."""
    return _estrai_sensori_lhm_single_pass(nodo, includi_dischi=False)["temp_cpu"]


def _cerca_potenza_cpu(nodo, target="CPU Package") -> str | None:
    """Cerca il sensore potenza CPU (W) nel JSON di LibreHardwareMonitor."""
    res = _estrai_sensori_lhm_single_pass(nodo, includi_dischi=False)
    return res["watt_pkg"] if "Package" in target else res["watt_cores"]


def _cerca_ventole_attive(nodo, risultati=None) -> list[str]:
    """Cerca le ventole di sistema attive (> 0 RPM) formattate in % (con fallback RPM) nel JSON di LibreHardwareMonitor."""
    trovate = _estrai_sensori_lhm_single_pass(nodo, includi_dischi=False)["ventole"]
    if risultati is not None:
        risultati.extend(trovate)
        return risultati
    return trovate


def _estrai_sensori_dischi_lhm(nodo, risultati=None) -> dict:
    """Estrae dal JSON LHM i sensori S.M.A.R.T./temperatura di tutti i dischi fisici indicizzati per nome normalizzato."""
    trovati = _estrai_sensori_lhm_single_pass(nodo, includi_dischi=True)["dischi_lhm"]
    if risultati is not None:
        risultati.update(trovati)
        return risultati
    return trovati


def _chiudi_lhm_http() -> None:
    """Chiude la connessione HTTP keep-alive verso LibreHardwareMonitor."""
    global _LHM_HTTP_CONN
    if _LHM_HTTP_CONN is not None:
        try:
            _LHM_HTTP_CONN.close()
        except Exception:
            pass
        _LHM_HTTP_CONN = None


atexit.register(_chiudi_lhm_http)


def _scarica_json_lhm() -> dict:
    """Scarica data.json da LibreHardwareMonitor (localhost:8085) riusando una connessione HTTP keep-alive."""
    # Rispetta eventuali mock di urllib.request.urlopen nei test unitari
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        # URL locale fisso http://localhost:8085/data.json (nessun input utente)
        with urllib.request.urlopen("http://localhost:8085/data.json", timeout=0.4) as resp:  # nosec B310
            return json.loads(resp.read().decode("utf-8"))

    global _LHM_HTTP_CONN, _LHM_FAIL_UNTIL, _LHM_STARTUP_UNTIL
    with _LHM_HTTP_LOCK:
        if time.monotonic() < _LHM_FAIL_UNTIL:
            raise OSError("LibreHardwareMonitor offline (backoff attivo)")
        tentativi = 2 if _LHM_HTTP_CONN is not None else 1
        for _ in range(tentativi):
            try:
                if _LHM_HTTP_CONN is None:
                    _LHM_HTTP_CONN = http.client.HTTPConnection("127.0.0.1", 8085, timeout=0.25)
                _LHM_HTTP_CONN.request("GET", "/data.json", headers={"Connection": "keep-alive"})
                resp = _LHM_HTTP_CONN.getresponse()
                body = resp.read()
                if resp.status == 200:
                    _LHM_FAIL_UNTIL = 0.0
                    _LHM_STARTUP_UNTIL = 0.0
                    return json.loads(body.decode("utf-8"))
                _chiudi_lhm_http()
                raise OSError(f"HTTP {resp.status}")
            except Exception:
                _chiudi_lhm_http()
        backoff = _LHM_STARTUP_BACKOFF_SEC if time.monotonic() < _LHM_STARTUP_UNTIL else _LHM_OFFLINE_BACKOFF_SEC
        _LHM_FAIL_UNTIL = time.monotonic() + backoff
        raise OSError("LibreHardwareMonitor non raggiungibile su 127.0.0.1:8085")


def leggi_sensori_lhm(
    includi_dischi: bool = True,
    scarica_fn=None,
    dischi_cache: dict | None = None,
) -> dict:
    """Legge in una sola chiamata HTTP (keep-alive) a LibreHardwareMonitor i sensori CPU/ventole e (opz.) S.M.A.R.T. dischi in single-pass."""
    global _LHM_DISCHI_CACHE
    cache_eff = _LHM_DISCHI_CACHE if dischi_cache is None else dischi_cache
    loader = _scarica_json_lhm if scarica_fn is None else scarica_fn
    try:
        dati = loader()
        calcola_dischi = includi_dischi or not cache_eff
        estratti = _estrai_sensori_lhm_single_pass(dati, includi_dischi=calcola_dischi)
        temp = estratti["temp_cpu"] or "N/D"
        temp_num = _parse_numero_lhm(temp)
        watt = estratti["watt_pkg"] or estratti["watt_cores"] or "N/D"
        ventole = estratti["ventole"]
        if calcola_dischi:
            dischi = estratti["dischi_lhm"]
            _LHM_DISCHI_CACHE = dischi
        else:
            dischi = cache_eff
        return {
            "temperatura_c": temp,
            "temperatura_num": temp_num,
            "potenza_w": watt,
            "ventole_rpm": ventole,
            "dischi_lhm": dischi,
        }
    except Exception:
        return {
            "temperatura_c": "-- °C (avvia LHM)",
            "temperatura_num": None,
            "potenza_w": "-- W",
            "ventole_rpm": [],
            "dischi_lhm": dict(cache_eff) if cache_eff else {},
        }


def leggi_sensori_cpu() -> dict:
    """Legge temperatura (°C), potenza (W) della CPU e ventole di sistema (% / fallback RPM) da LibreHardwareMonitor."""
    dati = leggi_sensori_lhm()
    return {
        "temperatura_c": dati["temperatura_c"],
        "potenza_w": dati["potenza_w"],
        "ventole_rpm": dati["ventole_rpm"],
    }


def leggi_temp_cpu() -> str:
    """Legge la temperatura della CPU da LibreHardwareMonitor (http://localhost:8085/data.json) se attivo."""
    return leggi_sensori_cpu()["temperatura_c"]
