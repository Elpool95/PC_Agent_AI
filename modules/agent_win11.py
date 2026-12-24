# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import atexit
import concurrent.futures
import ctypes
import math
import os
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import webbrowser
import psutil
from config import settings as config
from modules import ascii_ui, gui_actions, installer, lhm_sensors, tools
from modules.ai_agent import GeminiAgent
from modules.event_viewer_dialog import EventViewerDialog
from modules.settings_dialog import SettingsDialog
from modules.tray import TRAY_WINDOW_TITLE, WM_SHOW_EXISTING, WindowsTrayIcon


def _crea_icona_ingranaggio(master: tk.Misc, colore: str = "#4fc3f7") -> tk.PhotoImage:
    """Genera un'icona ingranaggio meccanica nitida 15x15 px in memoria per il pulsante Settings."""
    righe = (
        "......###......",
        "..##..###..##..",
        ".###.#####.###.",
        ".#############.",
        "..###########..",
        "..####...####..",
        "#####.....#####",
        "#####.....#####",
        "#####.....#####",
        "..####...####..",
        "..###########..",
        ".#############.",
        ".###.#####.###.",
        "..##..###..##..",
        "......###......",
    )
    img = tk.PhotoImage(master=master, width=15, height=15)
    for y, riga in enumerate(righe):
        for x, ch in enumerate(riga):
            if ch == "#":
                img.put(colore, (x, y))
    return img


def _estrai_numero_float(valore) -> float | None:
    """Estrae il primo numero (supportando virgola o punto decimale) da un valore numerico o stringa sensore."""
    if isinstance(valore, (int, float)) and not isinstance(valore, bool):
        return float(valore)
    if valore is None:
        return None
    m = re.search(r"(-?\d+(?:[.,]\d+)?)", str(valore))
    return float(m.group(1).replace(",", ".")) if m else None


