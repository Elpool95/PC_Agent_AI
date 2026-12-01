# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Ottimizzazioni avanzate Windows Gaming (MMCSS Tasks\\Games, CPU Core Parking, GameDVR, MPO, MSI Mode)."""

import ctypes
import json
import os
import re
import subprocess
import winreg

from config.settings import GAMING_STATE_FILE, NO_WINDOW

_MMCSS_GAMES_SUBKEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games"
_GAME_CONFIG_STORE_SUBKEY = r"System\GameConfigStore"
_GAMEDVR_SUBKEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\GameDVR"
_DWM_SUBKEY = r"SOFTWARE\Microsoft\Windows\Dwm"
_PCI_ENUM_SUBKEY = r"SYSTEM\CurrentControlSet\Enum\PCI"


def _carica_stato_file(path: str | None = None) -> dict:
    target = path or GAMING_STATE_FILE
    try:
        if os.path.isfile(target):
            with open(target, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def _salva_stato_file(stato: dict, path: str | None = None) -> None:
    target = path or GAMING_STATE_FILE
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(stato, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def _leggi_reg_valore(hive, subkey: str, nome: str):
    """Legge un valore dal Registro Windows restituendo None se assente o inaccessibile."""
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, nome)
            return val
    except OSError:
        return None


def _leggi_core_parking_ac() -> int | None:
    """Legge la percentuale minima di core attivi AC (CPMINCORES: 100 = Core Parking OFF)."""
    try:
        out = subprocess.check_output(
            ["powercfg", "/q", "SCHEME_CURRENT", "SUB_PROCESSOR", "CPMINCORES"],
            encoding="cp850",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=NO_WINDOW,
        )
        # Supporta sia Windows italiano ('Indice impostazione alimentazione CA corrente: 0x00000064')
        # sia Windows inglese ('Current AC Power Setting Index: 0x00000064')
        m = re.search(r"(?:CA|AC)[^:\r\n]*:\s*0x([0-9a-fA-F]+)", out, re.IGNORECASE)
        if m:
            return int(m.group(1), 16)
    except Exception:
        pass
    return None


def stato_mmcss_games_e_core_parking() -> dict:
    """Legge lo stato MMCSS Tasks\\Games (GPU Priority, Priority, Scheduling Category) e CPU Core Parking."""
    gpu_prio = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "GPU Priority")
    prio = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "Priority")
    sched = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "Scheduling Category")
    sfio = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _MMCSS_GAMES_SUBKEY, "SFIO Priority")

    gpu_prio_int = int(gpu_prio) if isinstance(gpu_prio, int) else None
    prio_int = int(prio) if isinstance(prio, int) else None
    sched_str = str(sched).strip() if sched is not None else ""
    sfio_str = str(sfio).strip() if sfio is not None else ""

    mmcss_attivo = (
        gpu_prio_int == 8
        and prio_int == 6
        and sched_str.lower() == "high"
        and sfio_str.lower() == "high"
    )
    cp_ac = _leggi_core_parking_ac()
    core_parking_off = (cp_ac == 100) if cp_ac is not None else None

    return {
        "attivo": mmcss_attivo and (core_parking_off is not False),
        "mmcss_attivo": mmcss_attivo,
        "core_parking_off": core_parking_off,
        "cpmincores_ac": cp_ac,
        "gpu_priority": gpu_prio_int,
        "priority": prio_int,
        "scheduling_category": sched_str or "N/D",
        "sfio_priority": sfio_str or "N/D",
    }


def stato_gamedvr_e_mpo() -> dict:
    """Legge lo stato di GameDVR/Xbox Game Bar capture (HKCU) e MPO Multi-Plane Overlay (HKLM Dwm)."""
    dvr_en = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _GAME_CONFIG_STORE_SUBKEY, "GameDVR_Enabled")
    app_cap = _leggi_reg_valore(winreg.HKEY_CURRENT_USER, _GAMEDVR_SUBKEY, "AppCaptureEnabled")
    mpo_val = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DWM_SUBKEY, "OverlayTestMode")

    dvr_int = int(dvr_en) if isinstance(dvr_en, int) else None
    cap_int = int(app_cap) if isinstance(app_cap, int) else None
    mpo_int = int(mpo_val) if isinstance(mpo_val, int) else None

    gamedvr_off = (dvr_int == 0) and (cap_int in (0, None))
    mpo_disabilitato = mpo_int == 5

    return {
        "gamedvr_off": gamedvr_off,
        "gamedvr_enabled": dvr_int,
        "app_capture_enabled": cap_int,
        "mpo_disabilitato": mpo_disabilitato,
        "overlay_test_mode": mpo_int,
    }


