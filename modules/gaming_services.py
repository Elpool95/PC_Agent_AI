# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Gestione reversibile dei servizi Windows in pausa (fissi + per-utente) e batch UAC Gaming/Balance."""

import re
import sys
import winreg
import psutil

from config.settings import (
    BASE_DIR,
    GAMING_PAUSABLE_SERVICES,
    GAMING_PAUSABLE_USER_SERVICE_PREFIXES,
)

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


def servizi_salvati_da_riavviare(servizi_in_pausa: list[str], load_state_fn) -> list[str]:
    """Unisce i servizi in pausa in memoria e quelli salvati nello snapshot persistente su disco."""
    stato = load_state_fn()
    su_disco = stato.get("servizi_in_pausa", [])
    unione = []
    for s in list(servizi_in_pausa) + (su_disco if isinstance(su_disco, list) else []):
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


def stato_servizi_dettaglio(nomi: tuple[str, ...] | list[str]) -> dict[str, str]:
    """Legge lo stato reale ('running', 'stopped', ecc.) di ciascun servizio Windows indicato."""
    esiti = {}
    for nome in nomi:
        try:
            esiti[nome] = psutil.win_service_get(nome).status()
        except Exception:
            esiti[nome] = "n/d"
    return esiti


def pausa_servizi_gaming(
    servizi: list[str] | None,
    servizi_in_pausa: list[str],
    load_state_fn,
    save_state_fn,
    exec_elevated_fn,
    invalidate_cache_fn,
) -> str:
    """Mette temporaneamente in pausa i servizi pesanti di Windows (richiede UAC) disabilitandone l'avvio per evitare riavvii automatici."""
    candidati = servizi_gaming_attivi() if servizi is None else [s for s in servizi if _e_servizio_pausabile_valido(s)]
    if not candidati:
        return "Nessun servizio background pesante attivo da mettere in pausa."

    stato = load_state_fn()
    saved_types = stato.get("servizi_start_type")
    start_types: dict[str, str] = dict(saved_types) if isinstance(saved_types, dict) else {}
    fissi = [s for s in candidati if s in GAMING_PAUSABLE_SERVICES]
    for s in fissi:
        if s not in start_types or start_types[s] not in _VALID_SC_START_TYPES:
            cur_type = _leggi_start_type_servizio(s)
            start_types[s] = cur_type if cur_type in _VALID_SC_START_TYPES else _DEFAULT_SERVICE_START_TYPES.get(s, "auto")

    nomi_ps = ",".join(candidati)
    comandi = [f"sc.exe config {s} start= disabled | Out-Null" for s in fissi]
    comandi.append(f"Stop-Service -Name {nomi_ps} -Force -ErrorAction SilentlyContinue")
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = exec_elevated_fn(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            for s in candidati:
                if s not in servizi_in_pausa:
                    servizi_in_pausa.append(s)
            stato["servizi_in_pausa"] = servizi_salvati_da_riavviare(servizi_in_pausa, load_state_fn)
            stato["servizi_start_type"] = start_types
            save_state_fn(stato)
            invalidate_cache_fn()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return (
                f"Servizi messi in pausa e bloccati contro il riavvio automatico ({tag}): "
                f"{', '.join(candidati)} ●. Verranno ripristinati e riavviati con Balance."
            )
        if usato_uac:
            return "Pausa servizi annullata dall'utente nella finestra UAC (servizi lasciati attivi ○)."
        return f"Errore durante la pausa dei servizi: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante la pausa dei servizi: {exc}"


def riavvia_servizi_gaming(
    servizi: list[str] | None,
    servizi_in_pausa: list[str],
    load_state_fn,
    save_state_fn,
    exec_elevated_fn,
    invalidate_cache_fn,
) -> str:
    """Ripristina il tipo di avvio originale e riavvia i servizi messi in pausa durante la Gaming Mode."""
    da_riavviare = (
        servizi_salvati_da_riavviare(servizi_in_pausa, load_state_fn)
        if servizi is None
        else [s for s in servizi if _e_servizio_pausabile_valido(s)]
    )
    if not da_riavviare:
        return ""

    stato = load_state_fn()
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
    comandi.append(f"Start-Service -Name {','.join(da_riavviare)} -ErrorAction SilentlyContinue")
    ps_cmd = "; ".join(comandi)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"'
    try:
        ok, usato_uac, dettaglio = exec_elevated_fn(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
        )
        if ok:
            for s in da_riavviare:
                if s in servizi_in_pausa:
                    servizi_in_pausa.remove(s)
                start_types.pop(s, None)
            residui = [s for s in servizi_salvati_da_riavviare(servizi_in_pausa, load_state_fn) if s not in da_riavviare]
            if residui:
                stato["servizi_in_pausa"] = residui
            else:
                stato.pop("servizi_in_pausa", None)
            if start_types:
                stato["servizi_start_type"] = start_types
            else:
                stato.pop("servizi_start_type", None)
            save_state_fn(stato)
            invalidate_cache_fn()
            tag = "UAC confermato" if usato_uac else "eseguito come Admin, zero UAC"
            return f"Servizi Windows ripristinati e riavviati ({tag}): {', '.join(da_riavviare)} ○."
        if usato_uac:
            return "Riavvio servizi annullato nella finestra UAC (servizi ancora in pausa)."
        return f"Errore durante il riavvio dei servizi: {dettaglio or 'comando fallito'}"
    except Exception as exc:
        return f"Errore durante il riavvio dei servizi: {exc}"


def esegui_batch_ripristino_gaming(
    *,
    riavvia_servizi: bool,
    ripristina_rete: bool,
    ripristina_win_tuning: bool,
    ripristina_defender_cap: bool,
    servizi_in_pausa: list[str],
    load_state_fn,
    save_state_fn,
    exec_elevated_fn,
    invalidate_cache_fn,
    ha_net_fn,
    prepara_net_fn,
    ha_wg_fn,
    prepara_wg_fn,
    imposta_gamedvr_fn,
    ha_def_fn,
) -> dict:
    """Ripristina in un unico comando (0 UAC se Admin, 1 UAC se Standard) servizi, Net Tuning, Win Gaming Tuning e Defender Cap."""
    da_riavviare = servizi_salvati_da_riavviare(servizi_in_pausa, load_state_fn) if riavvia_servizi else []
    fa_rete = bool(ripristina_rete and ha_net_fn())
    fa_wg = bool(ripristina_win_tuning and ha_wg_fn())
    fa_def = bool(ripristina_defender_cap and ha_def_fn())
    if not da_riavviare and not fa_rete and not fa_wg and not fa_def:
        return {"eseguito": False, "messaggio": ""}

    stato = load_state_fn()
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
        net_cmds, _ = prepara_net_fn(attiva=False)
        comandi.extend(net_cmds)
        descrizioni.append("Net Tuning ripristinato")

    if fa_wg:
        wg_cmds, wg_snap = prepara_wg_fn(attiva=False)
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
        ok, usato_uac, dettaglio = exec_elevated_fn(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
            cwd=BASE_DIR,
        )
        if ok:
            if da_riavviare:
                for s in da_riavviare:
                    if s in servizi_in_pausa:
                        servizi_in_pausa.remove(s)
                    start_types.pop(s, None)
                residui = [s for s in servizi_salvati_da_riavviare(servizi_in_pausa, load_state_fn) if s not in da_riavviare]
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
                imposta_gamedvr_fn(abilita=(orig_dvr != 0))
                stato.pop("win_gaming_snapshot", None)
            if fa_def:
                stato.pop("defender_scan_snapshot", None)
            save_state_fn(stato)
            invalidate_cache_fn()
            prefix = (
                "Batch ripristino UAC confermato (1 solo prompt)"
                if usato_uac
                else "Batch ripristino applicato (Admin, zero UAC)"
            )
            return {"eseguito": True, "messaggio": f"{prefix}: {' | '.join(descrizioni)} ○."}
        if usato_uac:
            return {"eseguito": False, "messaggio": "Ripristino impostazioni annullato nella finestra UAC ○."}
        return {"eseguito": False, "messaggio": f"Errore durante il ripristino: {dettaglio or 'comando fallito'}"}
    except Exception as exc:
        return {"eseguito": False, "messaggio": f"Errore durante il batch di ripristino: {exc}"}


def esegui_batch_uac_gaming(
    *,
    servizi: list[str] | None,
    abilita_hags_flag: bool,
    pulisci_standby: bool,
    ottimizza_rete: bool,
    attiva_win_tuning: bool,
    attiva_defender_cap: bool,
    servizi_in_pausa: list[str],
    load_state_fn,
    save_state_fn,
    exec_elevated_fn,
    invalidate_cache_fn,
    is_admin_fn,
    prepara_net_fn,
    prepara_wg_fn,
    imposta_gamedvr_fn,
    stato_def_fn,
    svuota_standby_fn,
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
    stato = load_state_fn()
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
        net_cmds, net_snapshot = prepara_net_fn(attiva=True)
        comandi.extend(net_cmds)
        descrizioni.append("Net Tuning attivo (No Throttling + Nagle OFF + NIC EEE OFF)")

    if attiva_win_tuning:
        wg_cmds, wg_snapshot = prepara_wg_fn(attiva=True)
        comandi.extend(wg_cmds)
        descrizioni.append("Win Gaming Tuning attivo (MMCSS Games + Core Parking OFF + GameDVR OFF)")

    if attiva_defender_cap:
        if not isinstance(stato.get("defender_scan_snapshot"), dict):
            cur_def = stato_def_fn()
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
        if is_admin_fn():
            standby_in_process = svuota_standby_fn()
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
        ok, usato_uac, dettaglio = exec_elevated_fn(
            "powershell.exe",
            ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            parametri,
            cwd=BASE_DIR,
        )
        if ok:
            salva_stato = False
            if candidati:
                for s in candidati:
                    if s not in servizi_in_pausa:
                        servizi_in_pausa.append(s)
                stato["servizi_in_pausa"] = servizi_salvati_da_riavviare(servizi_in_pausa, load_state_fn)
                stato["servizi_start_type"] = start_types
                salva_stato = True
            if ottimizza_rete and net_snapshot is not None:
                stato["net_tuning_snapshot"] = net_snapshot
                salva_stato = True
            if attiva_win_tuning and wg_snapshot is not None:
                imposta_gamedvr_fn(abilita=False)
                stato["win_gaming_snapshot"] = wg_snapshot
                salva_stato = True
            if attiva_defender_cap and def_snapshot is not None:
                stato["defender_scan_snapshot"] = def_snapshot
                salva_stato = True
            if salva_stato:
                save_state_fn(stato)
            invalidate_cache_fn()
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
            return {"eseguito": False, "messaggio": "Batch ottimizzazioni annullato dall'utente nella finestra UAC ○."}
        return {"eseguito": False, "messaggio": f"Errore durante il batch ottimizzazioni: {dettaglio or 'comando fallito'}"}
    except Exception as exc:
        return {"eseguito": False, "messaggio": f"Errore durante il batch ottimizzazioni: {exc}"}
