# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import concurrent.futures
import ctypes
import os
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext
import webbrowser
import psutil
from config import settings as config
from modules import installer, lhm_sensors, tools
from modules.ai_agent import GeminiAgent
from modules.tray import WindowsTrayIcon


def _estrai_numero_float(valore) -> float | None:
    """Estrae il primo numero (supportando virgola o punto decimale) da un valore numerico o stringa sensore."""
    if isinstance(valore, (int, float)) and not isinstance(valore, bool):
        return float(valore)
    if valore is None:
        return None
    m = re.search(r"(-?\d+(?:[.,]\d+)?)", str(valore))
    return float(m.group(1).replace(",", ".")) if m else None


def _colore_cpu_telemetria(cpu_percent: float, cpu_temp_num: float | None) -> str:
    """Calcola il colore della barra CPU considerando sia carico (%) sia temperatura (°C)."""
    crit = cpu_percent >= config.CPU_CRIT or (cpu_temp_num is not None and cpu_temp_num >= config.CPU_CRIT)
    if crit:
        return "#ff5252"
    warn = cpu_percent >= config.CPU_WARN or (cpu_temp_num is not None and cpu_temp_num >= config.CPU_WARN)
    if warn:
        return "#ffb74d"
    return "#81c784"


def _colore_ping_telemetria(ping_ms: float | None, ping_stato: str) -> str:
    """Calcola il colore della barra Rete in base alla latenza ping (ms) o timeout."""
    if str(ping_stato).strip().lower() == "timeout":
        return "#ff5252"
    if ping_ms is not None:
        if ping_ms >= config.PING_CRIT_MS:
            return "#ff5252"
        if ping_ms > config.PING_WARN_MS:
            return "#ffb74d"
    return "#4db6ac"


class _RichTelemetryRow(tk.Frame):
    """Riga telemetria multi-colore: colora singolarmente i valori critici mantenendo API compatibile con tk.Label."""

    def __init__(self, parent, text="", fg="#81c784", bg="#141414", font=("Consolas", 10, "bold")):
        super().__init__(parent, bg=bg)
        self._bg = bg
        self._font = font
        self._text = text
        self._fg = fg
        self._segments: list[tuple[str, str]] = [(text, fg)] if text else []
        self._labels: list[tk.Label] = []
        self._render()

    def set_segments(self, segments: list[tuple[str, str]], summary_fg: str | None = None):
        self._segments = [(t, c) for t, c in segments if t]
        self._text = "".join(t for t, _ in self._segments)
        if summary_fg is not None:
            self._fg = summary_fg
        elif self._segments:
            self._fg = self._segments[0][1]
        self._render()

    def _render(self):
        while len(self._labels) < len(self._segments):
            lbl = tk.Label(self, bg=self._bg, font=self._font, bd=0, padx=0, pady=0)
            lbl.pack(side=tk.LEFT)
            self._labels.append(lbl)
        while len(self._labels) > len(self._segments):
            self._labels.pop().destroy()
        for lbl, (txt, col) in zip(self._labels, self._segments):
            lbl.config(text=txt, fg=col)

    def config(self, **kwargs):
        if "text" in kwargs or "fg" in kwargs:
            txt = kwargs.pop("text", self._text)
            col = kwargs.pop("fg", self._fg)
            self.set_segments([(txt, col)], summary_fg=col)
        if kwargs:
            super().config(**kwargs)

    configure = config

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "fg":
            return self._fg
        return super().cget(key)