def _pulizia_descrizione_pci(raw: str) -> str:
    """Estrae il nome leggibile da DeviceDesc Windows (es. '@oem12.inf,...;NVIDIA GeForce RTX 3070')."""
    s = str(raw or "").strip()
    if ";" in s:
        s = s.rsplit(";", 1)[-1].strip()
    return s or "Dispositivo PCI"


def stato_msi_mode_dispositivi() -> dict:
    """Verifica in sola lettura se GPU NVIDIA e schede di rete PCI usano MSI Mode (MSISupported=1)."""
    gpu_list: list[dict] = []
    nic_list: list[dict] = []

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _PCI_ENUM_SUBKEY, 0, winreg.KEY_READ) as pci_root:
            idx_dev = 0
            while True:
                try:
                    dev_id = winreg.EnumKey(pci_root, idx_dev)
                except OSError:
                    break
                idx_dev += 1
                dev_upper = dev_id.upper()
                try:
                    with winreg.OpenKey(pci_root, dev_id, 0, winreg.KEY_READ) as dev_key:
                        idx_inst = 0
                        while True:
                            try:
                                inst_id = winreg.EnumKey(dev_key, idx_inst)
                            except OSError:
                                break
                            idx_inst += 1
                            inst_path = f"{_PCI_ENUM_SUBKEY}\\{dev_id}\\{inst_id}"
                            cls = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "Class") or "").strip().lower()
                            if cls not in ("display", "net"):
                                continue
                            nome_raw = (
                                _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "FriendlyName")
                                or _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, inst_path, "DeviceDesc")
                                or dev_id
                            )
                            nome = _pulizia_descrizione_pci(str(nome_raw))
                            msi_path = (
                                f"{inst_path}\\Device Parameters\\Interrupt Management\\"
                                "MessageSignaledInterruptProperties"
                            )
                            msi_val = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, msi_path, "MSISupported")
                            entry = {
                                "nome": nome,
                                "msi_attivo": msi_val == 1,
                                "msi_valore": int(msi_val) if isinstance(msi_val, int) else 0,
                                "pci_id": dev_id,
                            }
                            if cls == "display" and ("VEN_10DE" in dev_upper or "nvidia" in nome.lower()):
                                gpu_list.append(entry)
                            elif cls == "net" and "virtual" not in nome.lower() and "wan miniport" not in nome.lower():
                                nic_list.append(entry)
                except OSError:
                    continue
    except OSError:
        pass

    tutti_dispositivi = gpu_list + nic_list
    tutti_ok = bool(tutti_dispositivi) and all(d["msi_attivo"] for d in tutti_dispositivi)
    parti = []
    if gpu_list:
        g_ok = sum(1 for d in gpu_list if d["msi_attivo"])
        parti.append(f"GPU MSI: {g_ok}/{len(gpu_list)}")
    if nic_list:
        n_ok = sum(1 for d in nic_list if d["msi_attivo"])
        parti.append(f"NIC MSI: {n_ok}/{len(nic_list)}")

    return {
        "gpu": gpu_list,
        "nic": nic_list,
        "tutti_ottimizzati": tutti_ok,
        "riepilogo": " | ".join(parti) if parti else "Nessun dispositivo PCI GPU/NIC rilevato",
    }