def _soglia_colore(valore: float | None, warn: float, crit: float, col_ok: str) -> str:
    """Restituisce colore critico, warning o normale in base alle soglie numeriche."""
    if valore is None:
        return col_ok
    if valore >= crit:
        return "#ff5252"
    if valore >= warn:
        return "#ffb74d"
    return col_ok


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
        self._rendered_segments: list[tuple[str, str]] = []
        self._labels: list[tk.Label] = []
        self._render()

    def set_segments(self, segments: list[tuple[str, str]], summary_fg: str | None = None):
        new_segments = [(t, c) for t, c in segments if t]
        if summary_fg is not None:
            new_fg = summary_fg
        elif new_segments:
            new_fg = new_segments[0][1]
        else:
            new_fg = self._fg
        if new_segments == self._segments and new_fg == self._fg:
            return
        self._segments = new_segments
        self._text = "".join(t for t, _ in self._segments)
        self._fg = new_fg
        self._render()

    def _render(self):
        while len(self._labels) < len(self._segments):
            lbl = tk.Label(self, bg=self._bg, font=self._font, bd=0, padx=0, pady=0)
            lbl.pack(side=tk.LEFT)
            self._labels.append(lbl)
        while len(self._labels) > len(self._segments):
            self._labels.pop().destroy()
        for idx, (lbl, seg) in enumerate(zip(self._labels, self._segments)):
            if idx >= len(self._rendered_segments) or self._rendered_segments[idx] != seg:
                seg_font = ("Consolas", 6, "bold") if "⚡" in seg[0] else self._font
                lbl.config(text=seg[0], fg=seg[1], font=seg_font)
        self._rendered_segments = list(self._segments)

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
        self.root.title(_APP_WINDOW_TITLE)
        self.root.geometry("740x560")
        self.root.minsize(680, 500)
        self.root.configure(bg="#0b0f0c")
        icon_path = os.path.join(config.BASE_DIR, "doc", "assets", "icon.ico")
        if os.path.isfile(icon_path):
            try:
                self.root.iconbitmap(icon_path)
            except Exception:
                pass

        self.agent = None
        self._closing = False
        self._stop_event = threading.Event()
        self.root.bind("<Destroy>", self._on_root_destroy, add="+")

        # --- BARRA TELEMETRIA IN TEMPO REALE (RobCo / C64 CRT) ---
        self._tele_frame = tk.Frame(
            root, bg="#0e1410", bd=0,
            highlightbackground="#2b4a33", highlightthickness=1,
        )
        self._tele_frame.pack(fill=tk.X, padx=8, pady=(6, 3))
        tele_frame = self._tele_frame
        self._alert_blink_on = True
        self._alert_after_id = None

        row1 = tk.Frame(tele_frame, bg="#0e1410")
        row1.pack(fill=tk.X, padx=6, pady=(4, 1))

        self.lbl_cpu = _RichTelemetryRow(row1, text="CPU: --% | -- °C | -- W", bg="#0e1410", fg="#4ade80", font=("Consolas", 8, "bold"))
        self.lbl_cpu.pack(side=tk.LEFT, padx=0)

        row_ram_main = tk.Frame(tele_frame, bg="#0e1410")
        row_ram_main.pack(fill=tk.X, padx=6, pady=1)

        self.lbl_ram = _RichTelemetryRow(row_ram_main, text="RAM: --/-- GB (--%)", bg="#0e1410", fg="#4fc3f7", font=("Consolas", 8, "bold"))
        self.lbl_ram.pack(side=tk.LEFT, padx=0)

        row_ram = tk.Frame(tele_frame, bg="#0e1410")
        row_ram.pack(fill=tk.X, padx=6, pady=(0, 2))

        self.lbl_ram_banchi = tk.Label(
            row_ram, text="Banchi RAM: rilevamento in corso...", bg="#0e1410", fg="#80deea",
            font=("Consolas", 8), justify=tk.LEFT, anchor="w"
        )
        self.lbl_ram_banchi.pack(side=tk.LEFT, fill=tk.X, padx=0)

        tk.Frame(tele_frame, bg="#1d3022", height=1).pack(fill=tk.X, padx=6, pady=1)

        row2 = tk.Frame(tele_frame, bg="#0e1410")
        row2.pack(fill=tk.X, padx=6, pady=1)
        row2.columnconfigure(0, weight=1, uniform="disk_col")
        row2.columnconfigure(1, weight=1, uniform="disk_col")

        self.disk_frame = row2
        self.disk_labels = {}
        self.lbl_disk_placeholder = tk.Label(
            row2, text="Dischi: rilevamento in corso...", bg="#0e1410", fg="#ce93d8",
            font=("Consolas", 8, "bold"), justify=tk.LEFT, anchor="w"
        )
        self.lbl_disk_placeholder.grid(row=0, column=0, sticky="w", padx=0)

        tk.Frame(tele_frame, bg="#1d3022", height=1).pack(fill=tk.X, padx=6, pady=1)

        row3 = tk.Frame(tele_frame, bg="#0e1410")
        row3.pack(fill=tk.X, padx=6, pady=1)

        self.lbl_gpu = _RichTelemetryRow(row3, text="GPU: --% | --°C | VRAM: --/-- MB | -- W", bg="#0e1410", fg="#ffb74d", font=("Consolas", 8, "bold"))
        self.lbl_gpu.pack(side=tk.LEFT, padx=0)

        row4 = tk.Frame(tele_frame, bg="#0e1410")
        row4.pack(fill=tk.X, padx=6, pady=1)

        self.lbl_net = _RichTelemetryRow(row4, text="Rete: rilevamento in corso...", bg="#0e1410", fg="#4db6ac", font=("Consolas", 8, "bold"))
        self.lbl_net.pack(side=tk.LEFT, padx=0)

        self._net_wifi_canvas = tk.Canvas(
            row4, width=14, height=12, bg="#0e1410", bd=0, highlightthickness=0,
        )
        self._net_wifi_canvas.pack(side=tk.LEFT, padx=(4, 0))
        self._aggiorna_icona_wifi("#4db6ac")

        row_psu = tk.Frame(tele_frame, bg="#0e1410")
        row_psu.pack(fill=tk.X, padx=6, pady=(1, 2))

        self.lbl_psu = _RichTelemetryRow(row_psu, text="PSU: rilevamento consumo...", bg="#0e1410", fg="#ffd54f", font=("Consolas", 8, "bold"))
        self.lbl_psu.pack(side=tk.LEFT, padx=0)

        self._psu_last_pct = 0.0
        self._psu_last_col = "#4ade80"
        self._psu_battery_canvas = tk.Canvas(
            row_psu, width=40, height=15, bg="#0e1410", bd=0, highlightthickness=0,
        )
        self._psu_battery_canvas.pack(side=tk.LEFT, padx=(6, 0))
        self._aggiorna_batteria_psu(0.0, "#4ade80")

        tk.Frame(tele_frame, bg="#1d3022", height=1).pack(fill=tk.X, padx=6, pady=1)

        row5 = tk.Frame(tele_frame, bg="#0e1410")
        row5.pack(fill=tk.X, padx=6, pady=(2, 4))

        self.gaming_grid_frame = row5
        for _col in range(3):
            self.gaming_grid_frame.columnconfigure(_col, weight=1, uniform="gaming_badge")
        self.gaming_badges = {}
        self.gaming_badge_meta = {}
        self._gaming_badge_rendered: dict[str, tuple[str, str, str]] = {}
        self._badge_tooltip_win = None
        self._crt_wave_canvas: tk.Canvas | None = None
        self._crt_wave_phase = 0.0
        self._crt_wave_after_id = None
        self._crt_wave_amp = 0.78
        self._azioni_lock = threading.Lock()
        self._azioni_attive: set[str] = set()
        self._hw_info_cache: dict | None = None
        self.lbl_gaming_status = tk.Label(
            row5, text="Gaming: rilevamento stato...", bg="#0e1410", fg="#9e9e9e",
            font=("Consolas", 8, "bold"), anchor="w"
        )
        self.lbl_gaming_status.grid(row=0, column=0, sticky="w", padx=3)

        # --- PULSANTI RAPIDI COMPATTI (Command Deck RobCo/C64: griglia 12 mezze-colonne, 2 righe allineate) ---
        btn_frame = tk.Frame(
            root, bg="#0e1410",
            highlightbackground="#2b4a33", highlightthickness=1,
            padx=5, pady=4,
        )
        btn_frame.pack(fill=tk.X, padx=8, pady=(2, 3))
        for _c in range(12):
            btn_frame.columnconfigure(_c, weight=1, uniform="cmd_half")

        btn_style = dict(
            bg="#141e17", fg="#b8f2c2",
            activebackground="#243d28", activeforeground="#d9f99d",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground="#2b4a33", highlightthickness=1,
            cursor="hand2", padx=4, pady=2,
        )

        btn_r1_specs = [
            (
                "Top Process",
                lambda: self._avvia_azione_unica("stato", self.azione_stato_locale),
                None,
                "Mostra i processi con maggior consumo di CPU e RAM",
            ),
            (
                "Storage",
                lambda: self._avvia_azione_unica("dischi", self.azione_dischi_locale),
                None,
                "Analizza spazio libero, utilizzo e salute dei dischi",
            ),
            (
                "Ram Detail",
                lambda: self._avvia_azione_unica("ram", self.azione_ram_locale),
                None,
                "Dettaglio utilizzo memoria RAM, commit e standby",
            ),
            (
                "StartUp App",
                lambda: self._avvia_azione_unica("avvio", self.azione_avvio_locale),
                None,
                "Elenca le applicazioni configurate all'avvio di Windows",
            ),
            (
                "Gaming Mode",
                lambda: self._avvia_azione_unica("mode", self.azione_gaming_locale),
                "btn_gaming",
                "Attiva il profilo prestazioni per il gaming",
            ),
            (
                "Balance Mode",
                lambda: self._avvia_azione_unica("mode", self.azione_bilanciato_locale),
                "btn_bilanciato",
                "Ripristina il profilo energetico bilanciato di Windows",
            ),
        ]
        for idx, (lbl_txt, cmd_fn, attr_name, tip_txt) in enumerate(btn_r1_specs):
            b = tk.Button(btn_frame, text=lbl_txt, **btn_style, command=cmd_fn)
            pad_x = (10, 2) if attr_name == "btn_gaming" else 2
            b.grid(row=0, column=idx * 2, columnspan=2, sticky="nsew", padx=pad_x, pady=(0, 3))
            self._collega_animazione_tasto(b, tooltip=tip_txt)
            if attr_name:
                setattr(self, attr_name, b)

        self.btn_win_errors = tk.Button(
            btn_frame, text="Win Errors", **btn_style,
            command=self.apri_event_viewer
        )
        self.btn_win_errors.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=2)
        self._collega_animazione_tasto(
            self.btn_win_errors,
            tooltip="Apre il Visualizzatore Eventi di Windows (errori recenti)",
        )

        self.btn_gpu_ddu = tk.Button(
            btn_frame, text="GPU DDU", **btn_style,
            command=lambda: self._avvia_azione_unica("gpu_ddu", self.azione_gpu_ddu_locale)
        )
        self.btn_gpu_ddu.grid(row=1, column=2, columnspan=2, sticky="nsew", padx=2)
        self._collega_animazione_tasto(
            self.btn_gpu_ddu,
            tooltip="Mostra stato driver GPU e guida pulizia DDU",
        )

        self.btn_winget = tk.Button(
            btn_frame, text="Winget", **btn_style,
            command=lambda: self._avvia_azione_unica("winget", self.azione_winget_locale)
        )
        self.btn_winget.grid(row=1, column=4, columnspan=2, sticky="nsew", padx=2)
        self._collega_animazione_tasto(
            self.btn_winget,
            tooltip="Gestisce pacchetti, aggiornamenti e debloat con Winget",
        )

        self.lbl_cmd_status = tk.Label(
            btn_frame, text="[ROBCO-C64 // READY]", bg="#0e1410", fg="#4a7054",
            font=("Consolas", 8), anchor="center",
        )
        self.lbl_cmd_status.grid(row=1, column=6, columnspan=2, sticky="nsew", padx=2)

        self.btn_admin = tk.Button(
            btn_frame, text="🛡 Admin", bg="#141e17", fg="#9e9e9e",
            activebackground="#1f3326", activeforeground="#ffffff",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground="#2b4a33", highlightthickness=1,
            cursor="hand2", padx=4, pady=2,
            command=self._on_click_admin
        )
        self.btn_admin.grid(row=1, column=8, columnspan=2, sticky="nsew", padx=(10, 2))
        self._collega_animazione_tasto(
            self.btn_admin,
            tooltip="Stato privilegi amministratore / Riavvia come Admin",
        )
        self._aggiorna_stato_btn_admin(tools.e_amministratore())

        self._icon_settings_gear = _crea_icona_ingranaggio(root, "#9e9e9e")
        self.btn_settings = tk.Button(
            btn_frame, text="⚙", image=self._icon_settings_gear,
            bg="#141e17", fg="#9e9e9e",
            activebackground="#1f3326", activeforeground="#ffffff",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground="#2b4a33", highlightthickness=1,
            cursor="hand2", height=18,
            command=self.apri_settings
        )
        self.btn_settings.grid(row=1, column=10, columnspan=1, sticky="nsew", padx=2)
        self._collega_animazione_tasto(
            self.btn_settings,
            hover_fg="#ffffff",
            hover_border="#9e9e9e",
            tooltip="Impostazioni app, API AI, backup e tweak Windows 11",
        )

        btn_clear = tk.Button(
            btn_frame, text="Clear", bg="#261616", fg="#ffb74d",
            activebackground="#3d2222", activeforeground="#ffd54f",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground="#4a2b2b", highlightthickness=1,
            cursor="hand2", padx=2, pady=2,
            command=self.pulisci_console
        )
        btn_clear.grid(row=1, column=11, columnspan=1, sticky="nsew", padx=2)
        self._collega_animazione_tasto(
            btn_clear,
            hover_bg="#3d2222",
            hover_fg="#ffd54f",
            hover_border="#ffb74d",
            tooltip="Pulisce la console di output",
        )

        # --- BARRA INFERIORE VERSIONI SISTEMA (ancorata in basso) ---
        footer_frame = tk.Frame(
            root, bg="#0e1410", bd=0,
            highlightbackground="#2b4a33", highlightthickness=1,
        )
        footer_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=8, pady=(2, 6))

        self.lbl_footer = tk.Label(
            footer_frame, text="Rilevamento versione Windows 11 e driver grafico...",
            bg="#0e1410", fg="#7aa885", font=("Consolas", 8), anchor="w"
        )
        self.lbl_footer.pack(fill=tk.X, padx=6, pady=3)

        # --- BARRA DI INPUT (ancorata sopra il footer) ---
        input_frame = tk.Frame(root, bg="#0b0f0c")
        input_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=8, pady=(3, 3))

        self.entry = tk.Entry(
            input_frame, bg="#141e17", fg="#d9f99d", insertbackground="#4ade80",
            font=("Consolas", 9), relief=tk.FLAT,
            highlightbackground="#2b4a33", highlightthickness=1,
        )
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=5, padx=(0, 6))
        self.entry.bind("<Return>", lambda e: self.invia_messaggio())

        self.send_btn = tk.Button(
            input_frame, text="Send", bg="#1b5e20", fg="#d9f99d",
            activebackground="#2e7d32", activeforeground="#ffffff",
            font=("Consolas", 9, "bold"), relief=tk.FLAT,
            highlightbackground="#4ade80", highlightthickness=1,
            padx=12, pady=3, command=self.invia_messaggio
        )
        self.send_btn.pack(side=tk.RIGHT)

        # --- AREA CHAT ---
        chat_container, self.chat_area, self._chat_scrollbar = ascii_ui.crea_scrolled_text_crt(
            root,
            border=True,
            height=9,
            wrap=tk.WORD,
            bg="#0e1410",
            fg="#d4f5dc",
            font=("Consolas", 9),
            state=tk.DISABLED,
            relief=tk.FLAT,
            padx=8,
            pady=6,
        )
        chat_container.pack(fill=tk.BOTH, expand=True, padx=8, pady=3)
        self.chat_area.tag_config("utente", foreground="#4fc3f7", font=("Consolas", 9, "bold"))
        self.chat_area.tag_config("agent", foreground="#4ade80", font=("Consolas", 9, "bold"))
        self.chat_area.tag_config("locale", foreground="#ffb74d", font=("Consolas", 9, "bold"))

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
                on_gaming=lambda: self._avvia_azione_unica("mode", self.azione_gaming_locale),
                on_balance=lambda: self._avvia_azione_unica("mode", self.azione_bilanciato_locale),
                on_exit=lambda: self.root.after(0, self.esci_applicazione),
            )
            self.tray.start()

        avvia_min = bool(config.START_MINIMIZED) if start_minimized is None else bool(start_minimized)
        if avvia_min:
            self.nascondi_in_tray()

        psutil.cpu_percent(interval=None)
        threading.Thread(target=self._carica_info_hw, daemon=True).start()
        threading.Thread(target=self._loop_telemetria, daemon=True).start()
        threading.Thread(target=self._controlla_aggiornamento_python_avvio, daemon=True).start()

    def _collega_animazione_tasto(
        self,
        btn: tk.Button,
        hover_bg: str = "#1f3326",
        hover_fg: str = "#d9f99d",
        hover_border: str = "#4ade80",
        tooltip: str | None = None,
    ) -> None:
        """Aggiunge animazione hover, tooltip CRT opzionale e impulso visivo al click sui pulsanti rapidi."""
        btn._crt_tooltip_text = tooltip or ""

        def _on_enter(_e):
            try:
                btn._crt_skip_release_hover = False
                btn._crt_prev_bg = btn.cget("bg")
                btn._crt_prev_fg = btn.cget("fg")
                btn._crt_prev_bd = btn.cget("highlightbackground")
                btn.config(bg=hover_bg, fg=hover_fg, highlightbackground=hover_border)
                if tooltip:
                    self._mostra_tooltip_crt(btn, tooltip, border_color=hover_border)
            except Exception:
                pass

        def _on_leave(_e):
            try:
                if hasattr(btn, "_crt_prev_bg"):
                    btn.config(
                        bg=btn._crt_prev_bg,
                        fg=btn._crt_prev_fg,
                        highlightbackground=btn._crt_prev_bd,
                    )
                if tooltip:
                    self._nascondi_tooltip_badge()
            except Exception:
                pass

        def _on_press(_e):
            try:
                if tooltip:
                    self._nascondi_tooltip_badge()
                btn.config(bg="#2e7d32" if hover_bg == "#1f3326" else hover_bg)
            except Exception:
                pass

        def _on_release(_e):
            try:
                btn.after(
                    110,
                    lambda: (
                        btn.winfo_exists()
                        and not getattr(btn, "_crt_skip_release_hover", False)
                        and btn.config(bg=hover_bg)
                    ),
                )
            except Exception:
                pass

        btn.bind("<Enter>", _on_enter, add="+")
        btn.bind("<Leave>", _on_leave, add="+")
        btn.bind("<ButtonPress-1>", _on_press, add="+")
        btn.bind("<ButtonRelease-1>", _on_release, add="+")

    def _imposta_stato_comando(self, testo: str, colore: str) -> None:
        if getattr(self, "lbl_cmd_status", None) is not None and self.root.winfo_exists():
            self.lbl_cmd_status.config(text=testo, fg=colore)

    def _avvia_azione_unica(self, chiave: str, fn) -> bool:
        """Avvia un'azione locale in background impedendo esecuzioni concorrenti sullo stesso gruppo."""
        with self._azioni_lock:
            if chiave in self._azioni_attive:
                return False
            self._azioni_attive.add(chiave)

        self._safe_after(0, self._imposta_stato_comando, f"[EXEC: {chiave.upper()}...]", "#ffb74d")

        def _runner():
            try:
                fn()
            finally:
                with self._azioni_lock:
                    self._azioni_attive.discard(chiave)
                    vuoto = len(self._azioni_attive) == 0
                if vuoto:
                    self._safe_after(0, self._imposta_stato_comando, "[ROBCO-C64 // READY]", "#4a7054")

        threading.Thread(target=_runner, daemon=True).start()
        return True

    def _safe_after(self, delay_ms: int, fn, *args):
        """Pianifica una callback sulla main thread Tk ignorando errori durante la chiusura."""
        if getattr(self, "_closing", False):
            return None
        try:
            if not self.root.winfo_exists():
                return None
            return self.root.after(delay_ms, fn, *args)
        except (tk.TclError, RuntimeError):
            return None

    def _on_root_destroy(self, event=None) -> None:
        if event is None or event.widget is self.root:
            self._cancella_timer_e_risorse()

    def _cancella_timer_e_risorse(self) -> None:
        """Arresta worker di telemetria, cancella timer `after` pendenti e rilascia risorse Tk."""
        self._closing = True
        if getattr(self, "_stop_event", None) is not None:
            self._stop_event.set()
        if getattr(self, "_telemetry_wake", None) is not None:
            self._telemetry_wake.set()
        for attr in ("_crt_wave_after_id", "_alert_after_id"):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                setattr(self, attr, None)
                try:
                    self.root.after_cancel(after_id)
                except Exception:
                    pass
        self._nascondi_tooltip_badge()
        if getattr(self, "btn_settings", None) is not None:
            try:
                if self.btn_settings.winfo_exists():
                    self.btn_settings.config(image="")
            except Exception:
                pass
        self._icon_settings_gear = None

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

    def _aggiorna_stato_btn_admin(self, is_admin: bool) -> None:
        """Aggiorna aspetto e stato del pulsante Admin (verde acceso se Admin, spento se Standard)."""
        if self.btn_admin is None:
            return
        if is_admin:
            self.btn_admin.config(
                text="🛡 Admin ●", bg="#1b5e20", fg="#d9f99d",
                activebackground="#2e7d32", activeforeground="#ffffff",
                highlightbackground="#4ade80",
            )
        else:
            self.btn_admin.config(
                text="🛡 Admin", bg="#2d2d30", fg="#9e9e9e",
                activebackground="#3e3e42", activeforeground="#ffffff",
            )

    def _on_click_admin(self) -> bool:
        """Mostra lo stato se già Admin oppure avvia il riavvio elevato con UAC."""
        if tools.e_amministratore():
            self._aggiorna_stato_btn_admin(True)
            self.aggiungi_testo(
                "Sistema",
                "PC Agent AI è già in esecuzione con privilegi di Amministratore (Zero UAC) ●.\n",
            )
            return True
        return self.riavvia_come_admin()

    def riavvia_come_admin(self) -> bool:
        """Riavvia PC Agent AI con privilegi di Amministratore (1 solo prompt UAC per tutta la sessione)."""
        params = "-m modules.agent_win11 --no-admin-auto"
        if self._window_minimized:
            params += " --minimized"
        rilascia_istanza_singola()
        try:
            ret = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, params, config.BASE_DIR, 1
            )
        except Exception as exc:
            acquisisci_istanza_singola()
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
        acquisisci_istanza_singola()
        self.aggiungi_testo("Sistema", "Riavvio come Amministratore annullato nella finestra UAC.\n")
        return False

    def esci_applicazione(self):
        """Chiude definitivamente PC Agent AI, l'icona nella System Tray e LibreHardwareMonitor."""
        self._cancella_timer_e_risorse()
        if self.tray:
            self.tray.stop()
        try:
            installer.chiudi_libre_hardware_monitor(silenzioso=False)
        except Exception:
            pass
        rilascia_istanza_singola()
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

        cached_ram_valida = None
        if getattr(tools.info_banchi_ram, "__module__", "") == "modules.tools":
            hw_cache = tools.carica_hw_cache()
            cached_ram = hw_cache.get("ram_info")
            ram_tot_match = hw_cache.get("ram_total_bytes") == int(psutil.virtual_memory().total)
            if isinstance(cached_ram, dict) and cached_ram.get("banchi"):
                self.ram_info_hw = cached_ram
                txt_cached = _formatta_banchi(cached_ram)
                self.root.after(0, lambda t=txt_cached: self.lbl_ram_banchi.config(text=t))
                if ram_tot_match:
                    cached_ram_valida = cached_ram

        def _task_ram():
            return cached_ram_valida if cached_ram_valida is not None else tools.info_banchi_ram()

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
            self.root.after(0, lambda: (self.lbl_footer.config(text=testo_footer), self._aggiorna_stato_btn_admin(is_admin)))

            gpu_info = tools.monitora_gpu()
            self._hw_info_cache = {
                "windows": info.get("windows"),
                "cpu": tools.info_cpu_nome(),
                "gpu": gpu_info.get("gpu") if isinstance(gpu_info, dict) else None,
            }
            self.agent = GeminiAgent(
                confirm_callback=self._chiedi_conferma_utente,
                hw_info=self._hw_info_cache,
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
        try:
            win_upd = tools.verifica_aggiornamento_windows_build()
            if isinstance(win_upd, dict) and win_upd.get("aggiornato") and win_upd.get("messaggio"):
                self.root.after(0, self.aggiungi_testo, "Sistema", f"{win_upd['messaggio']}\n")
        except Exception:
            pass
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

    def _chiudi_per_auto_aggiornamento(self) -> None:
        """Chiude l'app corrente (senza arrestare LHM) per consentire l'aggiornamento di .venv."""
        if self.tray:
            self.tray.stop()
        rilascia_istanza_singola()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _esegui_auto_aggiornamento_python(
        self,
        latest: str,
        url_exe: str,
        pagina: str,
        py_pronto: str | None,
    ) -> None:
        """Esegue installazione Python (se necessaria), aggiornamento esterno .venv e riavvio app."""
        target_tupla = installer._parse_version_tuple(latest)
        if not py_pronto:
            if not url_exe:
                try:
                    webbrowser.open(pagina)
                except Exception:
                    pass
                return
            self._log_sistema(
                f"Download e installazione automatica Python {latest} in corso (al termine .venv si aggiornerà da solo)...\n"
            )
            ok, msg = installer.scarica_e_avvia_installer_python(url_exe, versione=latest, attendi=True)
            self._log_sistema(f"{msg}\n")
            if not ok:
                try:
                    webbrowser.open(pagina)
                except Exception:
                    pass
                return
            py_pronto = installer.trova_python_installato(versione_min=target_tupla, base_dir=config.BASE_DIR)

        if not py_pronto:
            self._log_sistema(
                f"Python {latest} installato ma non rilevato automaticamente. Apertura {pagina}.\n"
            )
            try:
                webbrowser.open(pagina)
            except Exception:
                pass
            return

        ok_up, msg_up = installer.avvia_upgrade_venv_esterno(
            py_pronto, base_dir=config.BASE_DIR, wait_pid=os.getpid(), relaunch=True
        )
        self._log_sistema(f"{msg_up}\n")
        if ok_up:
            self.root.after(200, self._chiudi_per_auto_aggiornamento)

    def _controlla_aggiornamento_python_avvio(self) -> None:
        """Verifica in background se su python.org è disponibile una versione più recente e gestisce l'auto-aggiornamento."""
        try:
            info = installer.verifica_aggiornamento_python(timeout=6)
        except Exception:
            return
        if not isinstance(info, dict) or not info.get("aggiornamento_disponibile"):
            return

        curr = info.get("versione_corrente") or ""
        latest = info.get("ultima_versione") or ""
        pagina = info.get("pagina_url") or installer.PYTHON_DOWNLOADS_PAGE
        url_exe = info.get("installer_url") or ""

        self._log_sistema(
            f"Aggiornamento Python disponibile: in uso Python {curr} → disponibile Python {latest} ({pagina}).\n"
        )
        if self._window_minimized:
            return

        target_tupla = installer._parse_version_tuple(latest)
        py_pronto = installer.trova_python_installato(versione_min=target_tupla, base_dir=config.BASE_DIR)
        if py_pronto:
            prompt = (
                f"Python {latest} è già installato sul PC (PC Agent AI sta ancora usando Python {curr}).\n\n"
                "Vuoi aggiornare automaticamente l'ambiente '.venv' e riavviare l'app adesso?"
            )
        else:
            prompt = (
                f"È disponibile una nuova versione ufficiale di Python: Python {latest} "
                f"(versione attualmente in uso: {curr}).\n\n"
                "Vuoi scaricare e installare Python, aggiornare automaticamente '.venv' e riavviare PC Agent AI?"
            )

        if not self._chiedi_conferma_utente("Aggiornamento Python disponibile", prompt):
            self._log_sistema(
                f"Aggiornamento Python {latest} rimandato ○. Puoi scaricarlo in qualsiasi momento da {pagina}.\n"
            )
            return

        self._esegui_auto_aggiornamento_python(latest, url_exe, pagina, py_pronto)

    def _aggiorna_barra_gaming_async(self):
        """Aggiorna la griglia di stato Gaming (FPS Cap, Timer, Standby, Servizi, HAGS, DLDSR, PhysX, VBS) in modo non bloccante."""
        stato_g = tools.stato_ottimizzazioni_gaming()
        self.root.after(0, self._aggiorna_stato_gaming_ui, stato_g["testo_barra"], stato_g["colore"], stato_g.get("badges"))

    def _aggiorna_stato_gaming_ui(self, testo: str, colore: str, badges: list | None = None):
        if badges:
            if self.lbl_gaming_status is not None:
                self.lbl_gaming_status.grid_remove()
            cat_accents = {
                "fps": "#ffb74d", "dldsr": "#ffb74d", "physx": "#ffb74d", "nv_tuning": "#ffb74d",
                "timer": "#4fc3f7", "standby": "#4fc3f7", "servizi": "#4fc3f7", "net_tuning": "#4fc3f7",
                "hags": "#4ade80", "vbs": "#4ade80", "lhm": "#4ade80", "win_gaming": "#4ade80", "ports": "#4ade80",
            }
            for idx, b in enumerate(badges):
                bid = b["id"]
                r, c = divmod(idx, 3)
                bg_col = b.get("bg", "#141e17")
                fg_col = b.get("fg", colore)
                attivo = bool(b.get("attivo", bg_col == "#1a2b1d"))
                tooltip = b.get("tooltip") or tools.GAMING_BADGE_TOOLTIPS.get(bid, "")
                accent = cat_accents.get(bid, "#4ade80") if attivo else "#3d4a40"
                border_col = "#2b4a33" if attivo else "#263029"
                self.gaming_badge_meta[bid] = {
                    "bg": bg_col, "fg": fg_col, "attivo": attivo, "tooltip": tooltip
                }
                lbl = self.gaming_badges.get(bid)
                if lbl is None:
                    card = tk.Frame(
                        self.gaming_grid_frame,
                        bg=bg_col,
                        highlightbackground=border_col,
                        highlightthickness=1,
                    )
                    card.grid(row=r, column=c, sticky="ew", padx=2, pady=1)
                    bar = tk.Frame(card, bg=accent, width=3)
                    bar.pack(side=tk.LEFT, fill=tk.Y)
                    lbl = tk.Label(
                        card,
                        text=b["testo"], bg=bg_col, fg=fg_col,
                        font=("Consolas", 8, "bold"), padx=6, pady=2, anchor="w",
                        bd=0, relief=tk.FLAT, cursor="hand2",
                    )
                    lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
                    lbl._crt_card = card
                    lbl._crt_bar = bar
                    lbl.bind("<Enter>", lambda _e, b_id=bid, w=lbl: self._on_gaming_badge_enter(b_id, w))
                    lbl.bind("<Leave>", lambda _e, b_id=bid, w=lbl: self._on_gaming_badge_leave(b_id, w))
                    lbl.bind("<Button-1>", lambda _e, b_id=bid: self._on_gaming_badge_click(b_id))
                    self.gaming_badges[bid] = lbl
                    self._gaming_badge_rendered[bid] = (b["testo"], bg_col, fg_col)
                else:
                    stato_vis = (b["testo"], bg_col, fg_col)
                    if self._gaming_badge_rendered.get(bid) != stato_vis:
                        lbl.config(text=b["testo"], bg=bg_col, fg=fg_col)
                        if getattr(lbl, "_crt_card", None) is not None:
                            lbl._crt_card.config(bg=bg_col, highlightbackground=border_col)
                        if getattr(lbl, "_crt_bar", None) is not None:
                            lbl._crt_bar.config(bg=accent)
                        self._gaming_badge_rendered[bid] = stato_vis
            self._aggiorna_onda_crt_slot(len(badges))
        else:
            if self.lbl_gaming_status is not None:
                self.lbl_gaming_status.grid(row=0, column=0, sticky="w", padx=4)
                self.lbl_gaming_status.config(text=testo, fg=colore)

    def _aggiorna_onda_crt_slot(self, num_badges: int) -> None:
        """Posiziona un oscilloscopio CRT a onda fitta nello spazio vuoto dell'ultima riga badge."""
        rem = num_badges % 3
        if rem == 0:
            if self._crt_wave_canvas is not None:
                self._crt_wave_canvas.grid_remove()
            if self._crt_wave_after_id is not None:
                try:
                    self.root.after_cancel(self._crt_wave_after_id)
                except Exception:
                    pass
                self._crt_wave_after_id = None
            return

        last_row = num_badges // 3
        span = 3 - rem
        if self._crt_wave_canvas is None:
            self._crt_wave_canvas = tk.Canvas(
                self.gaming_grid_frame,
                height=19,
                bg="#0e1410",
                bd=0,
                highlightbackground="#2b4a33",
                highlightthickness=1,
            )
        self._crt_wave_canvas.grid(row=last_row, column=rem, columnspan=span, sticky="ew", padx=2, pady=1)
        if self._crt_wave_after_id is None:
            self._tick_onda_crt()

    def _tick_onda_crt(self) -> None:
        """Anima l'onda sinusoidale fitta stile oscilloscopio Pip-Boy/C64 nel Canvas."""
        self._crt_wave_after_id = None
        cv = self._crt_wave_canvas
        if cv is None or not self.root.winfo_exists() or not cv.winfo_ismapped():
            return
        if not self._window_minimized:
            w = max(cv.winfo_width(), 180)
            h = max(cv.winfo_height(), 19)
            mid_y = h / 2.0
            amp = max(3.5, (h / 2.0 - 2.5) * self._crt_wave_amp)
            cv.delete("all")
            cv.create_line(0, mid_y, w, mid_y, fill="#1d3022", width=1)
            pts: list[float] = []
            step = 3
            freq = 0.24
            for x in range(0, w + step, step):
                y = mid_y + amp * math.sin(x * freq - self._crt_wave_phase)
                pts.extend((x, y))
            if len(pts) >= 4:
                cv.create_line(*pts, fill="#4ade80", width=1.4, smooth=True)
            self._crt_wave_phase = (self._crt_wave_phase + 0.45) % (2 * math.pi)
        self._crt_wave_after_id = self._safe_after(80, self._tick_onda_crt)

    def _on_gaming_badge_enter(self, bid: str, widget: tk.Widget):
        meta = self.gaming_badge_meta.get(bid, {})
        hover_bg = "#243d28" if meta.get("attivo") else "#263029"
        try:
            widget.config(bg=hover_bg)
            if getattr(widget, "_crt_card", None) is not None:
                widget._crt_card.config(bg=hover_bg, highlightbackground="#4ade80")
        except Exception:
            pass
        self._mostra_tooltip_badge(bid, widget)

    def _on_gaming_badge_leave(self, bid: str, widget: tk.Widget):
        meta = self.gaming_badge_meta.get(bid, {})
        base_bg = meta.get("bg", "#141e17")
        border_col = "#2b4a33" if meta.get("attivo") else "#263029"
        try:
            widget.config(bg=base_bg)
            if getattr(widget, "_crt_card", None) is not None:
                widget._crt_card.config(bg=base_bg, highlightbackground=border_col)
        except Exception:
            pass
        self._nascondi_tooltip_badge()

    def _mostra_tooltip_crt(
        self, widget: tk.Widget, testo: str, border_color: str = "#2b4a33"
    ) -> None:
        """Mostra un tooltip CRT ancorato al widget passato."""
        self._nascondi_tooltip_badge()
        if not testo:
            return
        try:
            tip = tk.Toplevel(self.root)
            tip.wm_overrideredirect(True)
            tip.configure(bg=border_color)
            lbl = tk.Label(
                tip, text=testo, bg="#0e1410", fg="#d4f5dc",
                font=("Consolas", 8), justify=tk.LEFT, wraplength=320,
                padx=8, pady=5,
            )
            lbl.pack(padx=1, pady=1)
            tip.update_idletasks()
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            tip_w = tip.winfo_reqwidth()
            tip_h = tip.winfo_reqheight()
            if x + tip_w > screen_w - 12:
                x = max(8, screen_w - tip_w - 12)
            if y + tip_h > screen_h - 12:
                y = max(8, widget.winfo_rooty() - tip_h - 4)
            tip.wm_geometry(f"+{x}+{y}")
            self._badge_tooltip_win = tip
        except Exception:
            self._badge_tooltip_win = None

    def _mostra_tooltip_badge(self, bid: str, widget: tk.Widget):
        testo = self.gaming_badge_meta.get(bid, {}).get("tooltip") or tools.GAMING_BADGE_TOOLTIPS.get(bid, "")
        if not testo:
            self._nascondi_tooltip_badge()
            return
        self._mostra_tooltip_crt(widget, f"{testo}\n[CLICK TO TOGGLE]")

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

    def _toggle_badge_fps(self, _is_admin: bool) -> tuple[str, bool]:
        ok_frl, frl_val = tools._nvapi_drs_frl_fps("get")
        if ok_frl and isinstance(frl_val, int) and frl_val > 0:
            return tools.disattiva_fps_cap_gaming().get("messaggio", ""), False
        res = tools.applica_fps_cap_gaming()
        return res.get("messaggio") or "Impossibile attivare il Limite FPS NVIDIA (NVAPI non disponibile).", False

    def _toggle_badge_nv_tuning(self, _is_admin: bool) -> tuple[str, bool]:
        if tools.stato_tuning_nvidia_gaming().get("attivo"):
            return tools.disattiva_tuning_nvidia_gaming().get("messaggio", ""), False
        res = tools.applica_tuning_nvidia_gaming()
        return res.get("messaggio") or "Impossibile attivare il Tuning NVIDIA (NVAPI non disponibile).", False

    def _toggle_badge_timer(self, _is_admin: bool) -> tuple[str, bool]:
        if tools._TIMER_RES_ACTIVE:
            res = tools.imposta_timer_resolution_gaming(False)
            return (res.get("messaggio") or "Timer Resolution ripristinata ○.").strip(), False
        res = tools.imposta_timer_resolution_gaming(True)
        return (res.get("messaggio") or "Impossibile modificare la Timer Resolution.").strip(), False

    def _toggle_badge_standby(self, _is_admin: bool) -> tuple[str, bool]:
        if tools.e_amministratore():
            return tools.pulisci_standby_list_ram(consenti_uac=False).get("messaggio", ""), False
        if self._chiedi_conferma_utente(
            "Vuoi svuotare ora la Standby List RAM (stile ISLC) per liberare cache memoria?\n\n"
            "Richiederà conferma UAC (User Account Control / permessi Admin)."
        ):
            return tools.pulisci_standby_list_ram(consenti_uac=True).get("messaggio", ""), True
        return "Pulizia Standby List RAM annullata dall'utente.", False

    def _toggle_badge_svc(self, is_admin: bool) -> tuple[str, bool]:
        stato_g = tools.stato_ottimizzazioni_gaming()
        in_pausa = stato_g.get("servizi_in_pausa", [])
        attivi = stato_g.get("servizi_attivi", [])
        if attivi:
            if is_admin or self._chiedi_conferma_utente(
                f"Vuoi mettere in pausa i servizi background Windows ({', '.join(attivi)}) "
                "per ridurre picchi disco e CPU?\n\nRichiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                return tools.pausa_servizi_gaming(attivi), not is_admin
            return "Pausa servizi background annullata dall'utente.", False
        if in_pausa:
            if is_admin or self._chiedi_conferma_utente(
                f"Vuoi riavviare i servizi background Windows in pausa ({', '.join(in_pausa)})?\n\n"
                "Richiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                return tools.riavvia_servizi_gaming(in_pausa), not is_admin
            return "Riavvio servizi background annullato dall'utente.", False
        return "Nessun servizio background gestibile rilevato.", False

    def _toggle_badge_hags(self, is_admin: bool) -> tuple[str, bool]:
        hags_on = tools._leggi_hags_attivo()
        stato_str = "ON" if hags_on is True else "OFF"
        verbo = "disattivarlo" if hags_on is True else "attivarlo"
        nota_uac = "" if is_admin else "conferma UAC (User Account Control) e "
        prompt = (
            f"HAGS (Hardware-Accelerated GPU Scheduling) è attualmente {stato_str}.\n\n"
            f"Vuoi {verbo}? Richiederà {nota_uac}un riavvio del PC."
        )
        if not self._chiedi_conferma_utente(prompt):
            azione_ann = "Disattivazione" if hags_on is True else "Attivazione"
            return f"{azione_ann} HAGS annullata dall'utente.", False
        msg = tools.disabilita_hags() if hags_on is True else tools.abilita_hags()
        return msg, not is_admin

    def _toggle_badge_dldsr(self, _is_admin: bool) -> tuple[str, bool]:
        if tools.apri_pannello_nvidia():
            return (
                "Pannello di Controllo NVIDIA aperto: vai su 'Gestisci impostazioni 3D' > 'Fattori DSR' "
                "per attivare o disattivare DLDSR (1.78x DL / 2.25x DL)."
            ), False
        return "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Gestisci impostazioni 3D' > 'Fattori DSR'.", False

    def _toggle_badge_physx(self, _is_admin: bool) -> tuple[str, bool]:
        if tools.apri_pannello_nvidia():
            return (
                "Pannello di Controllo NVIDIA aperto: vai su 'Configura Surround, PhysX' "
                "per impostare la GPU NVIDIA dedicata o tornare su 'Selezione automatica'."
            ), False
        return "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Configura Surround, PhysX'.", False

    def _toggle_badge_vbs(self, _is_admin: bool) -> tuple[str, bool]:
        if tools.apri_isolamento_core_windows():
            return (
                "Sicurezza di Windows > Isolamento core aperto: attiva o disattiva 'Integrità della memoria' "
                "(richiede riavvio del PC)."
            ), False
        return "Impossibile aprire automaticamente Isolamento core: vai in Sicurezza di Windows > Sicurezza dispositivi > Isolamento core.", False

    def _toggle_badge_lhm(self, is_admin: bool) -> tuple[str, bool]:
        lhm_sec = tools.stato_sicurezza_lhm()
        if lhm_sec.get("protetto_firewall"):
            if is_admin or self._chiedi_conferma_utente(
                "La porta 8085 di LibreHardwareMonitor è attualmente bloccata dalla LAN via Windows Firewall.\n\n"
                "Vuoi rimuovere la regola Firewall? Richiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                return tools.sblocca_lhm_da_lan(), not is_admin
            return "Rimozione regola Firewall LHM annullata dall'utente.", False
        if is_admin or self._chiedi_conferma_utente(
            "Creare una regola Windows Firewall (richiederà UAC — User Account Control) per bloccare l'accesso esterno (LAN) "
            "alla porta 8085 di LibreHardwareMonitor?\n\nPC Agent AI continuerà a funzionare normalmente su localhost."
        ):
            return tools.blocca_lhm_da_lan(), not is_admin
        return "Creazione regola Firewall LHM annullata dall'utente.", False

    def _toggle_badge_net(self, is_admin: bool) -> tuple[str, bool]:
        if tools.stato_ottimizzazione_rete().get("attivo"):
            if is_admin or self._chiedi_conferma_utente(
                "Net Tuning (No Network Throttling + Nagle OFF + NIC Power Saving OFF) è attivo.\n\n"
                "Vuoi ripristinare le impostazioni di rete Windows predefinite? "
                "Richiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                return tools.ripristina_ottimizzazione_rete(), not is_admin
            return "Ripristino Net Tuning annullato dall'utente.", False
        if is_admin or self._chiedi_conferma_utente(
            "Vuoi attivare Net Tuning per stabilizzare il ping ed eliminare il Network Throttling?\n\n"
            "- NetworkThrottlingIndex = OFF (0xFFFFFFFF)\n"
            "- SystemResponsiveness = 0\n"
            "- Algoritmo di Nagle OFF (TCPNoDelay + TcpAckFrequency)\n"
            "- Risparmio energetico / EEE scheda di rete OFF\n\n"
            "Richiederà 1 conferma UAC (User Account Control) ed è completamente reversibile."
        ):
            return tools.attiva_ottimizzazione_rete(), not is_admin
        return "Attivazione Net Tuning annullata dall'utente.", False

    def _toggle_badge_win_gaming(self, is_admin: bool) -> tuple[str, bool]:
        st_wg = tools.stato_win_gaming_tuning()
        msi_txt = st_wg.get("msi_riepilogo") or "N/D"
        mpo_txt = "OFF (disabilitato)" if st_wg.get("mpo_disabilitato") else "ON (default Windows)"
        if st_wg.get("attivo"):
            if is_admin or self._chiedi_conferma_utente(
                f"Win Gaming Tuning è attivo (MMCSS Tasks\\Games + CPU Core Parking OFF + GameDVR OFF).\n"
                f"Stato MPO: {mpo_txt} | {msi_txt}\n\n"
                "Vuoi ripristinare i valori Windows predefiniti? Richiederà 1 conferma UAC."
            ):
                return tools.ripristina_win_gaming_tuning(), not is_admin
            return "Ripristino Win Gaming Tuning annullato dall'utente.", False
        if is_admin or self._chiedi_conferma_utente(
            "Vuoi attivare Win Gaming Tuning per ridurre micro-stutter e migliorare gli 1% low?\n\n"
            "- MMCSS Tasks\\Games: GPU Priority=8, Priority=6, Scheduling/SFIO=High\n"
            "- CPU Core Parking OFF (CPMINCORES = 100%)\n"
            "- GameDVR / Xbox Game Bar background capture OFF\n"
            f"- Stato attuale MPO: {mpo_txt} | {msi_txt}\n\n"
            "Richiederà 1 conferma UAC ed è completamente reversibile."
        ):
            return tools.attiva_win_gaming_tuning(), not is_admin
        return "Attivazione Win Gaming Tuning annullata dall'utente.", False

    def _toggle_badge_ports(self, is_admin: bool) -> tuple[str, bool]:
        scan = tools.scansiona_porte_inutilizzate()
        if scan.get("testo"):
            self._log_sistema(scan["testo"] + "\n")
        sicuri = scan.get("sicuri_attivi") or []
        if sicuri:
            elenco = "\n".join(f"- {d['nome']} ({d['categoria']})" for d in sicuri)
            nota_priv = (
                "Verrà eseguito con privilegi Admin (zero UAC)."
                if is_admin
                else "Richiederà 1 conferma UAC (User Account Control)."
            )
            if self._chiedi_conferma_utente(
                f"Trovate {len(sicuri)} porte/controller inutilizzati disabilitabili in sicurezza:\n\n"
                f"{elenco}\n\n"
                f"{nota_priv} Tutte le modifiche sono 100% reversibili."
            ):
                return tools.disabilita_porte_inutilizzate(), not is_admin
            return "Disabilitazione porte HW annullata dall'utente.", False

        gestiti = scan.get("disabilitati_gestiti") or []
        if gestiti:
            elenco = "\n".join(f"- {d['nome']} ({d['instance_id']})" for d in gestiti)
            if is_admin or self._chiedi_conferma_utente(
                f"Sono disabilitati {len(gestiti)} dispositivi hardware gestiti:\n\n"
                f"{elenco}\n\n"
                "Vuoi riabilitarli (ripristino 1-click)? Richiederà 1 conferma UAC."
            ):
                return tools.ripristina_porte_inutilizzate(), not is_admin
            return "Ripristino porte HW annullato dall'utente.", False

        return "Nessuna porta o controller sicuro inutilizzato da disabilitare su questa scheda madre ●.", False

    def _toggle_gaming_badge(self, bid: str):
        """Attiva o disattiva la singola ottimizzazione cliccata sulla barra Gaming."""
        handlers = {
            "fps": self._toggle_badge_fps,
            "nv_tuning": self._toggle_badge_nv_tuning,
            "timer": self._toggle_badge_timer,
            "standby": self._toggle_badge_standby,
            "svc": self._toggle_badge_svc,
            "hags": self._toggle_badge_hags,
            "dldsr": self._toggle_badge_dldsr,
            "physx": self._toggle_badge_physx,
            "vbs": self._toggle_badge_vbs,
            "lhm": self._toggle_badge_lhm,
            "net": self._toggle_badge_net,
            "win_gaming": self._toggle_badge_win_gaming,
            "ports": self._toggle_badge_ports,
        }
        handler = handlers.get(bid)
        if handler is None:
            return
        msg, uac_refresh = handler(tools.e_amministratore())
        tools.invalida_cache_stato_gaming()
        if msg:
            self.root.after(0, self.aggiungi_testo, "Sistema", f"{msg}\n")
        self._aggiorna_barra_gaming_async()
        if uac_refresh:
            self.root.after(1500, lambda: threading.Thread(target=self._aggiorna_barra_gaming_async, daemon=True).start())
            self.root.after(4000, lambda: threading.Thread(target=self._aggiorna_barra_gaming_async, daemon=True).start())

    def _chiedi_conferma_utente(self, messaggio_o_titolo: str, messaggio: str | None = None) -> bool:
        """Mostra un popup nativo sul thread GUI per confermare azioni sensibili (supporta 1 o 2 argomenti)."""
        titolo = "Conferma azione — PC Agent AI" if messaggio is None else messaggio_o_titolo
        corpo = messaggio_o_titolo if messaggio is None else messaggio
        if threading.current_thread() is threading.main_thread():
            return messagebox.askyesno(titolo, corpo, parent=self.root)
        risultato = {"ok": False}
        done = threading.Event()

        def _apri_dialog():
            try:
                risultato["ok"] = messagebox.askyesno(titolo, corpo, parent=self.root)
            finally:
                done.set()

        self.root.after(0, _apri_dialog)
        done.wait()
        return risultato["ok"]

    def _imposta_stato_modalita(self, modalita):
        _active_amber = dict(
            bg="#5c3d00", fg="#fff3cd", highlightbackground="#ffb74d",
            activebackground="#7a5200", activeforeground="#ffffff",
        )
        _inactive_green = dict(
            bg="#141e17", fg="#b8f2c2", highlightbackground="#2b4a33",
            activebackground="#243d28", activeforeground="#d9f99d",
        )
        def _applica_stile_mode(btn, text: str, stile: dict) -> None:
            btn.config(text=text, **stile)
            btn._crt_skip_release_hover = True
            btn._crt_prev_bg = stile["bg"]
            btn._crt_prev_fg = stile["fg"]
            btn._crt_prev_bd = stile["highlightbackground"]

        if modalita == "gaming":
            self._in_gaming_mode = True
            _applica_stile_mode(self.btn_gaming, "Gaming Mode ●", _active_amber)
            _applica_stile_mode(self.btn_bilanciato, "Balance Mode", _inactive_green)
            self._telemetry_interval = config.TELEMETRY_INTERVAL_GAMING
            tools.imposta_priorita_processo_corrente(True)
            self._telemetry_wake.set()
        elif modalita == "bilanciato":
            self._in_gaming_mode = False
            _applica_stile_mode(self.btn_gaming, "Gaming Mode", _inactive_green)
            _applica_stile_mode(self.btn_bilanciato, "Balance Mode ●", _active_amber)
            self._telemetry_interval = config.TELEMETRY_INTERVAL_NORMAL
            tools.imposta_priorita_processo_corrente(False)
            self._telemetry_wake.set()

    def _log_sistema(self, testo: str) -> None:
        """Accoda in modo thread-safe un messaggio informativo sul canale Sistema della GUI."""
        self.root.after(0, self.aggiungi_testo, "Sistema", testo)

    def _inizializza_mappa_dischi_telemetria(self) -> tuple[list[str], dict, dict]:
        """Carica la mappa iniziale lettere -> PhysicalDriveX usando la cache valida se disponibile."""
        lettere_correnti = tools.elenca_lettere_dischi()
        mappa_reale = getattr(tools.mappa_info_dischi_fisici, "__module__", "") == "modules.tools"
        if mappa_reale:
            mappa_info = tools.mappa_info_dischi_fisici(lettere=lettere_correnti, usa_cache=True)
            self.dischi_info_hw = dict(mappa_info)
            cached_boot = tools.carica_hw_cache().get("boot_time")
            try:
                curr_boot = int(psutil.boot_time())
            except Exception:
                curr_boot = None
            cache_valida = (
                bool(mappa_info)
                and all(lettera in mappa_info for lettera in lettere_correnti)
                and cached_boot is not None
                and curr_boot is not None
                and cached_boot == curr_boot
            )

            def _refresh_dischi_bg():
                nuovi_info = tools.mappa_info_dischi_fisici(usa_cache=False)
                if nuovi_info:
                    self.dischi_info_hw = nuovi_info
                    self._telemetry_wake.set()

            if not cache_valida:
                threading.Thread(target=_refresh_dischi_bg, daemon=True).start()
        else:
            mappa_info = tools.mappa_info_dischi_fisici()
            self.dischi_info_hw = mappa_info

        mappa_dischi = {k: v["drive"] for k, v in mappa_info.items() if v.get("drive")} or tools.mappa_dischi_fisici()
        return lettere_correnti, mappa_info, mappa_dischi

    def _gestisci_boost_background_gaming(self) -> None:
        """Applica l'auto-boost sui processi di gioco e il throttle dinamico CPU/RAM in un unico pass psutil."""
        if not (self._in_gaming_mode and bool(getattr(config, "GAMING_AUTO_GAME_BOOST", True))):
            return
        real_boost = getattr(tools.applica_boost_processi_gioco, "__module__", "") == "modules.win_gaming_tuning"
        real_dyn = getattr(tools.ottimizza_cpu_background_dinamico, "__module__", "") == "modules.win_gaming_tuning"
        snap = None
        if real_boost and real_dyn:
            try:
                snap = tools.cattura_snapshot_processi()
            except Exception:
                snap = None
        try:
            res_boost = (
                tools.applica_boost_processi_gioco(True, processi_snapshot=snap)
                if snap is not None
                else tools.applica_boost_processi_gioco(True)
            )
            if res_boost.get("nuovi") and res_boost.get("messaggio"):
                self._log_sistema(f"{res_boost['messaggio']}\n")
        except Exception:
            pass
        try:
            res_dyn = (
                tools.ottimizza_cpu_background_dinamico(True, processi_snapshot=snap)
                if snap is not None
                else tools.ottimizza_cpu_background_dinamico(True)
            )
            if res_dyn.get("nuovi") and res_dyn.get("messaggio"):
                self._log_sistema(f"{res_dyn['messaggio']}\n")
        except Exception:
            pass

    @staticmethod
    def _costruisci_voce_disco(
        lettera: str,
        salute: dict,
        disk_usage_cache: dict,
        mappa_dischi: dict,
        curr_io: dict,
        prev_io: dict,
        dt: float,
        aggiorna_lenti: bool,
    ) -> tuple[str, list[tuple[str, str]], str]:
        """Costruisce segmenti colorati e colore riepilogo per una singola unità disco."""
        base_col = "#ce93d8"
        crit_col = "#ff5252"
        warn_col = "#ffb74d"
        stato_h = salute.get("stato", "Unknown")
        temp_str = salute.get("temperatura_c", "N/D")
        health_tag = salute.get("etichetta_breve", "")
        try:
            if aggiorna_lenti or lettera not in disk_usage_cache:
                disk_usage_cache[lettera] = psutil.disk_usage(f"{lettera}:\\")
            uso = disk_usage_cache[lettera]
            liberi = round(uso.free / (1024**3), 0)
            avviso = " [!]" if uso.percent >= config.DISK_CRIT else ""
            uso_col = _soglia_colore(uso.percent, config.DISK_WARN, config.DISK_CRIT, base_col)
            segs = [
                (f"{lettera}: {ascii_ui.simbolo_telemetria_crt('disk')} ", base_col),
                (f"{uso.percent}%{avviso}", uso_col),
                (f" ({int(liberi)}GB)", base_col),
            ]
            if temp_str and temp_str != "N/D":
                t_warn = " [!]" if salute.get("temp_alta") else ""
                t_col = crit_col if salute.get("temp_critica") else (warn_col if salute.get("temp_alta") else base_col)
                segs.extend([(" | ", base_col), (f"{temp_str}{t_warn}", t_col)])
            if health_tag and health_tag != "Unknown":
                h_col = crit_col if stato_h == "Bad" else (warn_col if stato_h == "Caution" else base_col)
                segs.extend([(" | ", base_col), (health_tag, h_col)])
            if uso.percent >= config.DISK_CRIT or stato_h == "Bad" or salute.get("temp_critica"):
                colore = crit_col
            elif uso.percent >= config.DISK_WARN or stato_h == "Caution" or salute.get("temp_alta"):
                colore = warn_col
            else:
                colore = base_col
        except Exception:
            segs = [(f"{lettera}: N/D", base_col)]
            colore = base_col

        drive_fisico = mappa_dischi.get(lettera)
        if drive_fisico and drive_fisico in curr_io and drive_fisico in prev_io:
            r_mb = round((curr_io[drive_fisico].read_bytes - prev_io[drive_fisico].read_bytes) / dt / (1024 * 1024), 1)
            w_mb = round((curr_io[drive_fisico].write_bytes - prev_io[drive_fisico].write_bytes) / dt / (1024 * 1024), 1)
            segs.append((f" | R {r_mb}/W {w_mb} MB/s", base_col))
        return lettera, segs, colore

    @staticmethod
    def _costruisci_segmenti_cpu_gpu(
        cpu: float,
        sensori_lhm: dict,
        gpu: dict,
        ciclo: int = 0,
    ) -> tuple[list[tuple[str, str]], str, list[tuple[str, str]], str, str]:
        """Compone segmenti e colori per CPU e GPU e restituisce anche cpu_watt."""
        ok_col = "#81c784"
        cpu_temp = sensori_lhm["temperatura_c"]
        cpu_temp_num = sensori_lhm.get("temperatura_num")
        if cpu_temp_num is None:
            cpu_temp_num = _estrai_numero_float(cpu_temp)
        cpu_watt = sensori_lhm["potenza_w"]
        ventole = sensori_lhm["ventole_rpm"]
        cpu_rotor = ascii_ui.rotore_ventola_crt(ciclo, " ".join(ventole[:3]) if ventole else None)
        ventole_str = f" | {cpu_rotor} {' '.join(ventole[:3])}" if ventole else ""

        cpu_color = _colore_cpu_telemetria(cpu, cpu_temp_num)
        cpu_load_col = _soglia_colore(cpu, config.CPU_WARN, config.CPU_CRIT, ok_col)
        cpu_temp_col = _soglia_colore(cpu_temp_num, config.CPU_WARN, config.CPU_CRIT, ok_col)
        cpu_bar_segs = ascii_ui.mini_barra_crt_segmenti(cpu, cpu_load_col, width=6)
        cpu_temp_ind = ascii_ui.indicatore_temp_crt(cpu_temp_num, config.CPU_WARN, config.CPU_CRIT)
        cpu_segs = [
            (f"CPU: {ascii_ui.simbolo_telemetria_crt('cpu')} {cpu}% ", cpu_load_col),
            *cpu_bar_segs,
            (" | ", ok_col),
            (f"{cpu_temp} {cpu_temp_ind}", cpu_temp_col),
            (f" | {cpu_watt}{ventole_str}", ok_col),
        ]

        if "errore" in gpu:
            gpu_color = "#ff5252"
            gpu_segs = [(f"GPU N/D ({gpu['errore'][:45]})", gpu_color)]
        else:
            temp_num = gpu["temperatura_num"]
            gpu_nome = gpu["gpu"].replace("NVIDIA GeForce ", "").strip()
            gpu_color = _soglia_colore(temp_num, config.GPU_TEMP_WARN, config.GPU_TEMP_CRIT, ok_col)
            gpu_load_num = _estrai_numero_float(gpu.get("utilizzo_percent"))
            gpu_load_col = _soglia_colore(gpu_load_num, 85, 97, ok_col)
            gpu_bar_segs = ascii_ui.mini_barra_crt_segmenti(gpu_load_num, gpu_load_col, width=6)
            gpu_temp_ind = ascii_ui.indicatore_temp_crt(temp_num, config.GPU_TEMP_WARN, config.GPU_TEMP_CRIT)
            gpu_rotor = ascii_ui.rotore_ventola_crt(ciclo, gpu.get("ventola_percent"))
            gpu_segs = [
                (f"{gpu_nome}: {gpu['utilizzo_percent']} ", gpu_load_col),
                *gpu_bar_segs,
                (" | ", ok_col),
                (f"{gpu['temperatura_c']} {gpu_temp_ind}", gpu_color),
                (
                    f" | VRAM: {gpu['vram_usata_mb']}/{gpu['vram_totale_mb']} MB | "
                    f"{gpu['consumo_watt']} | Fan: {gpu['ventola_percent']} {gpu_rotor} | {gpu['clock_mhz']}",
                    ok_col,
                ),
            ]
        return cpu_segs, cpu_color, gpu_segs, gpu_color, cpu_watt

    @staticmethod
    def _costruisci_segmenti_rete(
        rete: dict,
        curr_net: dict,
        prev_net: dict,
        dt: float,
        ultimo_ping: str,
        ultimo_ping_ms: float | None,
    ) -> tuple[list[tuple[str, str]], str]:
        """Compone i segmenti e il colore della barra Rete."""
        nome_nic = rete["nome"]
        if nome_nic == "Offline":
            net_color = "#ff5252"
            return [("Rete: Offline", net_color)], net_color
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
            (f"Rete {ascii_ui.simbolo_telemetria_crt('net')} ({nome_nic}{link_str} | {rete['ip']}): ↓ {dl_str} | ↑ {ul_str} | ", "#4db6ac"),
            (f"Ping: {ultimo_ping}", net_color),
        ]
        return net_segs, net_color

    def _costruisci_segmenti_psu(
        self,
        cpu_watt: str,
        gpu: dict,
        mappa_info: dict,
        num_ventole: int,
    ) -> tuple[list[tuple[str, str]], str]:
        """Compone i segmenti stimati del carico PSU aggiornando il picco di sessione."""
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
            num_ventole=num_ventole,
            picco_precedente_w=self._psu_peak_w,
        )
        self._psu_peak_w = psu_info["picco_w"]
        self._psu_last_pct = float(psu_info["carico_pct"])
        self._psu_last_col = psu_info["colore"]
        cpu_s = f"{round(psu_info['cpu_w'])}W" if psu_info["cpu_w"] is not None else "--"
        gpu_s = f"{round(psu_info['gpu_w'])}W" if psu_info["gpu_w"] is not None else "--"
        picco_col = _soglia_colore(psu_info["picco_pct"], 75.0, 90.0, "#ffd54f")
        psu_segs = [
            ("PSU: ", "#ffd54f"),
            (f"{ascii_ui.simbolo_fulmine_crt()} ", "#ffd54f"),
            (f"~{round(psu_info['totale_w'])} W / {psu_info['psu_wattage']} W ({round(psu_info['carico_pct'])}%)", psu_info["colore"]),
            (f" | CPU {cpu_s} + GPU {gpu_s} + Sys {round(psu_info['sys_w'])}W | ", "#ffd54f"),
            (f"Picco: {round(psu_info['picco_w'])} W", picco_col),
        ]
        return psu_segs, psu_info["colore"]

    def _aggiorna_icona_wifi(self, colore: str) -> None:
        """Disegna l'icona Wi-Fi CRT accanto al ping, modulando archi e colore in base alla latenza."""
        cv = getattr(self, "_net_wifi_canvas", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            col = colore or "#4db6ac"
            dim = "#3d5e46"
            if col == "#ff5252":
                c1, c2, c3 = col, dim, dim
            elif col == "#ffb74d":
                c1, c2, c3 = col, col, dim
            else:
                c1, c2, c3 = col, col, col
            cv.delete("all")
            cv.create_arc(1, 1, 13, 13, start=45, extent=90, style=tk.ARC, outline=c3, width=1.2)
            cv.create_arc(3, 3.5, 11, 12.5, start=45, extent=90, style=tk.ARC, outline=c2, width=1.2)
            cv.create_arc(5, 6, 9, 12, start=45, extent=90, style=tk.ARC, outline=c1, width=1.2)
            cv.create_oval(6, 9, 8, 11, fill=col, outline=col)
        except Exception:
            pass

    def _aggiorna_batteria_psu(self, carico_percent: float, colore: str) -> None:
        """Disegna la batteria di margine PSU (regola inversa: 100% - carico, piena e verde a basso carico)."""
        cv = getattr(self, "_psu_battery_canvas", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            carico = max(0.0, min(100.0, float(carico_percent)))
            riserva_pct = max(0.0, min(100.0, 100.0 - carico))
            cv.delete("all")
            # Corpo batteria + polo positivo a destra
            cv.create_rectangle(1, 2, 34, 13, outline="#5b8a67", width=1.5, fill="#141e17")
            cv.create_rectangle(35, 5, 38, 10, outline="#5b8a67", fill="#5b8a67")
            fill_w = int(round((riserva_pct / 100.0) * 30))
            if fill_w > 0:
                cv.create_rectangle(3, 4, 3 + fill_w, 12, outline="", fill=colore or "#4ade80")
            # Fulmine di carica centrato
            cv.create_polygon(
                19, 3, 14, 8, 17, 8, 15, 12, 21, 7, 18, 7,
                fill="#ffd54f", outline="#0b0f0c", width=0.5,
            )
        except Exception:
            pass

    def _loop_telemetria(self):
        lettere_correnti, mappa_info, mappa_dischi = self._inizializza_mappa_dischi_telemetria()
        prev_io = psutil.disk_io_counters(perdisk=True)
        prev_net = psutil.net_io_counters(pernic=True)
        prev_time = time.time()
        ultimo_ping = "-- ms"
        ultimo_ping_ms: float | None = None
        disk_usage_cache: dict = {}
        salute_dischi_cache: dict = {}
        rete_cache: dict | None = None
        ultimo_boost_min = 0.0
        ciclo = 0

        while not self._stop_event.is_set():
            attesa = 0 if ciclo == 0 else (5.0 if self._window_minimized else self._telemetry_interval)
            self._telemetry_wake.wait(timeout=attesa)
            self._telemetry_wake.clear()
            if self._stop_event.is_set() or self._closing:
                break
            if self._window_minimized:
                now_min = time.monotonic()
                if (now_min - ultimo_boost_min) >= 15.0:
                    ultimo_boost_min = now_min
                    self._gestisci_boost_background_gaming()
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
                    self._gestisci_boost_background_gaming()

                cpu = psutil.cpu_percent(interval=None)
                sensori_lhm = tools.leggi_sensori_lhm(includi_dischi=aggiorna_lenti)
                if aggiorna_lenti or not salute_dischi_cache:
                    salute_dischi_cache = tools.stato_salute_dischi(mappa_info, sensori_lhm.get("dischi_lhm", {}))

                dischi_items = [
                    self._costruisci_voce_disco(
                        lettera,
                        salute_dischi_cache.get(lettera, {}),
                        disk_usage_cache,
                        mappa_dischi,
                        curr_io,
                        prev_io,
                        dt,
                        aggiorna_lenti,
                    )
                    for lettera in lettere_correnti
                ]
                prev_io, prev_time = curr_io, now

                ram = psutil.virtual_memory()
                ram_used = round(ram.used / (1024**3), 1)
                ram_tot = round(ram.total / (1024**3), 1)
                ram_color = "#ff5252" if ram.percent >= config.RAM_CRIT else "#4fc3f7"
                ram_extra = ""
                if self.ram_info_hw.get("frequenza_mhz"):
                    ram_extra = f" | {self.ram_info_hw['tipo']} {self.ram_info_hw['frequenza_mhz']} MHz ({self.ram_info_hw['modalita_canale']})"

                gpu = tools.monitora_gpu()
                cpu_segs, cpu_color, gpu_segs, gpu_color, cpu_watt = self._costruisci_segmenti_cpu_gpu(
                    cpu, sensori_lhm, gpu, ciclo=ciclo
                )

                if aggiorna_lenti or rete_cache is None or rete_cache.get("nome") == "Offline":
                    rete_cache = tools.info_rete_attiva()
                if rete_cache["nome"] != "Offline" and (ciclo == 1 or ciclo % 3 == 0):
                    ping_res = tools.misura_ping()
                    ultimo_ping = ping_res["stato"]
                    ultimo_ping_ms = ping_res.get("ms")
                    if ultimo_ping_ms is None:
                        ultimo_ping_ms = _estrai_numero_float(ultimo_ping)
                net_segs, net_color = self._costruisci_segmenti_rete(rete_cache, curr_net, prev_net, dt, ultimo_ping, ultimo_ping_ms)
                prev_net = curr_net

                psu_segs, psu_col = self._costruisci_segmenti_psu(cpu_watt, gpu, mappa_info, len(sensori_lhm["ventole_rpm"]))

                ram_bar_segs = ascii_ui.mini_barra_crt_segmenti(ram.percent, ram_color, width=6)
                ram_segs = [
                    (f"RAM: {ascii_ui.simbolo_telemetria_crt('ram')} {ram_used}/{ram_tot} GB ({ram.percent}%) ", ram_color),
                    *ram_bar_segs,
                ]
                if ram_extra:
                    ram_segs.append((ram_extra, ram_color))
                self._safe_after(
                    0, self._aggiorna_barra,
                    cpu_segs, cpu_color,
                    ram_segs, ram_color,
                    dischi_items,
                    gpu_segs, gpu_color,
                    net_segs, net_color,
                    psu_segs, psu_col,
                )
                if ciclo == 1 or ciclo % 5 == 0:
                    stato_g = tools.stato_ottimizzazioni_gaming(usa_cache=True)
                    self._safe_after(0, self._aggiorna_stato_gaming_ui, stato_g["testo_barra"], stato_g["colore"], stato_g.get("badges"))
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
        if isinstance(ram_txt, list):
            self.lbl_ram.set_segments(ram_txt, summary_fg=ram_col)
        else:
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
        self._aggiorna_icona_wifi(net_col or "#4db6ac")
        if psu_txt is not None:
            if isinstance(psu_txt, list):
                self.lbl_psu.set_segments(psu_txt, summary_fg=psu_col or "#ffd54f")
            else:
                self.lbl_psu.config(text=psu_txt, fg=psu_col or "#ffd54f")
            self._aggiorna_batteria_psu(getattr(self, "_psu_last_pct", 0.0), getattr(self, "_psu_last_col", psu_col or "#4ade80"))
        self._aggiorna_stato_red_alert()

    def _ha_allerta_critica(self) -> bool:
        """Verifica se almeno un sensore o disco è in stato critico (#ff5252)."""
        righe = [self.lbl_cpu, self.lbl_ram, self.lbl_gpu, self.lbl_net, self.lbl_psu, *self.disk_labels.values()]
        for w in righe:
            if any(col == "#ff5252" for _txt, col in getattr(w, "_segments", [])):
                return True
            if w.cget("fg") == "#ff5252":
                return True
        return False

    def _applica_fase_red_alert(self, acceso: bool) -> None:
        """Applica la fase luminosa/attenuata solo ai segmenti critici in allerta."""
        col_crit = "#ff5252" if acceso else "#8c2424"
        righe = [self.lbl_cpu, self.lbl_ram, self.lbl_gpu, self.lbl_net, self.lbl_psu, *self.disk_labels.values()]
        for w in righe:
            segs = getattr(w, "_segments", None)
            labels = getattr(w, "_labels", None)
            if segs and labels:
                for lbl_seg, (_txt, col) in zip(labels, segs):
                    if col == "#ff5252":
                        lbl_seg.config(fg=col_crit)

    def _aggiorna_stato_red_alert(self) -> None:
        """Avvia o ferma il lampeggio Pip-Boy Red Alert in base alla presenza di criticità."""
        if not self.root.winfo_exists():
            return
        if self._ha_allerta_critica():
            if self._alert_after_id is None:
                self._alert_blink_on = True
                self._applica_fase_red_alert(True)
                self._alert_after_id = self.root.after(550, self._tick_red_alert)
        else:
            if self._alert_after_id is not None:
                try:
                    self.root.after_cancel(self._alert_after_id)
                except Exception:
                    pass
                self._alert_after_id = None
            self._alert_blink_on = True

    def _tick_red_alert(self) -> None:
        """Ciclo animazione Red Alert Pip-Boy: alterna '#ff5252' e '#8c2424' sugli elementi critici."""
        self._alert_after_id = None
        if not self.root.winfo_exists() or not self._ha_allerta_critica():
            self._alert_blink_on = True
            return
        self._alert_blink_on = not self._alert_blink_on
        self._applica_fase_red_alert(self._alert_blink_on)
        self._alert_after_id = self.root.after(550, self._tick_red_alert)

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
                    self.disk_frame, text="", bg="#0e1410", fg=colore,
                    font=("Consolas", 8, "bold")
                )
                if isinstance(contenuto, list):
                    lbl.set_segments(contenuto, summary_fg=colore)
                else:
                    lbl.config(text=contenuto, fg=colore)
                lbl.grid(row=r, column=c, sticky="w", padx=(0, 8))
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
        gui_actions.azione_stato_locale(self)

    def azione_dischi_locale(self):
        gui_actions.azione_dischi_locale(self)

    def _chiedi_pulizia_storage_avanzato(self, storage_adv: dict) -> None:
        """Propone in opt-in la pulizia delle cache avanzate (Windows Update, Delivery, dev cache)."""
        gui_actions.chiedi_pulizia_storage_avanzato(self, storage_adv)

    def _chiedi_opzione_uac_gaming(self, is_admin: bool, prompt: str, skip_msg: str | None = None) -> bool:
        """Restituisce True se già admin o se l'utente conferma il prompt; altrimenti logga skip_msg opzionale."""
        if is_admin:
            return True
        if self._chiedi_conferma_utente(prompt):
            return True
        if skip_msg:
            self._log_sistema(skip_msg)
        return False

    def _gestisci_consigli_pre_partita(self, checkup: dict) -> None:
        """Gestisce i consigli interattivi non-UAC (DLDSR, PhysX NVIDIA e VBS / Isolamento core)."""
        dldsr_tip = checkup.get("consiglia_dldsr")
        if dldsr_tip:
            prompt_dldsr = (
                f"Sistema CPU-bound rilevato su {dldsr_tip['nativa']}: attivare DLDSR 1.78x ({dldsr_tip['res_178']}) "
                f"o 2.25x ({dldsr_tip['res_225']}) e alzare la qualità grafica sposta carico sulla GPU RTX e riduce lo stutter.\n\n"
                "Vuoi aprire ora il Pannello di Controllo NVIDIA (Gestisci impostazioni 3D > Fattori DSR) per abilitarlo?"
            )
            if self._chiedi_conferma_utente(prompt_dldsr):
                if tools.apri_pannello_nvidia():
                    self._log_sistema(
                        "Pannello di Controllo NVIDIA aperto: vai su 'Gestisci impostazioni 3D' > 'Fattori DSR' "
                        f"e spunta 1.78x DL ({dldsr_tip['res_178']}) e/o 2.25x DL ({dldsr_tip['res_225']}), poi seleziona la risoluzione nei giochi. "
                        "Appena applichi, la barra Gaming mostrerà 'DLDSR: ON ●'.\n"
                    )
                else:
                    self._log_sistema(
                        "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Gestisci impostazioni 3D' > 'Fattori DSR'.\n"
                    )
            else:
                self._log_sistema(
                    f"DLDSR lasciato disattivo su scelta utente (risoluzione nativa {dldsr_tip['nativa']} mantenuta) ○.\n"
                )
        elif checkup.get("dldsr_attivo"):
            res_list = ", ".join(checkup.get("risoluzioni_dldsr", []))
            self._log_sistema(f"DLDSR: ATTIVO ● (risoluzioni disponibili: {res_list}).\n")

        physx_auto = tools._leggi_physx_auto()
        if physx_auto is False:
            self._log_sistema("PhysX NVIDIA: GPU dedicata ●.\n")
        elif physx_auto is True:
            prompt_physx = (
                "PhysX NVIDIA è attualmente su 'Selezione automatica'.\n"
                "Impostare la GPU dedicata evita che alcuni giochi scarichino la fisica sulla CPU.\n\n"
                "Vuoi aprire ora il Pannello di Controllo NVIDIA (Configura Surround, PhysX)?"
            )
            if not dldsr_tip and self._chiedi_conferma_utente(prompt_physx):
                if tools.apri_pannello_nvidia():
                    self._log_sistema(
                        "Pannello di Controllo NVIDIA aperto: vai su 'Configura Surround, PhysX' "
                        "e seleziona la tua GPU NVIDIA dedicata, poi clicca Applica. "
                        "Appena applicato, la barra Gaming mostrerà 'PhysX: GPU ●'.\n"
                    )
                else:
                    self._log_sistema(
                        "Impossibile aprire automaticamente il Pannello di Controllo NVIDIA: aprilo dal menu Start > 'Configura Surround, PhysX'.\n"
                    )
            else:
                self._log_sistema("PhysX NVIDIA lasciato su 'Selezione automatica' ○.\n")

        vbs_attivo = checkup.get("vbs_hvci_attivo")
        if vbs_attivo is False:
            self._log_sistema("VBS / Integrità della memoria (Isolamento core): OFF ● (prestazioni gaming ottimali).\n")
        elif vbs_attivo is True:
            prompt_vbs = (
                "VBS / Integrità della memoria (Isolamento core) risulta attualmente attivo.\n\n"
                "Disattivarlo riduce l'overhead di virtualizzazione e migliora le prestazioni CPU/FPS nei giochi "
                "(richiede riavvio; nota: alcuni anti-cheat come Riot Vanguard possono richiederlo attivo).\n\n"
                "Vuoi aprire ora Sicurezza di Windows > Isolamento core per disattivarlo?"
            )
            if self._chiedi_conferma_utente(prompt_vbs):
                if tools.apri_isolamento_core_windows():
                    self._log_sistema(
                        "Sicurezza di Windows > Isolamento core aperto: disattiva 'Integrità della memoria' "
                        "e riavvia il PC per massimizzare le prestazioni gaming.\n"
                    )
                else:
                    self._log_sistema(
                        "Impossibile aprire automaticamente Isolamento core: vai in Sicurezza di Windows > "
                        "Sicurezza dispositivi > Isolamento core.\n"
                    )
            else:
                self._log_sistema("VBS / Integrità della memoria (Isolamento core) lasciato attivo su scelta utente ○.\n")

        if checkup.get("consiglia_ram_lite"):
            ram_pct = checkup.get("ram_percent")
            ram_info_str = f" (RAM al {ram_pct:.0f}%)" if isinstance(ram_pct, (int, float)) else ""
            if self._chiedi_conferma_utente(
                f"Rilevato consumo RAM elevato{ram_info_str} con servizi Widget/UWP/Edge Preload ancora attivi.\n\n"
                "Vuoi attivare 'RAM & Windows Lite' (disattiva Widget, App UWP in background e preload Edge — "
                "100% reversibile da badge/AI)?"
            ):
                res_lite = tools.attiva_ram_windows_lite(includi_policy_sistema=tools.e_amministratore())
                self._log_sistema(f"{res_lite}\n")
            else:
                self._log_sistema("RAM & Windows Lite lasciato invariato su scelta utente ○.\n")

    def _raccogli_scelte_gaming_uac(self, is_admin: bool, checkup: dict) -> dict:
        """Interroga lo stato delle opzioni gaming elevate e raccoglie le conferme utente per il batch UAC."""
        scelte = {
            "servizi": [],
            "hags": False,
            "standby": False,
            "net_tuning": False,
            "win_tuning": False,
            "defender_cap": False,
        }
        if bool(getattr(config, "GAMING_INCLUDE_SERVICES", True)):
            attivi = tools.servizi_gaming_attivi()
            hdd_list = checkup.get("hdd_rilevati") or []
            hdd_note = (
                f"Rilevato disco meccanico HDD ({', '.join(f'{l}:' for l in hdd_list)}) con Windows Search attivo: "
                "arrestare WSearch riduce drasticamente i picchi di disco e CPU.\n\n"
                if (hdd_list and "WSearch" in attivi) else ""
            )
            if not attivi:
                self._log_sistema(
                    f"Servizi background ({', '.join(config.GAMING_PAUSABLE_SERVICES)}): già tutti in pausa ●.\n"
                )
            elif self._chiedi_opzione_uac_gaming(
                is_admin,
                f"{hdd_note}Vuoi mettere in pausa temporaneamente i servizi background di Windows ({', '.join(attivi)}) "
                "per ridurre picchi disco e micro-stutter?\n\nRichiederà conferma UAC (User Account Control / permessi Admin) e verranno riavviati su 'Balance'.",
                f"Servizi background lasciati attivi su scelta utente ({', '.join(attivi)}) ○.\n",
            ):
                scelte["servizi"] = list(attivi)

        if tools._leggi_hags_attivo() is False:
            prompt_hags = (
                "HAGS (Pianificazione GPU con accelerazione hardware) è attualmente spento.\n\n"
                "Vuoi abilitarlo automaticamente ora (richiederà un riavvio del PC)?"
                if is_admin
                else "HAGS (Pianificazione GPU con accelerazione hardware) è attualmente spento.\n\n"
                "Vuoi abilitarlo automaticamente ora (richiederà conferma UAC — User Account Control — e un riavvio del PC)?"
            )
            if self._chiedi_conferma_utente(prompt_hags):
                scelte["hags"] = True
            else:
                self._log_sistema("HAGS lasciato disattivo su scelta utente ○.\n")

        if checkup.get("standby_alta"):
            sb_mb = checkup.get("standby_mb")
            if tools.e_amministratore():
                res_sb = tools.pulisci_standby_list_ram(consenti_uac=False)
                self._log_sistema(f"{res_sb['messaggio']}\n")
            elif self._chiedi_conferma_utente(
                f"Standby List RAM elevata ({sb_mb} MB) con poca RAM libera.\n"
                "Vuoi svuotare ora la Standby List (stile ISLC) per ridurre micro-stutter?\n\n"
                "Richiederà conferma UAC (User Account Control / permessi Admin)."
            ):
                scelte["standby"] = True
            else:
                self._log_sistema(f"Standby List RAM ({sb_mb} MB) lasciata invariata su scelta utente ○.\n")

        if bool(getattr(config, "GAMING_INCLUDE_NET_TUNING", True)) and not tools.stato_ottimizzazione_rete().get("attivo"):
            scelte["net_tuning"] = self._chiedi_opzione_uac_gaming(
                is_admin,
                "Vuoi attivare anche Net Tuning (No Network Throttling, Nagle OFF, NIC EEE/Power Saving OFF) "
                "per rendere il ping più stabile?\n\nVerrà eseguito nello stesso prompt UAC ed è reversibile con 'Balance'.",
                "Net Tuning lasciato standard su scelta utente ○.\n",
            )

        if bool(getattr(config, "GAMING_INCLUDE_WIN_TUNING", True)) and not tools.stato_win_gaming_tuning(includi_msi=False).get("attivo"):
            scelte["win_tuning"] = self._chiedi_opzione_uac_gaming(
                is_admin,
                "Vuoi attivare anche Win Gaming Tuning (MMCSS Tasks\\Games, Win32PrioritySeparation=0x26, "
                "Core Parking OFF, GameDVR OFF)?\n\nVerrà eseguito nello stesso prompt UAC ed è reversibile con 'Balance'.",
            )

        if bool(getattr(config, "GAMING_INCLUDE_DEFENDER_CAP", False)) and not tools.stato_defender_scan_tuning().get("attivo"):
            scelte["defender_cap"] = self._chiedi_opzione_uac_gaming(
                is_admin,
                "Vuoi limitare la CPU delle scansioni Windows Defender al 20% (solo a PC inattivo) "
                "durante la sessione?\n\nVerrà eseguito nello stesso prompt UAC ed è reversibile con 'Balance'.",
            )
        return scelte

    def _crea_restore_point_pre_gaming(self, has_system_changes: bool) -> None:
        """Crea opzionalmente un Punto di Ripristino Windows prima di applicare tuning di sistema."""
        if not has_system_changes or not bool(getattr(config, "GAMING_CREATE_RESTORE_POINT", False)):
            return
        if tools.ha_punto_ripristino_recente():
            return
        res_rp = tools.crea_punto_ripristino("PC Agent AI - Gaming Mode")
        if res_rp.get("messaggio"):
            self._log_sistema(f"{res_rp['messaggio']}\n")

    def _esegui_azioni_elevate_gaming(self, scelte: dict) -> None:
        """Esegue in batch UAC (o singolarmente se una sola azione) le ottimizzazioni gaming confermate."""
        servizi_da_pausare = scelte["servizi"]
        vuole_hags = scelte["hags"]
        vuole_standby_uac = scelte["standby"]
        vuole_net_tuning = scelte["net_tuning"]
        vuole_win_tuning = scelte["win_tuning"]
        vuole_defender_cap = scelte["defender_cap"]

        uac_count = (
            int(bool(servizi_da_pausare))
            + int(vuole_hags)
            + int(vuole_standby_uac)
            + int(vuole_net_tuning)
            + int(vuole_win_tuning)
            + int(vuole_defender_cap)
        )
        self._crea_restore_point_pre_gaming(uac_count > 0)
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
                self._log_sistema(f"{res_batch['messaggio']}\n")
            return

        if servizi_da_pausare:
            self._log_sistema(f"{tools.pausa_servizi_gaming(servizi_da_pausare)}\n")
        elif vuole_hags:
            self._log_sistema(f"{tools.abilita_hags()}\n")
        elif vuole_standby_uac:
            self._log_sistema(f"{tools.pulisci_standby_list_ram(consenti_uac=True)['messaggio']}\n")
        elif vuole_net_tuning:
            self._log_sistema(f"{tools.attiva_ottimizzazione_rete()}\n")
        elif vuole_win_tuning:
            self._log_sistema(f"{tools.attiva_win_gaming_tuning()}\n")
        elif vuole_defender_cap:
            self._log_sistema(f"{tools.attiva_defender_scan_tuning(20)}\n")

    def azione_gaming_locale(self):
        res_perf = tools.attiva_modalita_prestazioni()
        res_temp = tools.pulisci_file_temporanei()
        res_ws = tools.riduci_working_set_background()
        checkup = tools.diagnostica_pre_partita(self.ram_info_hw, self.dischi_info_hw or None)
        self.root.after(0, self._imposta_stato_modalita, "gaming")
        ws_msg = f"\n{res_ws['messaggio']}" if isinstance(res_ws, dict) and res_ws.get("messaggio") else ""
        self._log_sistema(f"{res_perf}\n{res_temp}{ws_msg}\n{checkup['testo']}\n")

        self._gestisci_consigli_pre_partita(checkup)
        scelte = self._raccogli_scelte_gaming_uac(tools.e_amministratore(), checkup)
        self._esegui_azioni_elevate_gaming(scelte)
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
        sys_run = {**apps.get("sistema", {}), **apps.get("sistema_wow64", {})}
        righe = ["App all'avvio (Utente corrente):"]
        righe.extend([f"  - {k}" for k in apps.get("utente_corrente", {})] or ["  Nessuna"])
        righe.append("App all'avvio (Sistema HKLM):")
        righe.extend([f"  - {k}" for k in sys_run] or ["  Nessuna"])
        righe.append("Cartelle Esecuzione automatica (Startup):")
        righe.extend([f"  - {k}" for k in apps.get("cartelle_startup", {})] or ["  Nessuna"])
        righe.append("Task Pianificati all'avvio/logon (terze parti):")
        tasks = apps.get("task_pianificati", [])
        if tasks:
            righe.extend(f"  - {t.get('nome', '?')} [{t.get('stato', 'N/D')}] -> {t.get('azione', 'N/D')}" for t in tasks)
        else:
            righe.append("  Nessuno")
        n_bk = int(apps.get("backup_ripristinabili", 0) or 0)
        if n_bk > 0:
            righe.append(f"Backup avvio automatico: {n_bk} voci ripristinabili via chat AI (ripristina_app_avvio).")
        righe.append("")
        self.root.after(0, self.aggiungi_testo, "Sistema", "\n".join(righe))

    def azione_ram_locale(self):
        gui_actions.azione_ram_locale(self)

    # --- IMPOSTAZIONI & GEMINI API KEY ---

    def mostra_dashboard_ascii(self):
        """Renderizza nella console il ritratto ASCII code-particle con barre telemetriche live."""
        gui_actions.mostra_dashboard_ascii(self)

    def azione_gpu_ddu_locale(self):
        """Scansiona Driver Store GPU / cache shader / blocco Windows Update e avvia la pulizia DDU nativa previa conferma."""
        gui_actions.azione_gpu_ddu_locale(self)

    def azione_winget_locale(self):
        """Verifica aggiornamenti app/runtime e bloatware UWP tramite Winget senza richiedere AI."""
        gui_actions.azione_winget_locale(self)

    def apri_event_viewer(self):
        """Apre la finestra per visualizzare gli errori di Windows e diagnosticare sospensione/crash."""
        if getattr(self, "_event_viewer_win", None) is not None and self._event_viewer_win.winfo_exists():
            self._event_viewer_win.lift()
            self._event_viewer_win.focus_force()
            return self._event_viewer_win
        self._event_viewer_win = EventViewerDialog(self.root, on_ask_ai=self._chiedi_diagnostica_ai)
        return self._event_viewer_win

    def _chiedi_diagnostica_ai(self, prompt_testo: str) -> None:
        """Invia un evento o report diagnostico dalla finestra Event Viewer alla chat AI principale."""
        testo = str(prompt_testo or "").strip()
        if not testo:
            return
        self.entry.delete(0, tk.END)
        self.entry.insert(0, testo)
        self.invia_messaggio()
        self.root.lift()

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

    _STREAM_FLUSH_INTERVAL = 0.04

    def invia_messaggio(self):
        testo = self.entry.get().strip()
        if not testo:
            return
        self.entry.delete(0, tk.END)

        self.aggiungi_testo("Tu", testo)
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.tag_remove("stream_placeholder", "1.0", tk.END)
        start_idx = self.chat_area.index("end-1c")
        self.chat_area.insert(tk.END, "Agent: ", ("agent", "stream_placeholder"))
        self.chat_area.insert(tk.END, "Elaborazione in corso...\n", "stream_placeholder")
        self.chat_area.tag_add("stream_placeholder", start_idx, self.chat_area.index("end-1c"))
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)
        self.send_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._chiama_gemini, args=(testo,), daemon=True).start()

    def _rimuovi_placeholder_stream(self):
        ranges = self.chat_area.tag_ranges("stream_placeholder")
        if ranges:
            self.chat_area.delete(ranges[0], ranges[1])

    def _chiama_gemini(self, testo):
        def avvisa_retry(msg):
            testo_msg = msg if isinstance(msg, str) else f"Server occupato, nuovo tentativo {msg}/3..."
            self._safe_after(0, self.aggiungi_testo, "Agent", testo_msg)

        if self.agent is None:
            self.agent = GeminiAgent(
                confirm_callback=self._chiedi_conferma_utente,
                hw_info=getattr(self, "_hw_info_cache", None),
            )

        if isinstance(self.agent, GeminiAgent):
            stream_avviato = {"ok": False}
            buf: list[str] = []
            ultimo_flush = [time.monotonic()]

            def _flush_buf(force: bool = False):
                if not buf:
                    return
                now_f = time.monotonic()
                if not force and (now_f - ultimo_flush[0]) < self._STREAM_FLUSH_INTERVAL:
                    return
                blocco = "".join(buf)
                buf.clear()
                ultimo_flush[0] = now_f
                if not stream_avviato["ok"]:
                    stream_avviato["ok"] = True
                    self._safe_after(0, self._inizia_risposta_stream, blocco)
                else:
                    self._safe_after(0, self._accoda_chunk_stream, blocco)

            def on_chunk(delta: str):
                if not delta:
                    return
                buf.append(delta)
                _flush_buf(force=not stream_avviato["ok"])

            risposta = self.agent.invia_stream(testo, on_chunk=on_chunk, on_retry=avvisa_retry)
            _flush_buf(force=True)
            if stream_avviato["ok"]:
                self._safe_after(0, self._termina_risposta_stream)
            else:
                self._safe_after(0, self._mostra_risposta, risposta)
        else:
            risposta = self.agent.invia(testo, on_retry=avvisa_retry)
            self._safe_after(0, self._mostra_risposta, risposta)

    def _inizia_risposta_stream(self, primo_chunk: str):
        self.chat_area.config(state=tk.NORMAL)
        self._rimuovi_placeholder_stream()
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
        self.chat_area.config(state=tk.NORMAL)
        self._rimuovi_placeholder_stream()
        self.chat_area.config(state=tk.DISABLED)
        self.aggiungi_testo("Agent", testo_risposta)
        self.send_btn.config(state=tk.NORMAL)


_APP_WINDOW_TITLE = "PC Agent AI — Windows Monitor & Optimizer"
_SINGLE_INSTANCE_MUTEX_NAME = "Local\\PC_Agent_AI_SingleInstance_Mutex"
_SINGLE_INSTANCE_HANDLE = None


def acquisisci_istanza_singola(nome_mutex: str | None = None) -> bool:
    """Acquisisce un mutex Windows nominale per impedire avvii multipli; False se un'istanza è già attiva."""
    global _SINGLE_INSTANCE_HANDLE
    if os.name != "nt":
        return True
    if _SINGLE_INSTANCE_HANDLE is not None:
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ctypes.set_last_error(0)
        target_mutex = _SINGLE_INSTANCE_MUTEX_NAME if nome_mutex is None else str(nome_mutex)
        handle = kernel32.CreateMutexW(None, False, target_mutex)
        err = ctypes.get_last_error()
        if not handle:
            return True
        if err == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _SINGLE_INSTANCE_HANDLE = handle
        return True
    except Exception:
        return True


def rilascia_istanza_singola() -> None:
    """Rilascia il mutex dell'istanza singola se attualmente detenuto."""
    global _SINGLE_INSTANCE_HANDLE
    handle = _SINGLE_INSTANCE_HANDLE
    _SINGLE_INSTANCE_HANDLE = None
    if handle and os.name == "nt":
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def risveglia_istanza_esistente() -> bool:
    """Porta in primo piano la finestra dell'istanza già avviata (anche se in System Tray)."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd_tray = user32.FindWindowW(None, TRAY_WINDOW_TITLE)
        if hwnd_tray:
            user32.PostMessageW(hwnd_tray, WM_SHOW_EXISTING, 0, 0)
            return True
        hwnd_main = user32.FindWindowW(None, _APP_WINDOW_TITLE)
        if hwnd_main:
            user32.ShowWindow(hwnd_main, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd_main)
            return True
    except Exception:
        pass
    return False


def eleva_avvio_admin_se_necessario(argv: list[str] | None = None) -> bool:
    """Richiede l'elevazione UAC all'avvio se l'app è lanciata da Utente Standard; False se già Admin o annullato."""
    if os.name != "nt":
        return False
    args = list(sys.argv[1:] if argv is None else argv)
    if "--no-admin-auto" in args or tools.e_amministratore():
        return False
    params = "-m modules.agent_win11"
    if "--minimized" in args:
        params += " --minimized"
    params += " --no-admin-auto"
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, config.BASE_DIR, 1
        )
        return bool(ret > 32)
    except Exception:
        return False


def avvia_applicazione_principale(argv: list[str] | None = None) -> int:
    """Avvia PC Agent AI garantendo istanza singola ed elevazione UAC iniziale."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not acquisisci_istanza_singola():
        risveglia_istanza_esistente()
        return 0

    if os.name == "nt" and "--no-admin-auto" not in args and not tools.e_amministratore():
        rilascia_istanza_singola()
        if eleva_avvio_admin_se_necessario(args):
            return 0
        if not acquisisci_istanza_singola():
            risveglia_istanza_esistente()
            return 0

    atexit.register(rilascia_istanza_singola)
    try:
        installer.pulisci_backup_venv_residuo(config.BASE_DIR)
    except Exception:
        pass
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Elpool95.PCAgentAI.1")
        except Exception:
            pass
    root = tk.Tk()
    start_min_cli = True if "--minimized" in args else None
    PCAgentGUI(root, start_minimized=start_min_cli)
    root.mainloop()
    rilascia_istanza_singola()
    return 0


if __name__ == "__main__":
    raise SystemExit(avvia_applicazione_principale())