class PCAgentGUI:
    def __init__(self, root, start_minimized: bool | None = None, enable_tray: bool = True):
        self.root = root
        self.root.title("PC Agent AI — Windows Monitor & Optimizer")
        self.root.geometry("850x695")
        self.root.minsize(780, 600)
        self.root.configure(bg="#1e1e1e")
        icon_path = os.path.join(config.BASE_DIR, "doc", "assets", "icon.ico")
        if os.path.isfile(icon_path):
            try:
                self.root.iconbitmap(icon_path)
            except Exception:
                pass

        self.agent = None

        # --- BARRA TELEMETRIA IN TEMPO REALE ---
        tele_frame = tk.Frame(root, bg="#141414", bd=1, relief=tk.SOLID)
        tele_frame.pack(fill=tk.X, padx=10, pady=(10, 5))

        row1 = tk.Frame(tele_frame, bg="#141414")
        row1.pack(fill=tk.X, padx=8, pady=(6, 2))

        self.lbl_cpu = _RichTelemetryRow(row1, text="CPU: --% | -- °C | -- W", bg="#141414", fg="#81c784", font=("Consolas", 10, "bold"))
        self.lbl_cpu.pack(side=tk.LEFT, padx=4)

        row_ram_main = tk.Frame(tele_frame, bg="#141414")
        row_ram_main.pack(fill=tk.X, padx=8, pady=2)

        self.lbl_ram = tk.Label(row_ram_main, text="RAM: --/-- GB (--%)", bg="#141414", fg="#4fc3f7", font=("Consolas", 10, "bold"))
        self.lbl_ram.pack(side=tk.LEFT, padx=4)

        row_ram = tk.Frame(tele_frame, bg="#141414")
        row_ram.pack(fill=tk.X, padx=8, pady=(0, 2))

        self.lbl_ram_banchi = tk.Label(
            row_ram, text="Banchi RAM: rilevamento in corso...", bg="#141414", fg="#80deea",
            font=("Consolas", 9), justify=tk.LEFT, anchor="w"
        )
        self.lbl_ram_banchi.pack(side=tk.LEFT, fill=tk.X, padx=4)

        row2 = tk.Frame(tele_frame, bg="#141414")
        row2.pack(fill=tk.X, padx=8, pady=2)

        self.disk_frame = row2
        self.disk_labels = {}
        self.lbl_disk_placeholder = tk.Label(
            row2, text="Dischi: rilevamento in corso...", bg="#141414", fg="#ce93d8",
            font=("Consolas", 10, "bold"), justify=tk.LEFT, anchor="w"
        )
        self.lbl_disk_placeholder.grid(row=0, column=0, sticky="w", padx=4)

        row3 = tk.Frame(tele_frame, bg="#141414")
        row3.pack(fill=tk.X, padx=8, pady=2)

        self.lbl_gpu = _RichTelemetryRow(row3, text="GPU: --% | --°C | VRAM: --/-- MB | -- W", bg="#141414", fg="#ffb74d", font=("Consolas", 10, "bold"))
        self.lbl_gpu.pack(side=tk.LEFT, padx=4)

        row4 = tk.Frame(tele_frame, bg="#141414")
        row4.pack(fill=tk.X, padx=8, pady=(2, 2))

        self.lbl_net = _RichTelemetryRow(row4, text="Rete: rilevamento in corso...", bg="#141414", fg="#4db6ac", font=("Consolas", 10, "bold"))
        self.lbl_net.pack(side=tk.LEFT, padx=4)

        row_psu = tk.Frame(tele_frame, bg="#141414")
        row_psu.pack(fill=tk.X, padx=8, pady=(2, 2))

        self.lbl_psu = _RichTelemetryRow(row_psu, text="PSU: rilevamento consumo...", bg="#141414", fg="#ffd54f", font=("Consolas", 10, "bold"))
        self.lbl_psu.pack(side=tk.LEFT, padx=4)

        row5 = tk.Frame(tele_frame, bg="#141414")
        row5.pack(fill=tk.X, padx=8, pady=(2, 6))

        self.gaming_grid_frame = row5
        for _col in range(3):
            self.gaming_grid_frame.columnconfigure(_col, weight=1, uniform="gaming_badge")
        self.gaming_badges = {}
        self.gaming_badge_meta = {}
        self._badge_tooltip_win = None
        self.lbl_gaming_status = tk.Label(
            row5, text="Gaming: rilevamento stato...", bg="#141414", fg="#9e9e9e",
            font=("Consolas", 9, "bold"), anchor="w"
        )
        self.lbl_gaming_status.grid(row=0, column=0, sticky="w", padx=4)

        # --- PULSANTI RAPIDI LOCALI ---
        btn_frame = tk.Frame(root, bg="#1e1e1e")
        btn_frame.pack(fill=tk.X, padx=10, pady=(5, 5))

        tk.Button(
            btn_frame, text="Top Process", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=lambda: threading.Thread(target=self.azione_stato_locale, daemon=True).start()
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_frame, text="Storage", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=lambda: threading.Thread(target=self.azione_dischi_locale, daemon=True).start()
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_frame, text="Ram Detail", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=lambda: threading.Thread(target=self.azione_ram_locale, daemon=True).start()
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_frame, text="StartUp App", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=lambda: threading.Thread(target=self.azione_avvio_locale, daemon=True).start()
        ).pack(side=tk.LEFT, padx=4)

        self.btn_gaming = tk.Button(
            btn_frame, text="Gaming Mode", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=lambda: threading.Thread(target=self.azione_gaming_locale, daemon=True).start()
        )
        self.btn_gaming.pack(side=tk.LEFT, padx=4)

        self.btn_bilanciato = tk.Button(
            btn_frame, text="Balance Mode", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=lambda: threading.Thread(target=self.azione_bilanciato_locale, daemon=True).start()
        )
        self.btn_bilanciato.pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_frame, text="Clear", bg="#3a2626", fg="#ffffff",
            activebackground="#5a3434", activeforeground="#ffffff",
            relief=tk.FLAT, padx=10, pady=5,
            command=self.pulisci_console
        ).pack(side=tk.RIGHT, padx=4)

        self.btn_settings = tk.Button(
            btn_frame, text="⚙", bg="#2d2d30", fg="#ffffff",
            activebackground="#3e3e42", activeforeground="#ffffff",
            font=("Segoe UI Symbol", 11), relief=tk.FLAT, padx=10, pady=2,
            command=self.apri_settings
        )
        self.btn_settings.pack(side=tk.RIGHT, padx=4)

        self.btn_admin = None
        if not tools.e_amministratore():
            self.btn_admin = tk.Button(
                btn_frame, text="🛡 Admin", bg="#2d3b2d", fg="#81c784",
                activebackground="#3b4f3b", activeforeground="#ffffff",
                relief=tk.FLAT, padx=10, pady=5,
                command=self.riavvia_come_admin
            )
            self.btn_admin.pack(side=tk.RIGHT, padx=4)

        # --- BARRA INFERIORE VERSIONI SISTEMA (ancorata in basso) ---
        footer_frame = tk.Frame(root, bg="#141414", bd=1, relief=tk.SOLID)
        footer_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(2, 8))

        self.lbl_footer = tk.Label(
            footer_frame, text="Rilevamento versione Windows 11 e driver grafico...",
            bg="#141414", fg="#9e9e9e", font=("Consolas", 9), anchor="w"
        )
        self.lbl_footer.pack(fill=tk.X, padx=8, pady=4)

        # --- BARRA DI INPUT (ancorata sopra il footer) ---
        input_frame = tk.Frame(root, bg="#1e1e1e")
        input_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(5, 4))

        self.entry = tk.Entry(
            input_frame, bg="#2d2d30", fg="#ffffff", insertbackground="#ffffff",
            font=("Segoe UI", 10), relief=tk.FLAT
        )
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7, padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self.invia_messaggio())

        self.send_btn = tk.Button(
            input_frame, text="Send", bg="#007acc", fg="#ffffff",
            activebackground="#005a9e", activeforeground="#ffffff",
            relief=tk.FLAT, padx=16, pady=6, command=self.invia_messaggio
        )
        self.send_btn.pack(side=tk.RIGHT)

        # --- AREA CHAT ---
        self.chat_area = scrolledtext.ScrolledText(
            root, height=10, wrap=tk.WORD, bg="#252526", fg="#e0e0e0",
            font=("Segoe UI", 10), state=tk.DISABLED, relief=tk.FLAT, padx=10, pady=10
        )
        self.chat_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.chat_area.tag_config("utente", foreground="#4fc3f7", font=("Segoe UI", 10, "bold"))
        self.chat_area.tag_config("agent", foreground="#81c784", font=("Segoe UI", 10, "bold"))
        self.chat_area.tag_config("locale", foreground="#ffb74d", font=("Segoe UI", 10, "bold"))

        self.aggiungi_testo("Agent", "Pronto. Telemetria live attiva: CPU (Temp + W), RAM, tutti i dischi, GPU e Rete.\n")

        self.ram_info_hw = {"banchi": [], "frequenza_mhz": 0, "tipo": "RAM", "modalita_canale": "", "totale_gb": 0}
        self.dischi_info_hw = {}
        self._telemetry_interval = config.TELEMETRY_INTERVAL_NORMAL
        self._telemetry_wake = threading.Event()
        self._window_minimized = False
        self._in_gaming_mode = False
        self._psu_peak_w = 0.0
        self.tray: WindowsTrayIcon | None = None

        self.root.bind("<Unmap>", self._on_window_state_change)
        self.root.bind("<Map>", self._on_window_state_change)
        self.root.protocol("WM_DELETE_WINDOW", self._su_chiusura_finestra)
        self.root.bind("<Destroy>", self._on_root_destroy)

        if enable_tray and sys.platform == "win32":
            self.tray = WindowsTrayIcon(
                tooltip="PC Agent AI — Windows Monitor & Optimizer",
                icon_path=os.path.join(config.BASE_DIR, "doc", "assets", "icon.ico"),
                on_show=lambda: self.root.after(0, self.mostra_da_tray),
                on_gaming=lambda: threading.Thread(target=self.azione_gaming_locale, daemon=True).start(),
                on_balance=lambda: threading.Thread(target=self.azione_bilanciato_locale, daemon=True).start(),
                on_exit=lambda: self.root.after(0, self.esci_applicazione),
            )
            self.tray.start()

        avvia_min = bool(config.START_MINIMIZED) if start_minimized is None else bool(start_minimized)
        if avvia_min:
            self.nascondi_in_tray()

        psutil.cpu_percent(interval=None)
        threading.Thread(target=self._carica_info_hw, daemon=True).start()
        threading.Thread(target=self._loop_telemetria, daemon=True).start()

    def nascondi_in_tray(self):
        """Nasconde la finestra principale riducendola nella System Tray e comprime la RAM di PC Agent AI."""
        self._window_minimized = True
        try:
            self.root.withdraw()
        except Exception:
            pass
        tools.riduci_working_set_corrente()

    def mostra_da_tray(self):
        """Ripristina la finestra principale dalla System Tray e riattiva subito la telemetria live."""
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass
        self._window_minimized = False
        self._telemetry_wake.set()

    def _su_chiusura_finestra(self):
        """Alla pressione di X riduce nella System Tray se attiva; altrimenti chiude l'app."""
        if self.tray and self.tray.active:
            self.nascondi_in_tray()
        else:
            self.esci_applicazione()

    def _on_root_destroy(self, event=None):
        if event is None or event.widget is self.root:
            if self.tray:
                self.tray.stop()

    def riavvia_come_admin(self) -> bool:
        """Riavvia PC Agent AI con privilegi di Amministratore (1 solo prompt UAC per tutta la sessione)."""
        try:
            ret = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, "-m modules.agent_win11", config.BASE_DIR, 1
            )
        except Exception as exc:
            self.aggiungi_testo("Sistema", f"Impossibile avviare come Amministratore: {exc}\n")
            return False
        if ret > 32:
            if self.tray:
                self.tray.stop()
            try:
                self.root.destroy()
            except Exception:
                pass
            return True
        self.aggiungi_testo("Sistema", "Riavvio come Amministratore annullato nella finestra UAC.\n")
        return False

    def esci_applicazione(self):
        """Chiude definitivamente PC Agent AI, l'icona nella System Tray e LibreHardwareMonitor."""
        if self.tray:
            self.tray.stop()
        try:
            installer.chiudi_libre_hardware_monitor(silenzioso=False)
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_window_state_change(self, _event=None):
        """Sospende il polling telemetria quando la finestra è minimizzata o in tray e lo riattiva subito al ripristino."""
        try:
            minimized = self.root.state() in ("iconic", "withdrawn")
        except Exception:
            minimized = False
        if minimized != self._window_minimized:
            self._window_minimized = minimized
            if minimized:
                tools.riduci_working_set_corrente()
            else:
                self._telemetry_wake.set()

    def _carica_info_hw(self):
        is_admin = tools.e_amministratore()

        def _formatta_banchi(ram_dict: dict) -> str:
            banchi = ram_dict.get("banchi", []) if isinstance(ram_dict, dict) else []
            if not banchi:
                return "Banchi RAM: N/D"
            voci = []
            for b in banchi:
                part = f" ({b['part_number']})" if b.get("part_number") else ""
                voci.append(f"{b['slot_breve']}: {b['gb']}GB {b['frequenza_mhz']}MHz {b['voltaggio']}{part}")
            righe = ["  |  ".join(voci[i:i + 2]) for i in range(0, len(voci), 2)]
            return "\n".join(righe)

        if getattr(tools.info_banchi_ram, "__module__", "") == "modules.tools":
            cached_ram = tools.carica_hw_cache().get("ram_info")
            if isinstance(cached_ram, dict) and cached_ram.get("banchi"):
                self.ram_info_hw = cached_ram
                txt_cached = _formatta_banchi(cached_ram)
                self.root.after(0, lambda t=txt_cached: self.lbl_ram_banchi.config(text=t))

        def _task_ram():
            return tools.info_banchi_ram()

        def _task_lhm():
            msgs: list[str] = []
            woke = False
            tasks_da_bonificare: list[str] = []
            if is_admin:
                _ok_bon, msg_bon = installer.bonifica_task_lhm(config.BASE_DIR)
                if msg_bon:
                    msgs.append(f"{msg_bon}\n")
            else:
                tasks_da_bonificare = installer.ha_task_lhm_da_bonificare()
            lhm_sec = tools.stato_sicurezza_lhm()
            if not lhm_sec["attivo"] and not installer._lhm_processo_attivo():
                ok_lhm, _ = installer.avvia_libre_hardware_monitor(config.BASE_DIR, silenzioso=True)
                if not ok_lhm and not installer._trova_task_avvio_lhm_esistente():
                    exe_lhm = installer.trova_libre_hardware_monitor(config.BASE_DIR)
                    if exe_lhm and os.path.isfile(exe_lhm):
                        ok_lhm, _ = installer.registra_avvio_automatico_lhm(exe_lhm, avvia_subito=True)
                if ok_lhm:
                    lhm_sensors.segnala_lhm_avviato(8.0)
                    woke = True
            elif not lhm_sec["sicuro"]:
                msgs.append(
                    "Avviso sicurezza: LibreHardwareMonitor (porta 8085) è esposto sulla LAN. "
                    "Clicca il badge 'LHM Lock' nella barra superiore per proteggerlo via Windows Firewall.\n"
                )
            return msgs, woke, tasks_da_bonificare

        def _task_gaming_bar():
            return tools.stato_ottimizzazioni_gaming()

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            fut_lhm = pool.submit(_task_lhm)
            fut_ram = pool.submit(_task_ram)
            fut_bar = pool.submit(_task_gaming_bar)

            info = tools.info_versioni_sistema()
            priv = "Admin (Zero UAC)" if is_admin else "Utente Standard"
            testo_footer = f"OS: {info['windows']}   |   Driver Grafico NVIDIA: {info['driver_gpu']}   |   {priv}"
            self.root.after(0, lambda: self.lbl_footer.config(text=testo_footer))

            gpu_info = tools.monitora_gpu()
            self.agent = GeminiAgent(
                confirm_callback=self._chiedi_conferma_utente,
                hw_info={
                    "windows": info.get("windows"),
                    "cpu": tools.info_cpu_nome(),
                    "gpu": gpu_info.get("gpu") if isinstance(gpu_info, dict) else None,
                },
                lazy=True,
            )
            if self.agent.errore_init:
                err = self.agent.errore_init
                self.root.after(0, self.aggiungi_testo, "Sistema", f"Avviso Agent AI offline ({err}). La telemetria locale resta attiva.\n")

            piano = tools.piano_energetico_attivo()
            if piano["modalita"] == "bilanciato":
                self.root.after(0, self._imposta_stato_modalita, "bilanciato")

            ram_hw = fut_ram.result()
            lhm_msgs, woke, tasks_da_bonificare = fut_lhm.result()
            stato_g = fut_bar.result()

        self.ram_info_hw = ram_hw
        testo_banchi = _formatta_banchi(ram_hw)
        self.root.after(0, lambda: self.lbl_ram_banchi.config(text=testo_banchi))
        for m in lhm_msgs:
            self.root.after(0, self.aggiungi_testo, "Sistema", m)
        if woke:
            self._telemetry_wake.set()
        self.root.after(0, self._aggiorna_stato_gaming_ui, stato_g["testo_barra"], stato_g["colore"], stato_g.get("badges"))

        if tasks_da_bonificare:
            elenco = ", ".join(tasks_da_bonificare)
            if self._chiedi_conferma_utente(
                "Rimozione avvio automatico LHM",
                "Sono state rilevate attività pianificate che avviano LibreHardwareMonitor "
                f"con Windows ({elenco}), causando 2 istanze aperte.\n\n"
                "Vuoi rimuoverle ora (basta 1 sola conferma UAC)?",
            ):
                _ok_bon, msg_bon = installer.bonifica_task_lhm(config.BASE_DIR, consenti_uac=True)
                if msg_bon:
                    self.root.after(0, self.aggiungi_testo, "Sistema", f"{msg_bon}\n")
                    self._telemetry_wake.set()

    def _aggiorna_barra_gaming_async(self):
        """Aggiorna la griglia di stato Gaming (FPS Cap, Timer, Standby, Servizi, HAGS, DLDSR, PhysX, VBS) in modo non bloccante."""
        stato_g = tools.stato_ottimizzazioni_gaming()
        self.root.after(0, self._aggiorna_stato_gaming_ui, stato_g["testo_barra"], stato_g["colore"], stato_g.get("badges"))

    def _aggiorna_stato_gaming_ui(self, testo: str, colore: str, badges: list | None = None):
        if badges:
            if self.lbl_gaming_status is not None:
                self.lbl_gaming_status.grid_remove()
            for idx, b in enumerate(badges):
                bid = b["id"]
                r, c = divmod(idx, 3)
                bg_col = b.get("bg", "#202020")
                fg_col = b.get("fg", colore)
                attivo = bool(b.get("attivo", bg_col == "#1a2b1d"))
                tooltip = b.get("tooltip") or tools.GAMING_BADGE_TOOLTIPS.get(bid, "")
                self.gaming_badge_meta[bid] = {
                    "bg": bg_col, "fg": fg_col, "attivo": attivo, "tooltip": tooltip
                }
                lbl = self.gaming_badges.get(bid)
                if lbl is None:
                    lbl = tk.Label(
                        self.gaming_grid_frame,
                        text=b["testo"], bg=bg_col, fg=fg_col,
                        font=("Consolas", 9, "bold"), padx=8, pady=3, anchor="w",
                        bd=1, relief=tk.SOLID, cursor="hand2",
                    )
                    lbl.grid(row=r, column=c, sticky="ew", padx=3, pady=2)
                    lbl.bind("<Enter>", lambda _e, b_id=bid, w=lbl: self._on_gaming_badge_enter(b_id, w))
                    lbl.bind("<Leave>", lambda _e, b_id=bid, w=lbl: self._on_gaming_badge_leave(b_id, w))
                    lbl.bind("<Button-1>", lambda _e, b_id=bid: self._on_gaming_badge_click(b_id))
                    self.gaming_badges[bid] = lbl
                else:
                    lbl.config(text=b["testo"], bg=bg_col, fg=fg_col)
        else:
            if self.lbl_gaming_status is not None:
                self.lbl_gaming_status.grid(row=0, column=0, sticky="w", padx=4)
                self.lbl_gaming_status.config(text=testo, fg=colore)

    def _on_gaming_badge_enter(self, bid: str, widget: tk.Widget):
        meta = self.gaming_badge_meta.get(bid, {})
        hover_bg = "#243d28" if meta.get("attivo") else "#2f2f32"
        try:
            widget.config(bg=hover_bg)
        except Exception:
            pass
        self._mostra_tooltip_badge(bid, widget)

    def _on_gaming_badge_leave(self, bid: str, widget: tk.Widget):
        meta = self.gaming_badge_meta.get(bid, {})
        try:
            widget.config(bg=meta.get("bg", "#202020"))
        except Exception:
            pass
        self._nascondi_tooltip_badge()

    def _mostra_tooltip_badge(self, bid: str, widget: tk.Widget):
        self._nascondi_tooltip_badge()
        testo = self.gaming_badge_meta.get(bid, {}).get("tooltip") or tools.GAMING_BADGE_TOOLTIPS.get(bid, "")
        if not testo:
            return
        try:
            tip = tk.Toplevel(self.root)
            tip.wm_overrideredirect(True)
            tip.configure(bg="#555555")
            lbl = tk.Label(
                tip, text=testo, bg="#252526", fg="#f0f0f0",
                font=("Segoe UI", 9), justify=tk.LEFT, wraplength=330,
                padx=8, pady=6,
            )
            lbl.pack(padx=1, pady=1)
            tip.update_idletasks()
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            screen_w = self.root.winfo_screenwidth()
            tip_w = tip.winfo_reqwidth()
            if x + tip_w > screen_w - 12:
                x = max(8, screen_w - tip_w - 12)
            tip.wm_geometry(f"+{x}+{y}")
            self._badge_tooltip_win = tip
        except Exception:
            self._badge_tooltip_win = None

    def _nascondi_tooltip_badge(self):
        tip = self._badge_tooltip_win
        self._badge_tooltip_win = None
        if tip is not None:
            try:
                tip.destroy()
            except Exception:
                pass

    def _on_gaming_badge_click(self, bid: str):
        self._nascondi_tooltip_badge()
        threading.Thread(target=self._toggle_gaming_badge, args=(bid,), daemon=True).start()

    def _toggle_gaming_badge(self, bid: str):
        """Attiva o disattiva la singola ottimizzazione cliccata sulla barra Gaming."""
        is_admin = tools.e_amministratore()
        uac_refresh = False
        msg = ""

        if bid == "fps":
            ok_frl, frl_val = tools._nvapi_drs_frl_fps("get")
            if ok_frl and isinstance(frl_val, int) and frl_val > 0:
                res = tools.disattiva_fps_cap_gaming()
                msg = res.get("messaggio", "")
            else:
                res = tools.applica_fps_cap_gaming()
                msg = res.get("messaggio") or "Impossibile attivare il Limite FPS NVIDIA (NVAPI non disponibile)."

        elif bid == "nv_tuning":
            st_nv = tools.stato_tuning_nvidia_gaming()
            if st_nv.get("attivo"):
                res = tools.disattiva_tuning_nvidia_gaming()
                msg = res.get("messaggio", "")
            else:
                res = tools.applica_tuning_nvidia_gaming()
                msg = res.get("messaggio") or "Impossibile attivare il Tuning NVIDIA (NVAPI non disponibile)."

        elif bid == "timer":
            if tools._TIMER_RES_ACTIVE:
                res = tools.imposta_timer_resolution_gaming(False)
                msg = (res.get("messaggio") or "Timer Resolution ripristinata ○.").strip()
            else:
                res = tools.imposta_timer_resolution_gaming(True)
                msg = (res.get("messaggio") or "Impossibile modificare la Timer Resolution.").strip()

        elif bid == "standby":
            if tools.e_amministratore():
                res = tools.pulisci_standby_list_ram(consenti_uac=False)
                msg = res.get("messaggio", "")
            elif self._chiedi_conferma_utente(
                "Vuoi svuotare ora la Standby List RAM (stile ISLC) per liberare cache memoria?\n\n"
                "Richiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                res = tools.pulisci_standby_list_ram(consenti_uac=True)
                msg = res.get("messaggio", "")
                uac_refresh = True
            else:
                msg = "Pulizia Standby List RAM annullata dall'utente."

        elif bid == "svc":
            stato_g = tools.stato_ottimizzazioni_gaming()
            in_pausa = stato_g.get("servizi_in_pausa", [])
            attivi = stato_g.get("servizi_attivi", [])
            if attivi:
                if is_admin or self._chiedi_conferma_utente(
                    f"Vuoi mettere in pausa i servizi background Windows ({', '.join(attivi)}) "
                    "per ridurre picchi disco e CPU?\n\nRichiederà conferma UAC (User Account Control / permessi Admin)."
                ):
                    msg = tools.pausa_servizi_gaming(attivi)
                    uac_refresh = not is_admin
                else:
                    msg = "Pausa servizi background annullata dall'utente."
            elif in_pausa:
                if is_admin or self._chiedi_conferma_utente(
                    f"Vuoi riavviare i servizi background Windows in pausa ({', '.join(in_pausa)})?\n\n"
                    "Richiederà conferma UAC (User Account Control / permessi Admin)."
                ):
                    msg = tools.riavvia_servizi_gaming(in_pausa)
                    uac_refresh = not is_admin
                else:
                    msg = "Riavvio servizi background annullato dall'utente."
            else:
                msg = "Nessun servizio background gestibile rilevato."

        elif bid == "hags":
            hags_on = tools._leggi_hags_attivo()
            if hags_on is True:
                prompt_hags_off = (
                    "HAGS (Hardware-Accelerated GPU Scheduling) è attualmente ON.\n\n"
                    "Vuoi disattivarlo? Richiederà un riavvio del PC."
                    if is_admin
                    else "HAGS (Hardware-Accelerated GPU Scheduling) è attualmente ON.\n\n"
                    "Vuoi disattivarlo? Richiederà conferma UAC (User Account Control) e un riavvio del PC."
                )
                if self._chiedi_conferma_utente(prompt_hags_off):
                    msg = tools.disabilita_hags()
                    uac_refresh = not is_admin
                else:
                    msg = "Disattivazione HAGS annullata dall'utente."
            else:
                prompt_hags_on = (
                    "HAGS (Hardware-Accelerated GPU Scheduling) è attualmente OFF.\n\n"
                    "Vuoi attivarlo? Richiederà un riavvio del PC."
                    if is_admin
                    else "HAGS (Hardware-Accelerated GPU Scheduling) è attualmente OFF.\n\n"
                    "Vuoi attivarlo? Richiederà conferma UAC (User Account Control) e un riavvio del PC."
                )
                if self._chiedi_conferma_utente(prompt_hags_on):
                    msg = tools.abilita_hags()
                    uac_refresh = not is_admin
                else:
                    msg = "Attivazione HAGS annullata dall'utente."

        elif bid == "dldsr":
            if tools.apri_pannello_nvidia():
                msg = (
                    "Pannello di Controllo NVIDIA aperto: vai su 'Gestisci impostazioni 3D' > 'Fattori DSR' "
                    "per attivare o disattivare DLDSR (1.78x DL / 2.25x DL)."
                )
            else:
                msg = "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Gestisci impostazioni 3D' > 'Fattori DSR'."

        elif bid == "physx":
            if tools.apri_pannello_nvidia():
                msg = (
                    "Pannello di Controllo NVIDIA aperto: vai su 'Configura Surround, PhysX' "
                    "per impostare la GPU NVIDIA dedicata o tornare su 'Selezione automatica'."
                )
            else:
                msg = "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Configura Surround, PhysX'."

        elif bid == "vbs":
            if tools.apri_isolamento_core_windows():
                msg = (
                    "Sicurezza di Windows > Isolamento core aperto: attiva o disattiva 'Integrità della memoria' "
                    "(richiede riavvio del PC)."
                )
            else:
                msg = "Impossibile aprire automaticamente Isolamento core: vai in Sicurezza di Windows > Sicurezza dispositivi > Isolamento core."

        elif bid == "lhm":
            lhm_sec = tools.stato_sicurezza_lhm()
            if lhm_sec.get("protetto_firewall"):
                if is_admin or self._chiedi_conferma_utente(
                    "La porta 8085 di LibreHardwareMonitor è attualmente bloccata dalla LAN via Windows Firewall.\n\n"
                    "Vuoi rimuovere la regola Firewall? Richiederà conferma UAC (User Account Control / permessi Admin)."
                ):
                    msg = tools.sblocca_lhm_da_lan()
                    uac_refresh = not is_admin
                else:
                    msg = "Rimozione regola Firewall LHM annullata dall'utente."
            else:
                if is_admin or self._chiedi_conferma_utente(
                    "Creare una regola Windows Firewall (richiederà UAC — User Account Control) per bloccare l'accesso esterno (LAN) "
                    "alla porta 8085 di LibreHardwareMonitor?\n\nPC Agent AI continuerà a funzionare normalmente su localhost."
                ):
                    msg = tools.blocca_lhm_da_lan()
                    uac_refresh = not is_admin
                else:
                    msg = "Creazione regola Firewall LHM annullata dall'utente."

        elif bid == "net":
            st_net = tools.stato_ottimizzazione_rete()
            if st_net.get("attivo"):
                if is_admin or self._chiedi_conferma_utente(
                    "Net Tuning (No Network Throttling + Nagle OFF + NIC Power Saving OFF) è attivo.\n\n"
                    "Vuoi ripristinare le impostazioni di rete Windows predefinite? "
                    "Richiederà conferma UAC (User Account Control / permessi Admin)."
                ):
                    msg = tools.ripristina_ottimizzazione_rete()
                    uac_refresh = not is_admin
                else:
                    msg = "Ripristino Net Tuning annullato dall'utente."
            else:
                if is_admin or self._chiedi_conferma_utente(
                    "Vuoi attivare Net Tuning per stabilizzare il ping ed eliminare il Network Throttling?\n\n"
                    "- NetworkThrottlingIndex = OFF (0xFFFFFFFF)\n"
                    "- SystemResponsiveness = 0\n"
                    "- Algoritmo di Nagle OFF (TCPNoDelay + TcpAckFrequency)\n"
                    "- Risparmio energetico / EEE scheda di rete OFF\n\n"
                    "Richiederà 1 conferma UAC (User Account Control) ed è completamente reversibile."
                ):
                    msg = tools.attiva_ottimizzazione_rete()
                    uac_refresh = not is_admin
                else:
                    msg = "Attivazione Net Tuning annullata dall'utente."

        elif bid == "win_gaming":
            st_wg = tools.stato_win_gaming_tuning()
            msi_txt = st_wg.get("msi_riepilogo") or "N/D"
            mpo_txt = "OFF (disabilitato)" if st_wg.get("mpo_disabilitato") else "ON (default Windows)"
            if st_wg.get("attivo"):
                if is_admin or self._chiedi_conferma_utente(
                    f"Win Gaming Tuning è attivo (MMCSS Tasks\\Games + CPU Core Parking OFF + GameDVR OFF).\n"
                    f"Stato MPO: {mpo_txt} | {msi_txt}\n\n"
                    "Vuoi ripristinare i valori Windows predefiniti? Richiederà 1 conferma UAC."
                ):
                    msg = tools.ripristina_win_gaming_tuning()
                    uac_refresh = not is_admin
                else:
                    msg = "Ripristino Win Gaming Tuning annullato dall'utente."
            else:
                if is_admin or self._chiedi_conferma_utente(
                    "Vuoi attivare Win Gaming Tuning per ridurre micro-stutter e migliorare gli 1% low?\n\n"
                    "- MMCSS Tasks\\Games: GPU Priority=8, Priority=6, Scheduling/SFIO=High\n"
                    "- CPU Core Parking OFF (CPMINCORES = 100%)\n"
                    "- GameDVR / Xbox Game Bar background capture OFF\n"
                    f"- Stato attuale MPO: {mpo_txt} | {msi_txt}\n\n"
                    "Richiederà 1 conferma UAC ed è completamente reversibile."
                ):
                    msg = tools.attiva_win_gaming_tuning()
                    uac_refresh = not is_admin
                else:
                    msg = "Attivazione Win Gaming Tuning annullata dall'utente."

        if msg:
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{msg}\n")
        self._aggiorna_barra_gaming_async()
        if uac_refresh:
            self.root.after(1500, lambda: threading.Thread(target=self._aggiorna_barra_gaming_async, daemon=True).start())
            self.root.after(4000, lambda: threading.Thread(target=self._aggiorna_barra_gaming_async, daemon=True).start())

    def _chiedi_conferma_utente(self, messaggio: str) -> bool:
        """Mostra un popup nativo sul thread GUI per confermare azioni sensibili richieste dall'AI."""
        if threading.current_thread() is threading.main_thread():
            return messagebox.askyesno("Conferma azione — PC Agent AI", messaggio, parent=self.root)
        risultato = {"ok": False}
        done = threading.Event()

        def _apri_dialog():
            try:
                risultato["ok"] = messagebox.askyesno("Conferma azione — PC Agent AI", messaggio, parent=self.root)
            finally:
                done.set()

        self.root.after(0, _apri_dialog)
        done.wait()
        return risultato["ok"]

    def _imposta_stato_modalita(self, modalita):
        if modalita == "gaming":
            self._in_gaming_mode = True
            self.btn_gaming.config(text="Gaming Mode ●", bg="#2e7d32", activebackground="#388e3c")
            self.btn_bilanciato.config(text="Balance Mode", bg="#2d2d30", activebackground="#3e3e42")
            self._telemetry_interval = config.TELEMETRY_INTERVAL_GAMING
            tools.imposta_priorita_processo_corrente(True)
            self._telemetry_wake.set()
        elif modalita == "bilanciato":
            self._in_gaming_mode = False
            self.btn_gaming.config(text="Gaming Mode", bg="#2d2d30", activebackground="#3e3e42")
            self.btn_bilanciato.config(text="Balance Mode ●", bg="#0277bd", activebackground="#0288d1")
            self._telemetry_interval = config.TELEMETRY_INTERVAL_NORMAL
            tools.imposta_priorita_processo_corrente(False)
            self._telemetry_wake.set()

    def _loop_telemetria(self):
        lettere_correnti = tools.elenca_lettere_dischi()
        mappa_reale = getattr(tools.mappa_info_dischi_fisici, "__module__", "") == "modules.tools"
        if mappa_reale:
            mappa_info = tools.mappa_info_dischi_fisici(lettere=lettere_correnti, usa_cache=True)
            self.dischi_info_hw = dict(mappa_info)

            def _refresh_dischi_bg():
                nuovi_info = tools.mappa_info_dischi_fisici(usa_cache=False)
                if nuovi_info:
                    self.dischi_info_hw = nuovi_info
                    self._telemetry_wake.set()

            threading.Thread(target=_refresh_dischi_bg, daemon=True).start()
        else:
            mappa_info = tools.mappa_info_dischi_fisici()
            self.dischi_info_hw = mappa_info

        mappa_dischi = {k: v["drive"] for k, v in mappa_info.items() if v.get("drive")} or tools.mappa_dischi_fisici()
        prev_io = psutil.disk_io_counters(perdisk=True)
        prev_net = psutil.net_io_counters(pernic=True)
        prev_time = time.time()
        ultimo_ping = "-- ms"
        ultimo_ping_ms: float | None = None
        disk_usage_cache: dict = {}
        salute_dischi_cache: dict = {}
        rete_cache: dict | None = None
        ciclo = 0

        while True:
            self._telemetry_wake.wait(timeout=0 if ciclo == 0 else self._telemetry_interval)
            self._telemetry_wake.clear()
            if self._window_minimized:
                continue
            ciclo += 1
            aggiorna_lenti = (ciclo == 1 or ciclo % 10 == 0)
            try:
                now = time.time()
                dt = max(now - prev_time, 0.1)
                curr_io = psutil.disk_io_counters(perdisk=True)
                curr_net = psutil.net_io_counters(pernic=True)

                if self.dischi_info_hw and self.dischi_info_hw is not mappa_info:
                    mappa_info = self.dischi_info_hw
                    mappa_dischi = {k: v["drive"] for k, v in mappa_info.items() if v.get("drive")} or tools.mappa_dischi_fisici()
                    salute_dischi_cache.clear()

                if aggiorna_lenti:
                    nuove_lettere = tools.elenca_lettere_dischi()
                    if nuove_lettere != lettere_correnti:
                        lettere_correnti = nuove_lettere
                        mappa_info = tools.mappa_info_dischi_fisici()
                        self.dischi_info_hw = mappa_info
                        mappa_dischi = {k: v["drive"] for k, v in mappa_info.items() if v.get("drive")} or tools.mappa_dischi_fisici()
                        disk_usage_cache.clear()
                        salute_dischi_cache.clear()
                    if self._in_gaming_mode and bool(getattr(config, "GAMING_AUTO_GAME_BOOST", True)):
                        res_boost = tools.applica_boost_processi_gioco(True)
                        if res_boost.get("nuovi") and res_boost.get("messaggio"):
                            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_boost['messaggio']}\n")

                cpu = psutil.cpu_percent(interval=None)
                sensori_lhm = tools.leggi_sensori_lhm(includi_dischi=aggiorna_lenti)
                cpu_temp = sensori_lhm["temperatura_c"]
                cpu_temp_num = sensori_lhm.get("temperatura_num")
                if cpu_temp_num is None:
                    cpu_temp_num = _estrai_numero_float(cpu_temp)
                cpu_watt = sensori_lhm["potenza_w"]
                ventole = sensori_lhm["ventole_rpm"]
                ventole_str = f"  |  {' '.join(ventole[:3])}" if ventole else ""
                if aggiorna_lenti or not salute_dischi_cache:
                    salute_dischi_cache = tools.stato_salute_dischi(mappa_info, sensori_lhm.get("dischi_lhm", {}))
                salute_dischi = salute_dischi_cache

                dischi_items = []
                for lettera in lettere_correnti:
                    salute = salute_dischi.get(lettera, {})
                    stato_h = salute.get("stato", "Unknown")
                    temp_str = salute.get("temperatura_c", "N/D")
                    health_tag = salute.get("etichetta_breve", "")
                    base_disk_col = "#ce93d8"
                    try:
                        if aggiorna_lenti or lettera not in disk_usage_cache:
                            disk_usage_cache[lettera] = psutil.disk_usage(f"{lettera}:\\")
                        uso = disk_usage_cache[lettera]
                        liberi = round(uso.free / (1024**3), 0)
                        avviso = " [!]" if uso.percent >= config.DISK_CRIT else ""
                        uso_col = "#ff5252" if uso.percent >= config.DISK_CRIT else ("#ffb74d" if uso.percent >= config.DISK_WARN else base_disk_col)
                        segs = [
                            (f"{lettera}: ", base_disk_col),
                            (f"{uso.percent}%{avviso}", uso_col),
                            (f" ({int(liberi)}GB)", base_disk_col),
                        ]
                        if temp_str and temp_str != "N/D":
                            t_warn = " [!]" if salute.get("temp_alta") else ""
                            t_col = "#ff5252" if salute.get("temp_critica") else ("#ffb74d" if salute.get("temp_alta") else base_disk_col)
                            segs.append((" | ", base_disk_col))
                            segs.append((f"{temp_str}{t_warn}", t_col))
                        if health_tag and health_tag != "Unknown":
                            h_col = "#ff5252" if stato_h == "Bad" else ("#ffb74d" if stato_h == "Caution" else base_disk_col)
                            segs.append((" | ", base_disk_col))
                            segs.append((health_tag, h_col))
                        if uso.percent >= config.DISK_CRIT or stato_h == "Bad" or salute.get("temp_critica"):
                            colore = "#ff5252"
                        elif uso.percent >= config.DISK_WARN or stato_h == "Caution" or salute.get("temp_alta"):
                            colore = "#ffb74d"
                        else:
                            colore = base_disk_col
                    except Exception:
                        segs = [(f"{lettera}: N/D", base_disk_col)]
                        colore = base_disk_col

                    drive_fisico = mappa_dischi.get(lettera)
                    if drive_fisico and drive_fisico in curr_io and drive_fisico in prev_io:
                        r_mb = round((curr_io[drive_fisico].read_bytes - prev_io[drive_fisico].read_bytes) / dt / (1024 * 1024), 1)
                        w_mb = round((curr_io[drive_fisico].write_bytes - prev_io[drive_fisico].write_bytes) / dt / (1024 * 1024), 1)
                        segs.append((f" | R {r_mb}/W {w_mb} MB/s", base_disk_col))
                    dischi_items.append((lettera, segs, colore))

                prev_io, prev_time = curr_io, now

                ram = psutil.virtual_memory()
                ram_used = round(ram.used / (1024**3), 1)
                ram_tot = round(ram.total / (1024**3), 1)

                gpu = tools.monitora_gpu()

                cpu_color = _colore_cpu_telemetria(cpu, cpu_temp_num)
                cpu_load_col = "#ff5252" if cpu >= config.CPU_CRIT else ("#ffb74d" if cpu >= config.CPU_WARN else "#81c784")
                cpu_temp_col = (
                    "#ff5252" if (cpu_temp_num is not None and cpu_temp_num >= config.CPU_CRIT)
                    else ("#ffb74d" if (cpu_temp_num is not None and cpu_temp_num >= config.CPU_WARN) else "#81c784")
                )
                cpu_segs = [
                    (f"CPU: {cpu}%", cpu_load_col),
                    (" | ", "#81c784"),
                    (f"{cpu_temp}", cpu_temp_col),
                    (f" | {cpu_watt}{ventole_str}", "#81c784"),
                ]
                ram_color = "#ff5252" if ram.percent >= config.RAM_CRIT else "#4fc3f7"

                if "errore" in gpu:
                    gpu_color = "#ff5252"
                    gpu_segs = [(f"GPU N/D ({gpu['errore'][:45]})", gpu_color)]
                else:
                    temp_num = gpu["temperatura_num"]
                    gpu_nome = gpu["gpu"].replace("NVIDIA GeForce ", "").strip()
                    gpu_color = "#ff5252" if temp_num >= config.GPU_TEMP_CRIT else ("#ffb74d" if temp_num >= config.GPU_TEMP_WARN else "#81c784")
                    gpu_segs = [
                        (f"{gpu_nome}: {gpu['utilizzo_percent']} | ", "#81c784"),
                        (f"{gpu['temperatura_c']}", gpu_color),
                        (
                            f" | VRAM: {gpu['vram_usata_mb']}/{gpu['vram_totale_mb']} MB | "
                            f"{gpu['consumo_watt']} | Fan: {gpu['ventola_percent']} | {gpu['clock_mhz']}",
                            "#81c784",
                        ),
                    ]

                if aggiorna_lenti or rete_cache is None or rete_cache.get("nome") == "Offline":
                    rete_cache = tools.info_rete_attiva()
                rete = rete_cache
                nome_nic = rete["nome"]
                if nome_nic == "Offline":
                    net_color = "#ff5252"
                    net_segs = [("Rete: Offline", net_color)]
                else:
                    if ciclo == 1 or ciclo % 3 == 0:
                        ping_res = tools.misura_ping()
                        ultimo_ping = ping_res["stato"]
                        ultimo_ping_ms = ping_res.get("ms")
                        if ultimo_ping_ms is None:
                            ultimo_ping_ms = _estrai_numero_float(ultimo_ping)
                    if nome_nic in curr_net and nome_nic in prev_net:
                        dl_bs = (curr_net[nome_nic].bytes_recv - prev_net[nome_nic].bytes_recv) / dt
                        ul_bs = (curr_net[nome_nic].bytes_sent - prev_net[nome_nic].bytes_sent) / dt
                    else:
                        dl_bs = 0.0
                        ul_bs = 0.0
                    link_str = f" {rete['link_mbps']} Mbps" if rete["link_mbps"] else ""
                    dl_str = tools.formatta_velocita_rete(dl_bs)
                    ul_str = tools.formatta_velocita_rete(ul_bs)
                    net_color = _colore_ping_telemetria(ultimo_ping_ms, ultimo_ping)
                    net_segs = [
                        (f"Rete ({nome_nic}{link_str} | {rete['ip']}): ↓ {dl_str} | ↑ {ul_str} | ", "#4db6ac"),
                        (f"Ping: {ultimo_ping}", net_color),
                    ]
                prev_net = curr_net

                ram_extra = ""
                if self.ram_info_hw.get("frequenza_mhz"):
                    ram_extra = f" | {self.ram_info_hw['tipo']} {self.ram_info_hw['frequenza_mhz']} MHz ({self.ram_info_hw['modalita_canale']})"

                cpu_watt_num = _estrai_numero_float(cpu_watt)
                gpu_watt_num = (
                    _estrai_numero_float(gpu.get("consumo_watt"))
                    if isinstance(gpu, dict) and "errore" not in gpu
                    else None
                )
                psu_info = tools.stima_consumo_psu(
                    cpu_watt=cpu_watt_num,
                    gpu_watt=gpu_watt_num,
                    ram_info=self.ram_info_hw,
                    dischi_info=mappa_info,
                    num_ventole=len(ventole),
                    picco_precedente_w=self._psu_peak_w,
                )
                self._psu_peak_w = psu_info["picco_w"]
                cpu_s = f"{round(psu_info['cpu_w'])}W" if psu_info["cpu_w"] is not None else "--"
                gpu_s = f"{round(psu_info['gpu_w'])}W" if psu_info["gpu_w"] is not None else "--"
                picco_pct = psu_info["picco_pct"]
                picco_col = "#ff5252" if picco_pct >= 90.0 else ("#ffb74d" if picco_pct >= 75.0 else "#ffd54f")
                psu_segs = [
                    ("PSU: ", "#ffd54f"),
                    (f"~{round(psu_info['totale_w'])} W / {psu_info['psu_wattage']} W ({round(psu_info['carico_pct'])}% {psu_info['stato']})", psu_info["colore"]),
                    (f" | CPU {cpu_s} + GPU {gpu_s} + Sys {round(psu_info['sys_w'])}W | ", "#ffd54f"),
                    (f"Picco: {round(psu_info['picco_w'])} W", picco_col),
                ]

                self.root.after(
                    0, self._aggiorna_barra,
                    cpu_segs, cpu_color,
                    f"RAM: {ram_used}/{ram_tot} GB ({ram.percent}%){ram_extra}", ram_color,
                    dischi_items,
                    gpu_segs, gpu_color,
                    net_segs, net_color,
                    psu_segs, psu_info["colore"],
                )
                if ciclo == 1 or ciclo % 5 == 0:
                    stato_g = tools.stato_ottimizzazioni_gaming(usa_cache=True)
                    self.root.after(0, self._aggiorna_stato_gaming_ui, stato_g["testo_barra"], stato_g["colore"], stato_g.get("badges"))
            except Exception:
                pass

    def _aggiorna_barra(
        self, cpu_txt, cpu_col, ram_txt, ram_col, dischi_items,
        gpu_txt, gpu_col, net_txt, net_col, psu_txt=None, psu_col=None,
    ):
        if isinstance(cpu_txt, list):
            self.lbl_cpu.set_segments(cpu_txt, summary_fg=cpu_col)
        else:
            self.lbl_cpu.config(text=cpu_txt, fg=cpu_col)
        self.lbl_ram.config(text=ram_txt, fg=ram_col)
        self._aggiorna_dischi_ui(dischi_items)
        if isinstance(gpu_txt, list):
            self.lbl_gpu.set_segments(gpu_txt, summary_fg=gpu_col)
        else:
            self.lbl_gpu.config(text=gpu_txt, fg=gpu_col)
        if isinstance(net_txt, list):
            self.lbl_net.set_segments(net_txt, summary_fg=net_col)
        else:
            self.lbl_net.config(text=net_txt, fg=net_col)
        if psu_txt is not None:
            if isinstance(psu_txt, list):
                self.lbl_psu.set_segments(psu_txt, summary_fg=psu_col or "#ffd54f")
            else:
                self.lbl_psu.config(text=psu_txt, fg=psu_col or "#ffd54f")

    def _aggiorna_dischi_ui(self, dischi_items):
        if self.lbl_disk_placeholder is not None:
            self.lbl_disk_placeholder.destroy()
            self.lbl_disk_placeholder = None

        lettere_nuove = [item[0] for item in dischi_items]
        if lettere_nuove != list(self.disk_labels.keys()):
            for lbl in self.disk_labels.values():
                lbl.destroy()
            self.disk_labels = {}
            for idx, (lettera, contenuto, colore) in enumerate(dischi_items):
                r, c = divmod(idx, 2)
                lbl = _RichTelemetryRow(
                    self.disk_frame, text="", bg="#141414", fg=colore,
                    font=("Consolas", 10, "bold")
                )
                if isinstance(contenuto, list):
                    lbl.set_segments(contenuto, summary_fg=colore)
                else:
                    lbl.config(text=contenuto, fg=colore)
                lbl.grid(row=r, column=c, sticky="w", padx=(4, 24))
                self.disk_labels[lettera] = lbl
        else:
            for lettera, contenuto, colore in dischi_items:
                if isinstance(contenuto, list):
                    self.disk_labels[lettera].set_segments(contenuto, summary_fg=colore)
                else:
                    self.disk_labels[lettera].config(text=contenuto, fg=colore)

    def _tronca_righe_chat(self):
        """Mantiene entro config.CHAT_MAX_LINES le righe della console per evitare crescita RAM nelle sessioni lunghe."""
        try:
            tot_righe = int(self.chat_area.index("end-1c").split(".")[0])
            limite = getattr(config, "CHAT_MAX_LINES", 500)
            if tot_righe > limite:
                self.chat_area.delete("1.0", f"{tot_righe - limite + 1}.0")
        except Exception:
            pass

    def aggiungi_testo(self, mittente, testo):
        self.chat_area.config(state=tk.NORMAL)
        tag = "utente" if mittente == "Tu" else ("locale" if mittente == "Sistema" else "agent")
        self.chat_area.insert(tk.END, f"{mittente}: ", tag)
        self.chat_area.insert(tk.END, f"{testo}\n")
        self._tronca_righe_chat()
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def pulisci_console(self):
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.delete("1.0", tk.END)
        self.chat_area.config(state=tk.DISABLED)

    # --- AZIONI LOCALI ---

    def azione_stato_locale(self):
        sys_info = tools.analizza_sistema(limite=10)
        righe = [
            f"Stato istantaneo — CPU: {sys_info.get('cpu_percent', 0)}% | "
            f"RAM: {sys_info.get('ram_usata_gb', 0)}/{sys_info.get('ram_totale_gb', 0)} GB ({sys_info.get('ram_percent', 0)}%)",
            f"Top {len(sys_info['top_processi_cpu'])} processi CPU (con processo padre):"
        ]
        for p in sys_info['top_processi_cpu']:
            padre = f"  ← {p['parent']}" if p.get('parent') else ""
            ram_s = f" | {p['ram_mb']} MB" if 'ram_mb' in p else ""
            righe.append(f"  - {p['name']} (PID {p['pid']}): {p['cpu_percent']}%{ram_s}{padre}")

        righe.append(f"Top {len(sys_info['top_processi_ram'])} processi RAM (con processo padre):")
        for p in sys_info['top_processi_ram']:
            padre = f"  ← {p['parent']}" if p.get('parent') else ""
            cpu_s = f" | CPU {p['cpu_percent']}%" if 'cpu_percent' in p else ""
            righe.append(f"  - {p['name']} (PID {p['pid']}): {p['ram_mb']} MB{cpu_s}{padre}")

        if sys_info.get('top_app_ram'):
            righe.append("Totale aggregato per applicazione (Top 5 RAM):")
            for a in sys_info['top_app_ram']:
                righe.append(f"  - {a['name']} ({a['istanze']} proc.): {a['ram_mb']} MB | CPU {a['cpu_percent']}%")

        righe.append("")
        self.root.after(0, self.aggiungi_testo, "Sistema", "\n".join(righe))

    def azione_dischi_locale(self):
        dischi = tools.monitora_archiviazione()
        salute_map = tools.stato_salute_dischi(self.dischi_info_hw or None)
        righe = ["Stato partizioni, salute S.M.A.R.T. e temperature:"]
        for d in dischi:
            lettera = str(d["unita"])[0].upper() if d.get("unita") else ""
            s = salute_map.get(lettera, {})
            avviso = "  [SPAZIO CRITICO]" if d['percent'] >= config.DISK_CRIT else ""
            mod_str = f" [{s['modello']} | {s['tipo']} {s['bus']}]" if s.get("modello") else ""
            righe.append(
                f"  - {d['unita']}{mod_str}  Usati: {d['usati_gb']}/{d['totali_gb']} GB ({d['percent']}%) | Liberi: {d['liberi_gb']} GB{avviso}"
            )
            if s:
                dettagli = [f"Salute: {s.get('etichetta', 'N/D')}", f"Temp: {s.get('temperatura_c', 'N/D')}"]
                if s.get("power_on_hours") is not None:
                    dettagli.append(f"Ore: {s['power_on_hours']} h")
                if s.get("data_written_gb") is not None:
                    gb_w = s["data_written_gb"]
                    dettagli.append(f"Scritture: {gb_w / 1024:.1f} TB" if gb_w >= 1024 else f"Scritture: {gb_w:.0f} GB")
                righe.append("    " + " | ".join(dettagli))
        analisi_c = tools.analizza_spazio_disco("C:")
        if analisi_c["cartelle_analizzate"]:
            righe.append("Principali cartelle/cache su C::")
            for c in analisi_c["cartelle_analizzate"]:
                righe.append(f"  - {c['cartella']}: {c['mb']} MB ({c['percorso']})")
        cache_c = tools.analizza_cache_pulibili_c()
        if cache_c.get("cartelle"):
            righe.append(f"Cache pulibili in sicurezza su C: (totale ~{cache_c['totale_mb']} MB):")
            for item in cache_c["cartelle"]:
                if item["mb"] > 0:
                    righe.append(f"  - {item['nome']}: {item['mb']} MB ({item['percorso']})")
        righe.append("")
        self.root.after(0, self.aggiungi_testo, "Sistema", "\n".join(righe))

        c_pct = next((d["percent"] for d in dischi if str(d.get("unita", "")).upper().startswith("C")), 0)
        if cache_c.get("totale_mb", 0) >= 50 or (c_pct >= config.DISK_WARN and cache_c.get("totale_mb", 0) >= 10):
            if self._chiedi_conferma_utente(
                f"Rilevate cache pulibili in sicurezza su C: per ~{cache_c['totale_mb']} MB "
                "(DirectX Shader Cache, NVIDIA DX/GLCache, Temp).\n\n"
                "Vuoi eseguire ora la pulizia mirata (elimina solo file non in uso)?"
            ):
                res_clean = tools.pulisci_cache_mirata_c()
                self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_clean['messaggio']}\n")

    def azione_gaming_locale(self):
        res_perf = tools.attiva_modalita_prestazioni()
        res_temp = tools.pulisci_file_temporanei()
        res_ws = tools.riduci_working_set_background()
        checkup = tools.diagnostica_pre_partita(self.ram_info_hw, self.dischi_info_hw or None)
        self.root.after(0, self._imposta_stato_modalita, "gaming")
        ws_msg = f"\n{res_ws['messaggio']}" if isinstance(res_ws, dict) and res_ws.get("messaggio") else ""
        self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_perf}\n{res_temp}{ws_msg}\n{checkup['testo']}\n")

        is_admin = tools.e_amministratore()
        inc_svc = bool(getattr(config, "GAMING_INCLUDE_SERVICES", True))
        inc_net = bool(getattr(config, "GAMING_INCLUDE_NET_TUNING", True))
        inc_wg = bool(getattr(config, "GAMING_INCLUDE_WIN_TUNING", True))
        inc_def = bool(getattr(config, "GAMING_INCLUDE_DEFENDER_CAP", False))

        servizi_da_pausare: list[str] = []
        vuole_hags = False
        vuole_standby_uac = False
        vuole_net_tuning = False
        vuole_win_tuning = False
        vuole_defender_cap = False

        if inc_svc:
            attivi = tools.servizi_gaming_attivi()
            hdd_list = checkup.get("hdd_rilevati") or []
            hdd_note = (
                f"Rilevato disco meccanico HDD ({', '.join(f'{l}:' for l in hdd_list)}) con Windows Search attivo: "
                "arrestare WSearch riduce drasticamente i picchi di disco e CPU.\n\n"
                if (hdd_list and "WSearch" in attivi) else ""
            )
            if not attivi:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    f"Servizi background ({', '.join(config.GAMING_PAUSABLE_SERVICES)}): già tutti in pausa ●.\n"
                )
            elif is_admin:
                servizi_da_pausare = list(attivi)
            elif self._chiedi_conferma_utente(
                f"{hdd_note}Vuoi mettere in pausa temporaneamente i servizi background di Windows ({', '.join(attivi)}) "
                "per ridurre picchi disco e micro-stutter?\n\nRichiederà conferma UAC (User Account Control / permessi Admin) e verranno riavviati su 'Balance'."
            ):
                servizi_da_pausare = list(attivi)
            else:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    f"Servizi background lasciati attivi su scelta utente ({', '.join(attivi)}) ○.\n"
                )

        hags_stato = tools._leggi_hags_attivo()
        if hags_stato is False:
            prompt_hags = (
                "HAGS (Pianificazione GPU con accelerazione hardware) è attualmente spento.\n\n"
                "Vuoi abilitarlo automaticamente ora (richiederà un riavvio del PC)?"
                if is_admin
                else "HAGS (Pianificazione GPU con accelerazione hardware) è attualmente spento.\n\n"
                "Vuoi abilitarlo automaticamente ora (richiederà conferma UAC — User Account Control — e un riavvio del PC)?"
            )
            if self._chiedi_conferma_utente(prompt_hags):
                vuole_hags = True
            else:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    "HAGS lasciato disattivo su scelta utente ○.\n"
                )

        dldsr_tip = checkup.get("consiglia_dldsr")
        if dldsr_tip:
            if self._chiedi_conferma_utente(
                f"Sistema CPU-bound rilevato su {dldsr_tip['nativa']}: attivare DLDSR 1.78x ({dldsr_tip['res_178']}) "
                f"o 2.25x ({dldsr_tip['res_225']}) e alzare la qualità grafica sposta carico sulla GPU RTX e riduce lo stutter.\n\n"
                "Vuoi aprire ora il Pannello di Controllo NVIDIA (Gestisci impostazioni 3D > Fattori DSR) per abilitarlo?"
            ):
                if tools.apri_pannello_nvidia():
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Pannello di Controllo NVIDIA aperto: vai su 'Gestisci impostazioni 3D' > 'Fattori DSR' "
                        f"e spunta 1.78x DL ({dldsr_tip['res_178']}) e/o 2.25x DL ({dldsr_tip['res_225']}), poi seleziona la risoluzione nei giochi. "
                        "Appena applichi, la barra Gaming mostrerà 'DLDSR: ON ●'.\n"
                    )
                else:
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Gestisci impostazioni 3D' > 'Fattori DSR'.\n"
                    )
            else:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    f"DLDSR lasciato disattivo su scelta utente (risoluzione nativa {dldsr_tip['nativa']} mantenuta) ○.\n"
                )
        elif checkup.get("dldsr_attivo"):
            res_list = ", ".join(checkup.get("risoluzioni_dldsr", []))
            self.root.after(
                0, self.aggiungi_testo, "Sistema",
                f"DLDSR: ATTIVO ● (risoluzioni disponibili: {res_list}).\n"
            )

        physx_auto = tools._leggi_physx_auto()
        if physx_auto is False:
            self.root.after(
                0, self.aggiungi_testo, "Sistema",
                "PhysX NVIDIA: GPU dedicata ●.\n"
            )
        elif physx_auto is True:
            if not dldsr_tip and self._chiedi_conferma_utente(
                "PhysX NVIDIA è attualmente su 'Selezione automatica'.\n"
                "Impostare la GPU dedicata evita che alcuni giochi scarichino la fisica sulla CPU.\n\n"
                "Vuoi aprire ora il Pannello di Controllo NVIDIA (Configura Surround, PhysX)?"
            ):
                if tools.apri_pannello_nvidia():
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Pannello di Controllo NVIDIA aperto: vai su 'Configura Surround, PhysX' "
                        "e seleziona la tua GPU NVIDIA dedicata, poi clicca Applica. "
                        "Appena applicato, la barra Gaming mostrerà 'PhysX: GPU ●'.\n"
                    )
                else:
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Configura Surround, PhysX'.\n"
                    )
            else:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    "PhysX NVIDIA lasciato su 'Selezione automatica' ○.\n"
                )

        vbs_attivo = checkup.get("vbs_hvci_attivo")
        if vbs_attivo is False:
            self.root.after(
                0, self.aggiungi_testo, "Sistema",
                "VBS / Integrità della memoria (Isolamento core): OFF ● (prestazioni gaming ottimali).\n"
            )
        elif vbs_attivo is True:
            if self._chiedi_conferma_utente(
                "VBS / Integrità della memoria (Isolamento core) risulta attualmente attivo.\n\n"
                "Disattivarlo riduce l'overhead di virtualizzazione e migliora le prestazioni CPU/FPS nei giochi "
                "(richiede riavvio; nota: alcuni anti-cheat come Riot Vanguard possono richiederlo attivo).\n\n"
                "Vuoi aprire ora Sicurezza di Windows > Isolamento core per disattivarlo?"
            ):
                if tools.apri_isolamento_core_windows():
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Sicurezza di Windows > Isolamento core aperto: disattiva 'Integrità della memoria' "
                        "e riavvia il PC per massimizzare le prestazioni gaming.\n"
                    )
                else:
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Impossibile aprire automaticamente Isolamento core: vai in Sicurezza di Windows > "
                        "Sicurezza dispositivi > Isolamento core.\n"
                    )
            else:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    "VBS / Integrità della memoria (Isolamento core) lasciato attivo su scelta utente ○.\n"
                )

        if checkup.get("standby_alta"):
            sb_mb = checkup.get("standby_mb")
            if tools.e_amministratore():
                res_sb = tools.pulisci_standby_list_ram(consenti_uac=False)
                self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_sb['messaggio']}\n")
            elif self._chiedi_conferma_utente(
                f"Standby List RAM elevata ({sb_mb} MB) con poca RAM libera.\n"
                "Vuoi svuotare ora la Standby List (stile ISLC) per ridurre micro-stutter?\n\n"
                "Richiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                vuole_standby_uac = True
            else:
                self.root.after(
                    0, self.aggiungi_testo, "Sistema",
                    f"Standby List RAM ({sb_mb} MB) lasciata invariata su scelta utente ○.\n"
                )

        if inc_net:
            st_net = tools.stato_ottimizzazione_rete()
            if not st_net.get("attivo"):
                if is_admin:
                    vuole_net_tuning = True
                elif self._chiedi_conferma_utente(
                    "Vuoi attivare anche Net Tuning (No Network Throttling, Nagle OFF, NIC EEE/Power Saving OFF) "
                    "per rendere il ping più stabile?\n\nVerrà eseguito nello stesso prompt UAC ed è reversibile con 'Balance'."
                ):
                    vuole_net_tuning = True
                else:
                    self.root.after(
                        0, self.aggiungi_testo, "Sistema",
                        "Net Tuning lasciato standard su scelta utente ○.\n"
                    )

        if inc_wg:
            st_wg = tools.stato_win_gaming_tuning(includi_msi=False)
            if not st_wg.get("attivo"):
                if is_admin:
                    vuole_win_tuning = True
                elif self._chiedi_conferma_utente(
                    "Vuoi attivare anche Win Gaming Tuning (MMCSS Tasks\\Games, Win32PrioritySeparation=0x26, "
                    "Core Parking OFF, GameDVR OFF)?\n\nVerrà eseguito nello stesso prompt UAC ed è reversibile con 'Balance'."
                ):
                    vuole_win_tuning = True

        if inc_def:
            st_def = tools.stato_defender_scan_tuning()
            if not st_def.get("attivo"):
                if is_admin:
                    vuole_defender_cap = True
                elif self._chiedi_conferma_utente(
                    "Vuoi limitare la CPU delle scansioni Windows Defender al 20% (solo a PC inattivo) "
                    "durante la sessione?\n\nVerrà eseguito nello stesso prompt UAC ed è reversibile con 'Balance'."
                ):
                    vuole_defender_cap = True

        uac_count = (
            int(bool(servizi_da_pausare))
            + int(vuole_hags)
            + int(vuole_standby_uac)
            + int(vuole_net_tuning)
            + int(vuole_win_tuning)
            + int(vuole_defender_cap)
        )
        if uac_count >= 2:
            batch_kwargs = {
                "servizi": servizi_da_pausare,
                "abilita_hags_flag": vuole_hags,
                "pulisci_standby": vuole_standby_uac,
                "ottimizza_rete": vuole_net_tuning,
            }
            if vuole_win_tuning:
                batch_kwargs["attiva_win_tuning"] = True
            if vuole_defender_cap:
                batch_kwargs["attiva_defender_cap"] = True
            res_batch = tools.esegui_batch_uac_gaming(**batch_kwargs)
            if res_batch.get("messaggio"):
                self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_batch['messaggio']}\n")
        elif servizi_da_pausare:
            res_svc = tools.pausa_servizi_gaming(servizi_da_pausare)
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_svc}\n")
        elif vuole_hags:
            res_hags = tools.abilita_hags()
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_hags}\n")
        elif vuole_standby_uac:
            res_sb = tools.pulisci_standby_list_ram(consenti_uac=True)
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_sb['messaggio']}\n")
        elif vuole_net_tuning:
            res_net = tools.attiva_ottimizzazione_rete()
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_net}\n")
        elif vuole_win_tuning:
            res_wg = tools.attiva_win_gaming_tuning()
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_wg}\n")
        elif vuole_defender_cap:
            res_def = tools.attiva_defender_scan_tuning(20)
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{res_def}\n")

        self._aggiorna_barra_gaming_async()

    def azione_bilanciato_locale(self):
        res = tools.ripristina_modalita_bilanciata()
        has_svc = tools.ha_servizi_gaming_in_pausa()
        has_net = tools.ha_ottimizzazione_rete_attiva()
        has_wg = tools.ha_win_gaming_tuning_attivo()
        has_def = tools.ha_defender_scan_tuning_attivo()
        tot_rest = int(has_svc) + int(has_net) + int(has_wg) + int(has_def)
        res_extra: list[str] = []
        if tot_rest >= 2:
            batch_kwargs = {"riavvia_servizi": has_svc, "ripristina_rete": has_net}
            if has_wg:
                batch_kwargs["ripristina_win_tuning"] = True
            if has_def:
                batch_kwargs["ripristina_defender_cap"] = True
            res_batch = tools.esegui_batch_ripristino_gaming(**batch_kwargs)
            if res_batch.get("messaggio"):
                res_extra.append(res_batch["messaggio"])
        else:
            if has_svc:
                r_svc = tools.riavvia_servizi_gaming()
                if r_svc:
                    res_extra.append(r_svc)
            if has_net:
                r_net = tools.ripristina_ottimizzazione_rete()
                if r_net:
                    res_extra.append(r_net)
            if has_wg:
                r_wg = tools.ripristina_win_gaming_tuning()
                if r_wg:
                    res_extra.append(r_wg)
            if has_def:
                r_def = tools.ripristina_defender_scan_tuning()
                if r_def:
                    res_extra.append(r_def)
        self.root.after(0, self._imposta_stato_modalita, "bilanciato")
        parti = [p for p in (res, *res_extra) if p]
        testo = "\n".join(parti) + "\n"
        self.root.after(0, self.aggiungi_testo, "Sistema", testo)
        self._aggiorna_barra_gaming_async()

    def azione_avvio_locale(self):
        apps = tools.elenca_app_avvio()
        righe = ["App all'avvio (Utente corrente):"]
        righe.extend([f"  - {k}" for k in apps["utente_corrente"]] or ["  Nessuna"])
        righe.append("App all'avvio (Sistema):")
        righe.extend([f"  - {k}" for k in apps["sistema"]] or ["  Nessuna"])
        righe.append("")
        self.root.after(0, self.aggiungi_testo, "Sistema", "\n".join(righe))

    def azione_ram_locale(self):
        ram_hw = tools.info_banchi_ram()
        ram = psutil.virtual_memory()
        swap = psutil.swap_memory()
        righe = [
            f"Configurazione RAM: {ram_hw['totale_gb']} GB {ram_hw['tipo']} @ {ram_hw['frequenza_mhz']} MHz ({ram_hw['modalita_canale']})",
            f"Utilizzo attuale: {round(ram.used / (1024**3), 2)} / {round(ram.total / (1024**3), 2)} GB ({ram.percent}%) | Disponibile: {round(ram.available / (1024**3), 2)} GB",
            f"Memoria virtuale (Paging): {round(swap.used / (1024**3), 2)} / {round(swap.total / (1024**3), 2)} GB ({swap.percent}%)",
            "Dettaglio banchi fisici:"
        ]
        for b in ram_hw["banchi"]:
            righe.append(
                f"  - {b['slot']} ({b['bank']}): {b['gb']} GB {b['tipo']} @ {b['frequenza_mhz']} MHz | {b['voltaggio']} | Modello: {b['part_number'] or 'N/D'}"
            )
        righe.append("")
        self.root.after(0, self.aggiungi_testo, "Sistema", "\n".join(righe))

    # --- IMPOSTAZIONI & GEMINI API KEY ---

    def apri_settings(self):
        """Apre la finestra modale per configurare GEMINI_API_KEY e i parametri di settings."""
        if getattr(self, "_settings_win", None) is not None and self._settings_win.winfo_exists():
            self._settings_win.lift()
            self._settings_win.focus_force()
            return self._settings_win
        self._settings_win = SettingsDialog(self.root, on_saved=self._on_settings_salvati)
        return self._settings_win

    def _on_settings_salvati(self, ricarica_agent: bool, messaggio: str):
        in_gaming = "●" in self.btn_gaming.cget("text")
        self._telemetry_interval = (
            config.TELEMETRY_INTERVAL_GAMING if in_gaming else config.TELEMETRY_INTERVAL_NORMAL
        )
        self._telemetry_wake.set()
        self.aggiungi_testo("Sistema", f"{messaggio}\n")
        if ricarica_agent:
            threading.Thread(target=self._ricarica_agent_async, daemon=True).start()

    def _ricarica_agent_async(self):
        self.agent = GeminiAgent(
            confirm_callback=self._chiedi_conferma_utente,
            hw_info=getattr(self, "_hw_info_cache", None),
        )
        if self.agent.errore_init:
            err = self.agent.errore_init
            self.root.after(
                0, self.aggiungi_testo, "Sistema",
                f"Agent AI non connesso dopo l'aggiornamento ({err}).\n"
            )
        else:
            self.root.after(
                0, self.aggiungi_testo, "Sistema",
                f"Agent AI riconnesso correttamente (modello: {self.agent.modello_corrente}).\n"
            )

    # --- CHAT AI ---

    def invia_messaggio(self):
        testo = self.entry.get().strip()
        if not testo:
            return
        self.entry.delete(0, tk.END)

        self.aggiungi_testo("Tu", testo)
        self.aggiungi_testo("Agent", "Elaborazione in corso...")
        self.send_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._chiama_gemini, args=(testo,), daemon=True).start()

    def _chiama_gemini(self, testo):
        def avvisa_retry(msg):
            testo_msg = msg if isinstance(msg, str) else f"Server occupato, nuovo tentativo {msg}/3..."
            self.root.after(0, self.aggiungi_testo, "Agent", testo_msg)

        if self.agent is None:
            self.agent = GeminiAgent(
                confirm_callback=self._chiedi_conferma_utente,
                hw_info=getattr(self, "_hw_info_cache", None),
            )

        if isinstance(self.agent, GeminiAgent):
            stream_avviato = {"ok": False}

            def on_chunk(delta: str):
                if not delta:
                    return
                if not stream_avviato["ok"]:
                    stream_avviato["ok"] = True
                    self.root.after(0, self._inizia_risposta_stream, delta)
                else:
                    self.root.after(0, self._accoda_chunk_stream, delta)

            risposta = self.agent.invia_stream(testo, on_chunk=on_chunk, on_retry=avvisa_retry)
            if stream_avviato["ok"]:
                self.root.after(0, self._termina_risposta_stream)
            else:
                self.root.after(0, self._mostra_risposta, risposta)
        else:
            risposta = self.agent.invia(testo, on_retry=avvisa_retry)
            self.root.after(0, self._mostra_risposta, risposta)

    def _inizia_risposta_stream(self, primo_chunk: str):
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.insert(tk.END, "Agent: ", "agent")
        self.chat_area.insert(tk.END, primo_chunk)
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def _accoda_chunk_stream(self, chunk: str):
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.insert(tk.END, chunk)
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def _termina_risposta_stream(self):
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.insert(tk.END, "\n\n")
        self._tronca_righe_chat()
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)
        self.send_btn.config(state=tk.NORMAL)

    def _mostra_risposta(self, testo_risposta):
        self.aggiungi_testo("Agent", testo_risposta)
        self.send_btn.config(state=tk.NORMAL)