def stato_win_gaming_tuning() -> dict:
    """Restituisce lo stato aggregato di MMCSS Tasks\\Games, CPU Core Parking, GameDVR, MPO e MSI Mode."""
    mmcss = stato_mmcss_games_e_core_parking()
    dvr_mpo = stato_gamedvr_e_mpo()
    msi = stato_msi_mode_dispositivi()

    attivo = bool(mmcss["attivo"] and dvr_mpo["gamedvr_off"])
    parziale = bool(mmcss["mmcss_attivo"] or mmcss["core_parking_off"] or dvr_mpo["gamedvr_off"])

    return {
        "attivo": attivo,
        "parziale": parziale,
        "mmcss_attivo": mmcss["mmcss_attivo"],
        "core_parking_off": mmcss["core_parking_off"],
        "cpmincores_ac": mmcss["cpmincores_ac"],
        "gamedvr_off": dvr_mpo["gamedvr_off"],
        "mpo_disabilitato": dvr_mpo["mpo_disabilitato"],
        "msi_ottimizzato": msi["tutti_ottimizzati"],
        "msi_riepilogo": msi["riepilogo"],
        "dettaglio_mmcss": mmcss,
        "dettaglio_gamedvr_mpo": dvr_mpo,
        "dettaglio_msi": msi,
    }


def _imposta_gamedvr_hkcu(abilita: bool) -> None:
    """Scrive GameDVR_Enabled e AppCaptureEnabled in HKCU (nessun UAC richiesto)."""
    val = 1 if abilita else 0
    for subkey, nome in (
        (_GAME_CONFIG_STORE_SUBKEY, "GameDVR_Enabled"),
        (_GAMEDVR_SUBKEY, "AppCaptureEnabled"),
    ):
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, nome, 0, winreg.REG_DWORD, val)
        except OSError:
            pass


def _prepara_comandi_win_gaming(attiva: bool, disabilita_mpo: bool = False) -> tuple[list[str], dict]:
    """Costruisce i comandi PowerShell sicuri (solo apici singoli) per MMCSS Games, Core Parking e MPO."""
    stato = _carica_stato_file()
    comandi: list[str] = []

    if attiva:
        snap_esistente = stato.get("win_gaming_snapshot")
        if isinstance(snap_esistente, dict) and snap_esistente:
            snapshot = dict(snap_esistente)
        else:
            mm = stato_mmcss_games_e_core_parking()
            dm = stato_gamedvr_e_mpo()
            snapshot = {
                "GPU Priority": mm["gpu_priority"],
                "Priority": mm["priority"],
                "Scheduling Category": mm["scheduling_category"],
                "SFIO Priority": mm["sfio_priority"],
                "cpmincores_ac": mm["cpmincores_ac"],
                "GameDVR_Enabled": dm["gamedvr_enabled"],
                "AppCaptureEnabled": dm["app_capture_enabled"],
                "OverlayTestMode": dm["overlay_test_mode"],
            }

        comandi.extend([
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'GPU Priority' /t REG_DWORD /d 8 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v Priority /t REG_DWORD /d 6 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Scheduling Category' /t REG_SZ /d High /f | Out-Null",
            f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'SFIO Priority' /t REG_SZ /d High /f | Out-Null",
            "powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR CPMINCORES 100 | Out-Null",
            "powercfg.exe /setactive SCHEME_CURRENT | Out-Null",
        ])
        if disabilita_mpo:
            comandi.append(
                f"reg.exe add 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /t REG_DWORD /d 5 /f | Out-Null"
            )
        return comandi, snapshot

    # Ripristino ai valori salvati (o default sicuri di Windows)
    snapshot = stato.get("win_gaming_snapshot") if isinstance(stato.get("win_gaming_snapshot"), dict) else {}
    orig_gpu = snapshot.get("GPU Priority")
    orig_gpu_val = int(orig_gpu) if isinstance(orig_gpu, int) and 0 <= orig_gpu <= 31 else 8
    orig_prio = snapshot.get("Priority")
    orig_prio_val = int(orig_prio) if isinstance(orig_prio, int) and 1 <= orig_prio <= 8 else 2
    orig_sched = str(snapshot.get("Scheduling Category") or "Medium").strip()
    if orig_sched not in ("Low", "Medium", "High"):
        orig_sched = "Medium"
    orig_sfio = str(snapshot.get("SFIO Priority") or "Normal").strip()
    if orig_sfio not in ("Idle", "Low", "Normal", "High"):
        orig_sfio = "Normal"
    orig_cp = snapshot.get("cpmincores_ac")
    orig_cp_val = int(orig_cp) if isinstance(orig_cp, int) and 0 <= orig_cp <= 100 else 5

    comandi.extend([
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'GPU Priority' /t REG_DWORD /d {orig_gpu_val} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v Priority /t REG_DWORD /d {orig_prio_val} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'Scheduling Category' /t REG_SZ /d {orig_sched} /f | Out-Null",
        f"reg.exe add 'HKLM\\{_MMCSS_GAMES_SUBKEY}' /v 'SFIO Priority' /t REG_SZ /d {orig_sfio} /f | Out-Null",
        f"powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR CPMINCORES {orig_cp_val} | Out-Null",
        "powercfg.exe /setactive SCHEME_CURRENT | Out-Null",
    ])
    orig_mpo = snapshot.get("OverlayTestMode")
    if isinstance(orig_mpo, int) and 0 <= orig_mpo <= 10:
        comandi.append(
            f"reg.exe add 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /t REG_DWORD /d {orig_mpo} /f | Out-Null"
        )
    else:
        comandi.append(
            f"reg.exe delete 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /f 2>$null | Out-Null"
        )
    return comandi, snapshot


