# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Analisi CPU/RAM/processi e terminazione sicura con denylist di sistema."""

import os
import psutil

from config.settings import PROTECTED_PROCESSES

_PROCESSI_SISTEMA_PROTETTI = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "taskmgr.exe", "audiodg.exe", "fontdrvhost.exe",
    "memory compression", "sihost.exe", "ctfmon.exe", "searchhost.exe",
    "librehardwaremonitor.exe",
}


def analizza_sistema(limite: int = 10, psutil_mod=None) -> dict:
    """Campiona l'utilizzo reale di CPU, RAM, i Top N processi CPU/RAM (con processo padre) e il riepilogo aggregato per app."""
    ps = psutil_mod or psutil
    limite = max(1, min(int(limite), 25))
    n_logici = ps.cpu_count(logical=True) or 1

    snapshot_procs = []
    for p in ps.process_iter(["pid", "ppid", "name", "cpu_percent", "memory_info"]):
        try:
            nome = p.info.get("name")
            if not nome or nome == "System Idle Process":
                continue
            if callable(getattr(p, "cpu_percent", None)):
                p.cpu_percent(interval=None)
            snapshot_procs.append(p)
        except (ps.NoSuchProcess, ps.AccessDenied):
            pass

    cpu = ps.cpu_percent(interval=0.8)
    ram = ps.virtual_memory()

    pid_to_name = {}
    for p in snapshot_procs:
        pid_val = p.info.get("pid")
        if pid_val is not None:
            pid_to_name[pid_val] = p.info.get("name") or ""

    processi = []
    per_app = {}
    for p in snapshot_procs:
        try:
            nome = p.info.get("name")
            if not nome or nome == "System Idle Process":
                continue
            if callable(getattr(p, "cpu_percent", None)):
                raw_cpu = p.cpu_percent(interval=None)
                cpu_norm = round(min(raw_cpu / n_logici, 100.0), 1)
            else:
                cpu_norm = round(float(p.info.get("cpu_percent") or 0.0), 1)

            mem = None
            if callable(getattr(p, "memory_info", None)):
                try:
                    mem = p.memory_info()
                except (ps.NoSuchProcess, ps.AccessDenied):
                    mem = p.info.get("memory_info")
            else:
                mem = p.info.get("memory_info")
            ram_mb = round(mem.rss / (1024 * 1024), 1) if mem else 0.0

            ppid = p.info.get("ppid")
            parent_name = pid_to_name.get(ppid, "") if ppid else ""
            if not parent_name and ppid and ppid > 0:
                try:
                    parent_name = ps.Process(ppid).name()
                except Exception:
                    parent_name = f"PID {ppid}"
            parent_label = (
                f"{parent_name} ({ppid})"
                if (parent_name and ppid and not parent_name.startswith("PID "))
                else (parent_name or "Sistema")
            )

            item = {
                "pid": p.info["pid"],
                "ppid": ppid,
                "name": nome,
                "parent": parent_label,
                "cpu_percent": cpu_norm,
                "ram_mb": ram_mb,
            }
            processi.append(item)

            agg = per_app.setdefault(nome, {"name": nome, "istanze": 0, "cpu_percent": 0.0, "ram_mb": 0.0})
            agg["istanze"] += 1
            agg["cpu_percent"] = round(agg["cpu_percent"] + cpu_norm, 1)
            agg["ram_mb"] = round(agg["ram_mb"] + ram_mb, 1)
        except (ps.NoSuchProcess, ps.AccessDenied):
            pass

    top_cpu = sorted(processi, key=lambda x: (x["cpu_percent"], x["ram_mb"]), reverse=True)[:limite]
    top_ram = sorted(processi, key=lambda x: x["ram_mb"], reverse=True)[:limite]
    top_app_ram = sorted(per_app.values(), key=lambda x: x["ram_mb"], reverse=True)[:5]
    return {
        "cpu_percent": cpu,
        "ram_percent": ram.percent,
        "ram_usata_gb": round(ram.used / (1024**3), 2),
        "ram_totale_gb": round(ram.total / (1024**3), 2),
        "top_processi_cpu": top_cpu,
        "top_processi_ram": top_ram,
        "top_app_ram": top_app_ram,
    }


def termina_processo(target: str, psutil_mod=None) -> str:
    """Termina in modo sicuro un processo dato il suo PID numerico o il nome esatto (es. 'notepad.exe')."""
    ps = psutil_mod or psutil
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
            p = ps.Process(pid)
            nome = p.name()
            if nome.lower() in bloccati:
                return f"Operazione bloccata: '{nome}' (PID {pid}) è un processo protetto o di sistema."
            p.terminate()
            return f"Processo '{nome}' (PID {pid}) terminato correttamente."
        except ps.NoSuchProcess:
            return f"Nessun processo trovato con PID {pid}."
        except ps.AccessDenied:
            return f"Permessi insufficienti per terminare il PID {pid}."
        except Exception as e:
            return f"Errore durante la terminazione del PID {pid}: {e}"

    nome_target = target_str.lower()
    nome_target_exe = nome_target if nome_target.endswith(".exe") else f"{nome_target}.exe"

    if nome_target in bloccati or nome_target_exe in bloccati:
        return f"Operazione bloccata: '{target_str}' è un processo protetto o di sistema."

    terminati = 0
    errori_permessi = 0
    for p in ps.process_iter(["pid", "name"]):
        try:
            nome = (p.info["name"] or "").lower()
            if nome in (nome_target, nome_target_exe):
                if p.info["pid"] == mio_pid:
                    continue
                p.terminate()
                terminati += 1
        except ps.AccessDenied:
            errori_permessi += 1
        except ps.NoSuchProcess:
            pass

    if terminati > 0:
        extra = f" ({errori_permessi} istanze non terminate per permessi insufficienti)" if errori_permessi else ""
        return f"Terminati {terminati} processi '{target_str}'{extra}."
    if errori_permessi > 0:
        return f"Permessi insufficienti per terminare '{target_str}'."
    return f"Nessun processo attivo trovato con nome '{target_str}'."