class SettingsDialog(tk.Toplevel):
    """Finestra di configurazione per GEMINI_API_KEY e soglie/parametri applicativi."""

    _CAMPI_GRIGLIA = [
        ("CPU_WARN", "CPU Warn (°C)"),
        ("CPU_CRIT", "CPU Crit (°C)"),
        ("GPU_TEMP_WARN", "GPU Warn (°C)"),
        ("GPU_TEMP_CRIT", "GPU Crit (°C)"),
        ("DISK_WARN", "Disk Warn (%)"),
        ("DISK_CRIT", "Disk Crit (%)"),
        ("PING_WARN_MS", "Ping Warn (ms)"),
        ("PING_CRIT_MS", "Ping Crit (ms)"),
        ("TELEMETRY_INTERVAL_NORMAL", "Telemetria Normal (s)"),
        ("TELEMETRY_INTERVAL_GAMING", "Telemetria Gaming (s)"),
        ("FPS_CAP_MARGIN_HZ", "FPS Cap Margin (Hz)"),
        ("FPS_CAP_MIN", "FPS Cap Min (FPS)"),
        ("RAM_CRIT", "RAM Crit (%)"),
        ("PSU_WATTAGE", "PSU Nominale (W)"),
    ]

    def __init__(self, parent, on_saved=None):
        super().__init__(parent)
        self.on_saved = on_saved
        self._mostra_key = False
        self.entries: dict[str, tk.Entry] = {}

        self.title("Settings — PC Agent AI")
        self.configure(bg="#1e1e1e")
        self.transient(parent)

        icon_path = os.path.join(config.BASE_DIR, "doc", "assets", "icon.ico")
        if os.path.isfile(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

        self._costruisci_ui()
        self.update_idletasks()
        req_w = max(500, self.winfo_reqwidth())
        req_h = self.winfo_reqheight()
        self.geometry(f"{req_w}x{req_h}")
        self.minsize(470, req_h)

    def _costruisci_ui(self):
        # Barra bottoni inferiore ancorata in basso
        footer = tk.Frame(self, bg="#252526", padx=12, pady=5)
        footer.pack(side=tk.BOTTOM, fill=tk.X)

        self.btn_cancel = tk.Button(
            footer, text="Cancel", width=10, bg="#3a3a3d", fg="#ffffff",
            activebackground="#4c4c50", activeforeground="#ffffff",
            relief=tk.FLAT, pady=3, command=self.destroy
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_save = tk.Button(
            footer, text="Save", width=11, bg="#007acc", fg="#ffffff",
            activebackground="#005a9e", activeforeground="#ffffff",
            relief=tk.FLAT, pady=3, command=self.salva
        )
        self.btn_save.pack(side=tk.RIGHT)

        self.btn_reset = tk.Button(
            footer, text="Reset Default", width=13, bg="#2d2d30", fg="#e0e0e0",
            activebackground="#3e3e42", activeforeground="#ffffff",
            relief=tk.FLAT, pady=3, command=self.ripristina_default
        )
        self.btn_reset.pack(side=tk.LEFT)

        body = tk.Frame(self, bg="#1e1e1e", padx=12)
        body.pack(fill=tk.BOTH, expand=True, pady=(8, 12))

        # --- Sezione Gemini AI ---
        sec_ai = tk.LabelFrame(
            body, text=" Google Gemini AI (config\\.env) ",
            bg="#252526", fg="#4fc3f7", font=("Segoe UI", 9, "bold"),
            padx=10, pady=7, bd=1, relief=tk.SOLID
        )
        sec_ai.pack(fill=tk.X, pady=(0, 8))

        stato_key = config.stato_gemini_api_key()
        testo_stato = (
            f"Stato chiave: Configurata ({stato_key['mascherata']})"
            if stato_key["configurata"]
            else "Stato chiave: Non configurata"
        )
        colore_stato = "#4ec9b0" if stato_key["configurata"] else "#ffb74d"
        self.lbl_key_status = tk.Label(
            sec_ai, text=testo_stato, bg="#252526", fg=colore_stato,
            font=("Consolas", 9, "bold"), anchor="w"
        )
        self.lbl_key_status.pack(fill=tk.X, pady=(0, 4))

        key_row = tk.Frame(sec_ai, bg="#252526")
        key_row.pack(fill=tk.X, pady=(0, 3))
        tk.Label(
            key_row, text="GEMINI_API_KEY:", width=15, anchor="w",
            bg="#252526", fg="#e0e0e0", font=("Segoe UI", 9)
        ).pack(side=tk.LEFT)

        self.entry_api_key = tk.Entry(
            key_row, bg="#141414", fg="#ffffff", insertbackground="#ffffff",
            font=("Consolas", 9), relief=tk.FLAT, show="•"
        )
        self.entry_api_key.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3, padx=(0, 5))

        self.btn_toggle_key = tk.Button(
            key_row, text="👁", width=3, bg="#3a3a3d", fg="#e0e0e0",
            activebackground="#4c4c50", activeforeground="#ffffff",
            font=("Segoe UI Symbol", 10), relief=tk.FLAT, cursor="hand2",
            command=self._toggle_api_key
        )
        self.btn_toggle_key.pack(side=tk.RIGHT)

        hint_row = tk.Frame(sec_ai, bg="#252526")
        hint_row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            hint_row,
            text="Lascia vuoto per mantenere la chiave attuale. Ottienila su ",
            bg="#252526", fg="#9e9e9e", font=("Segoe UI", 8), anchor="w"
        ).pack(side=tk.LEFT)
        self.lbl_api_link = tk.Label(
            hint_row,
            text="aistudio.google.com/apikey",
            bg="#252526", fg="#4fc3f7", font=("Segoe UI", 8, "underline"),
            cursor="hand2"
        )
        self.lbl_api_link.pack(side=tk.LEFT)
        self.lbl_api_link.bind("<Button-1>", lambda _e: self._apri_aistudio())
        self.lbl_api_link.bind("<Enter>", lambda _e: self.lbl_api_link.config(fg="#81d4fa"))
        self.lbl_api_link.bind("<Leave>", lambda _e: self.lbl_api_link.config(fg="#4fc3f7"))

        mod_row = tk.Frame(sec_ai, bg="#252526")
        mod_row.pack(fill=tk.X)
        tk.Label(
            mod_row, text="Modello Gemini:", width=15, anchor="w",
            bg="#252526", fg="#e0e0e0", font=("Segoe UI", 9)
        ).pack(side=tk.LEFT)
        ent_mod = tk.Entry(
            mod_row, bg="#141414", fg="#ffffff", insertbackground="#ffffff",
            font=("Consolas", 9), relief=tk.FLAT
        )
        ent_mod.insert(0, str(config.GEMINI_MODEL))
        ent_mod.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3)
        self.entries["GEMINI_MODEL"] = ent_mod

        # --- Sezione Soglie Telemetria & Gaming ---
        sec_thr = tk.LabelFrame(
            body, text=" Soglie Telemetria & Gaming (config\\user_settings.json) ",
            bg="#252526", fg="#81c784", font=("Segoe UI", 9, "bold"),
            padx=10, pady=7, bd=1, relief=tk.SOLID
        )
        sec_thr.pack(fill=tk.X)

        grid_frame = tk.Frame(sec_thr, bg="#252526")
        grid_frame.pack(fill=tk.X)
        grid_frame.columnconfigure(1, weight=1)
        grid_frame.columnconfigure(3, weight=1)

        for idx, (chiave, etichetta) in enumerate(self._CAMPI_GRIGLIA):
            r, col_pair = divmod(idx, 2)
            base_c = col_pair * 2
            tk.Label(
                grid_frame, text=etichetta, bg="#252526", fg="#dcdcdc",
                font=("Segoe UI", 9), anchor="w"
            ).grid(row=r, column=base_c, sticky="w", padx=(0, 6), pady=2)

            ent = tk.Entry(
                grid_frame, width=8, bg="#141414", fg="#ffffff",
                insertbackground="#ffffff", font=("Consolas", 9), relief=tk.FLAT
            )
            ent.insert(0, str(getattr(config, chiave)))
            ent.grid(row=r, column=base_c + 1, sticky="ew", padx=(0, 12 if col_pair == 0 else 0), pady=2, ipady=2)
            self.entries[chiave] = ent

        self.var_start_minimized = tk.BooleanVar(value=bool(getattr(config, "START_MINIMIZED", False)))
        self.bool_vars: dict[str, tk.BooleanVar] = {"START_MINIMIZED": self.var_start_minimized}
        tk.Checkbutton(
            sec_thr,
            text="Avvia minimizzato nella System Tray (icona accanto all'orologio)",
            variable=self.var_start_minimized,
            bg="#252526", fg="#dcdcdc", selectcolor="#141414",
            activebackground="#252526", activeforeground="#ffffff",
            font=("Segoe UI", 9), anchor="w",
        ).pack(fill=tk.X, pady=(6, 0))

        # --- Sezione Profilo Gaming Mode ---
        sec_gaming = tk.LabelFrame(
            body, text=" Profilo Gaming Mode ",
            bg="#252526", fg="#ffb74d", font=("Segoe UI", 9, "bold"),
            padx=10, pady=6, bd=1, relief=tk.SOLID
        )
        sec_gaming.pack(fill=tk.X, pady=(8, 0))

        gaming_opts = (
            ("GAMING_INCLUDE_SERVICES", "Pausa servizi background"),
            ("GAMING_INCLUDE_NET_TUNING", "Net Tuning (anti-jitter)"),
            ("GAMING_INCLUDE_WIN_TUNING", "Win Gaming Tuning (MMCSS / 0x26)"),
            ("GAMING_INCLUDE_DEFENDER_CAP", "Defender Scan Cap 20% (idle)"),
            ("GAMING_CLOSE_BACKGROUND_APPS", "Chiudi browser / overlay"),
            ("GAMING_AUTO_GAME_BOOST", "Auto-Game Boost (CPU HIGH)"),
        )
        gaming_grid = tk.Frame(sec_gaming, bg="#252526")
        gaming_grid.pack(fill=tk.X)
        gaming_grid.columnconfigure(0, weight=1)
        gaming_grid.columnconfigure(1, weight=1)
        for idx, (chiave, testo_chk) in enumerate(gaming_opts):
            r, c = divmod(idx, 2)
            var = tk.BooleanVar(value=bool(getattr(config, chiave, False)))
            self.bool_vars[chiave] = var
            tk.Checkbutton(
                gaming_grid,
                text=testo_chk,
                variable=var,
                bg="#252526", fg="#dcdcdc", selectcolor="#141414",
                activebackground="#252526", activeforeground="#ffffff",
                font=("Segoe UI", 9), anchor="w",
            ).grid(row=r, column=c, sticky="w", padx=(0, 8), pady=1)

        self.lbl_errore = tk.Label(
            body, text="", bg="#1e1e1e", fg="#ff5252",
            font=("Segoe UI", 8), anchor="w"
        )

    def _mostra_messaggio(self, testo: str, colore: str):
        self.lbl_errore.config(text=testo, fg=colore)
        if not self.lbl_errore.winfo_ismapped():
            self.lbl_errore.pack(fill=tk.X, pady=(6, 0))
            self.update_idletasks()
            req_h = self.winfo_reqheight()
            if self.winfo_height() < req_h:
                self.geometry(f"{max(500, self.winfo_width())}x{req_h}")

    def _toggle_api_key(self):
        self._mostra_key = not self._mostra_key
        self.entry_api_key.config(show="" if self._mostra_key else "•")
        self.btn_toggle_key.config(
            bg="#007acc" if self._mostra_key else "#3a3a3d",
            fg="#ffffff" if self._mostra_key else "#e0e0e0",
        )

    def _apri_aistudio(self):
        """Apre la pagina ufficiale di Google AI Studio nel browser predefinito."""
        webbrowser.open_new_tab("https://aistudio.google.com/apikey")

    def ripristina_default(self):
        for chiave, ent in self.entries.items():
            default_val = config.USER_SETTINGS_SCHEMA[chiave]["default"]
            ent.delete(0, tk.END)
            ent.insert(0, str(default_val))
        for chiave, var in self.bool_vars.items():
            var.set(bool(config.USER_SETTINGS_SCHEMA[chiave]["default"]))
        self._mostra_messaggio("Valori predefiniti caricati (clicca Save per applicare).", "#ffb74d")

    def salva(self):
        modello_precedente = config.GEMINI_MODEL
        valori = {chiave: ent.get().strip() for chiave, ent in self.entries.items()}
        for chiave, var in self.bool_vars.items():
            valori[chiave] = bool(var.get())

        ok_s, msg_s = config.salva_user_settings(valori)
        if not ok_s:
            self._mostra_messaggio(msg_s, "#ff5252")
            return

        nuova_key = self.entry_api_key.get().strip()
        key_aggiornata = False
        if nuova_key:
            ok_k, msg_k = config.salva_gemini_api_key(nuova_key)
            if not ok_k:
                self._mostra_messaggio(msg_k, "#ff5252")
                return
            key_aggiornata = True

        ricarica_agent = key_aggiornata or (config.GEMINI_MODEL != modello_precedente)
        parti = ["Impostazioni salvate"]
        if key_aggiornata:
            parti.append("GEMINI_API_KEY aggiornata in config\\.env")
        messaggio = " — ".join(parti) + "."

        if self.on_saved:
            self.on_saved(ricarica_agent, messaggio)
        self.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    start_min_cli = True if "--minimized" in sys.argv else None
    app = PCAgentGUI(root, start_minimized=start_min_cli)
    root.mainloop()