def attiva_win_gaming_tuning(disabilita_mpo: bool = False) -> str:
    """Attiva MMCSS Tasks\\Games (GPU=8, Priority=6, High), CPU Core Parking OFF, GameDVR OFF (e opz. MPO OFF) con 1 UAC."""
    comandi, snapshot = _prepara_comandi_win_gaming(attiva=True, disabilita_mpo=disabilita_mpo)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{"; ".join(comandi)}"'
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", parametri, None, 0)
        if ret > 32:
            _imposta_gamedvr_hkcu(abilita=False)
            stato = _carica_stato_file()
            stato["win_gaming_snapshot"] = snapshot
            _salva_stato_file(stato)
            mpo_txt = " + MPO OFF (riavvio PC richiesto)" if disabilita_mpo else ""
            return (
                "Win Gaming Tuning attivato (UAC confermato): MMCSS Tasks\\Games (GPU=8, Priority=6, High), "
                f"CPU Core Parking OFF (100%) e GameDVR OFF{mpo_txt} ●."
            )
        return "Attivazione Win Gaming Tuning annullata dall'utente nella finestra UAC ○."
    except Exception as exc:
        return f"Errore durante l'attivazione del Win Gaming Tuning: {exc}"


def ripristina_win_gaming_tuning() -> str:
    """Ripristina MMCSS Tasks\\Games, CPU Core Parking, GameDVR e MPO ai valori Windows originali."""
    comandi, snapshot = _prepara_comandi_win_gaming(attiva=False)
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{"; ".join(comandi)}"'
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", parametri, None, 0)
        if ret > 32:
            orig_dvr = snapshot.get("GameDVR_Enabled")
            _imposta_gamedvr_hkcu(abilita=(orig_dvr != 0))
            stato = _carica_stato_file()
            if "win_gaming_snapshot" in stato:
                stato.pop("win_gaming_snapshot", None)
                _salva_stato_file(stato)
            return "Win Gaming Tuning ripristinato ai valori Windows predefiniti (UAC confermato) ○."
        return "Ripristino Win Gaming Tuning annullato dall'utente nella finestra UAC."
    except Exception as exc:
        return f"Errore durante il ripristino del Win Gaming Tuning: {exc}"


def toggle_mpo_windows(disabilita: bool = True) -> str:
    """Disabilita (OverlayTestMode=5) o riabilita MPO (Multi-Plane Overlay) in HKLM\\Dwm con 1 UAC (richiede riavvio)."""
    if disabilita:
        cmd = f"reg.exe add 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /t REG_DWORD /d 5 /f | Out-Null"
    else:
        cmd = f"reg.exe delete 'HKLM\\{_DWM_SUBKEY}' /v OverlayTestMode /f 2>$null | Out-Null"
    parametri = f'-NoProfile -WindowStyle Hidden -Command "{cmd}"'
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", parametri, None, 0)
        if ret > 32:
            if disabilita:
                return "MPO (Multi-Plane Overlay) disabilitato (OverlayTestMode=5). Riavvia Windows per applicare la modifica ●."
            return "MPO (Multi-Plane Overlay) riabilitato ai valori predefiniti Windows. Riavvia Windows per applicare la modifica ○."
        return "Modifica MPO annullata dall'utente nella finestra UAC."
    except Exception as exc:
        return f"Errore durante la modifica di MPO: {exc}"
