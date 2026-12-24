# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Finestra di configurazione SettingsDialog per GEMINI_API_KEY e soglie/profilo applicativo."""

import os
import tkinter as tk
from tkinter import filedialog
import webbrowser

from config import settings as config

_BG_DARK = "#0b0f0c"
_BG_PANEL = "#0e1410"
_BG_INPUT = "#141e17"
_BORDER_CRT = "#2b4a33"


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
        ("ISLC_STANDBY_THRESHOLD_MB", "Standby Cap (MB)"),
        ("ISLC_FREE_THRESHOLD_MB", "RAM Libera Min (MB)"),
    ]

    def __init__(self, parent, on_saved=None):
        super().__init__(parent)
        self.on_saved = on_saved
        self._mostra_key = False
        self.entries: dict[str, tk.Entry] = {}

        self.title("Settings — PC Agent AI")
        self.configure(bg=_BG_DARK, highlightbackground=_BORDER_CRT, highlightthickness=1)
        self.transient(parent)
        self.overrideredirect(True)
        self._parent = parent
        self._parent_cfg_bind = None
        self._parent_unmap_bind = None
        self._parent_map_bind = None

        icon_path = os.path.join(config.BASE_DIR, "doc", "assets", "icon.ico")
        if os.path.isfile(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

        self._costruisci_ui()
        self.update_idletasks()
        parent.update_idletasks()
        self._riposiziona_su_parent()
        self._collega_eventi_parent()

    def _riposiziona_su_parent(self):
        parent = self._parent
        req_w = max(460, self.winfo_reqwidth())
        req_h = self.winfo_reqheight()
        parent_h = parent.winfo_height()
        panel_h = parent_h if parent_h > 100 else req_h
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        pos_x = px + pw
        if pos_x + req_w > screen_w:
            pos_x = max(0, screen_w - req_w)
        pos_y = max(0, min(py, screen_h - panel_h))
        self.geometry(f"{req_w}x{panel_h}+{pos_x}+{pos_y}")
        self.minsize(430, min(panel_h, 460))

    def _collega_eventi_parent(self):
        def _on_parent_configure(_e=None):
            if self.winfo_exists():
                self._riposiziona_su_parent()

        def _on_parent_unmap(_e=None):
            if self.winfo_exists():
                self.withdraw()

        def _on_parent_map(_e=None):
            if self.winfo_exists():
                self.deiconify()
                self._riposiziona_su_parent()

        self._parent_cfg_bind = self._parent.bind("<Configure>", _on_parent_configure, add="+")
        self._parent_unmap_bind = self._parent.bind("<Unmap>", _on_parent_unmap, add="+")
        self._parent_map_bind = self._parent.bind("<Map>", _on_parent_map, add="+")

    def destroy(self):
        for seq, bid in (
            ("<Configure>", getattr(self, "_parent_cfg_bind", None)),
            ("<Unmap>", getattr(self, "_parent_unmap_bind", None)),
            ("<Map>", getattr(self, "_parent_map_bind", None)),
        ):
            if bid and getattr(self, "_parent", None) is not None:
                try:
                    self._parent.unbind(seq, bid)
                except Exception:
                    pass
        super().destroy()

    def _costruisci_ui(self):
        hdr = tk.Frame(self, bg=_BG_PANEL, padx=10, pady=4)
        hdr.pack(side=tk.TOP, fill=tk.X)
        tk.Label(
            hdr, text="[SETTINGS // CONFIG]", bg=_BG_PANEL, fg="#4ade80",
            font=("Consolas", 8, "bold"), anchor="w",
        ).pack(side=tk.LEFT)
        tk.Label(
            hdr, text="ROBCO-C64 EXT", bg=_BG_PANEL, fg="#4a7054",
            font=("Consolas", 8), anchor="e",
        ).pack(side=tk.RIGHT)
        tk.Frame(self, bg="#1d3022", height=1).pack(side=tk.TOP, fill=tk.X)

        footer = tk.Frame(self, bg=_BG_PANEL, padx=12, pady=5)
        footer.pack(side=tk.BOTTOM, fill=tk.X)

        self.btn_cancel = tk.Button(
            footer, text="Cancel", width=10, bg="#261616", fg="#ffb74d",
            activebackground="#3d2222", activeforeground="#ffd54f",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground="#4a2b2b", highlightthickness=1, pady=3, command=self.destroy
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_save = tk.Button(
            footer, text="Save", width=11, bg="#1b5e20", fg="#d9f99d",
            activebackground="#2e7d32", activeforeground="#ffffff",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground="#4ade80", highlightthickness=1, pady=3, command=self.salva
        )
        self.btn_save.pack(side=tk.RIGHT)

        self.btn_reset = tk.Button(
            footer, text="Reset Default", width=13, bg="#141e17", fg="#b8f2c2",
            activebackground="#1f3326", activeforeground="#d9f99d",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground=_BORDER_CRT, highlightthickness=1, pady=3, command=self.ripristina_default
        )
        self.btn_reset.pack(side=tk.LEFT)

        self.btn_export = tk.Button(
            footer, text="Export", width=8, bg="#141e17", fg="#80d8ff",
            activebackground="#1b2d36", activeforeground="#ffffff",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground=_BORDER_CRT, highlightthickness=1, pady=3, command=self.esporta_profilo
        )
        self.btn_export.pack(side=tk.LEFT, padx=(6, 0))

        self.btn_import = tk.Button(
            footer, text="Import", width=8, bg="#141e17", fg="#80d8ff",
            activebackground="#1b2d36", activeforeground="#ffffff",
            font=("Consolas", 8, "bold"), relief=tk.FLAT,
            highlightbackground=_BORDER_CRT, highlightthickness=1, pady=3, command=self.importa_profilo
        )
        self.btn_import.pack(side=tk.LEFT, padx=(6, 0))

        scroll_wrap = tk.Frame(self, bg=_BG_DARK)
        scroll_wrap.pack(fill=tk.BOTH, expand=True)

        canvas = tk.Canvas(scroll_wrap, bg=_BG_DARK, bd=0, highlightthickness=0)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        body = tk.Frame(canvas, bg=_BG_DARK, padx=8)
        body_win = canvas.create_window((0, 0), window=body, anchor="nw")

        def _sync_scroll(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _sync_width(event):
            canvas.itemconfigure(body_win, width=event.width)

        def _on_mousewheel(event):
            if canvas.winfo_height() < body.winfo_reqheight():
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        body.bind("<Configure>", _sync_scroll)
        canvas.bind("<Configure>", _sync_width)
        canvas.bind("<MouseWheel>", _on_mousewheel)
        body.bind("<MouseWheel>", _on_mousewheel)

        self._costruisci_sezione_ai(body)
        self._costruisci_sezione_soglie(body)
        self._costruisci_sezione_gaming(body)

        self.lbl_errore = tk.Label(
            body, text="", bg=_BG_DARK, fg="#ff5252",
            font=("Segoe UI", 8), anchor="w"
        )

    def _costruisci_sezione_ai(self, body: tk.Frame) -> None:
        sec_ai = tk.LabelFrame(
            body, text=" Google Gemini AI (config\\.env) ",
            bg=_BG_PANEL, fg="#4fc3f7", font=("Consolas", 8, "bold"),
            padx=8, pady=4, bd=1, relief=tk.SOLID,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        sec_ai.pack(fill=tk.X, pady=(0, 5))

        stato_key = config.stato_gemini_api_key()
        testo_stato = (
            f"Stato chiave: Configurata ({stato_key['mascherata']})"
            if stato_key["configurata"]
            else "Stato chiave: Non configurata"
        )
        colore_stato = "#4ade80" if stato_key["configurata"] else "#ffb74d"
        self.lbl_key_status = tk.Label(
            sec_ai, text=testo_stato, bg=_BG_PANEL, fg=colore_stato,
            font=("Consolas", 8, "bold"), anchor="w"
        )
        self.lbl_key_status.pack(fill=tk.X, pady=(0, 2))

        key_row = tk.Frame(sec_ai, bg=_BG_PANEL)
        key_row.pack(fill=tk.X, pady=(0, 2))
        tk.Label(
            key_row, text="GEMINI_API_KEY:", width=15, anchor="w",
            bg=_BG_PANEL, fg="#d4f5dc", font=("Consolas", 8)
        ).pack(side=tk.LEFT)

        self.entry_api_key = tk.Entry(
            key_row, bg=_BG_INPUT, fg="#d9f99d", insertbackground="#4ade80",
            font=("Consolas", 8), relief=tk.FLAT, show="•"
        )
        self.entry_api_key.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=1, padx=(0, 4))

        self.btn_toggle_key = tk.Button(
            key_row, text="👁", width=3, bg="#3a3a3d", fg="#e0e0e0",
            activebackground="#4c4c50", activeforeground="#ffffff",
            font=("Segoe UI Symbol", 10), relief=tk.FLAT, cursor="hand2",
            command=self._toggle_api_key
        )
        self.btn_toggle_key.pack(side=tk.RIGHT)

        hint_row = tk.Frame(sec_ai, bg=_BG_PANEL)
        hint_row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            hint_row,
            text="Lascia vuoto per mantenere la chiave attuale. Ottienila su ",
            bg=_BG_PANEL, fg="#9e9e9e", font=("Segoe UI", 8), anchor="w"
        ).pack(side=tk.LEFT)
        self.lbl_api_link = tk.Label(
            hint_row,
            text="aistudio.google.com/apikey",
            bg=_BG_PANEL, fg="#4fc3f7", font=("Segoe UI", 8, "underline"),
            cursor="hand2"
        )
        self.lbl_api_link.pack(side=tk.LEFT)
        self.lbl_api_link.bind("<Button-1>", lambda _e: self._apri_aistudio())
        self.lbl_api_link.bind("<Enter>", lambda _e: self.lbl_api_link.config(fg="#81d4fa"))
        self.lbl_api_link.bind("<Leave>", lambda _e: self.lbl_api_link.config(fg="#4fc3f7"))

        mod_row = tk.Frame(sec_ai, bg=_BG_PANEL)
        mod_row.pack(fill=tk.X)
        tk.Label(
            mod_row, text="Modello Gemini:", width=15, anchor="w",
            bg=_BG_PANEL, fg="#d4f5dc", font=("Consolas", 8)
        ).pack(side=tk.LEFT)
        ent_mod = tk.Entry(
            mod_row, bg=_BG_INPUT, fg="#d9f99d", insertbackground="#4ade80",
            font=("Consolas", 8), relief=tk.FLAT
        )
        ent_mod.insert(0, str(config.GEMINI_MODEL))
        ent_mod.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=1)
        self.entries["GEMINI_MODEL"] = ent_mod

    def _costruisci_sezione_soglie(self, body: tk.Frame) -> None:
        sec_thr = tk.LabelFrame(
            body, text=" Soglie Telemetria & Gaming (config\\user_settings.json) ",
            bg=_BG_PANEL, fg="#4ade80", font=("Consolas", 8, "bold"),
            padx=8, pady=4, bd=1, relief=tk.SOLID,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        sec_thr.pack(fill=tk.X)

        grid_frame = tk.Frame(sec_thr, bg=_BG_PANEL)
        grid_frame.pack(fill=tk.X)
        grid_frame.columnconfigure(1, weight=1)
        grid_frame.columnconfigure(3, weight=1)

        for idx, (chiave, etichetta) in enumerate(self._CAMPI_GRIGLIA):
            r, col_pair = divmod(idx, 2)
            base_c = col_pair * 2
            tk.Label(
                grid_frame, text=etichetta, bg=_BG_PANEL, fg="#d4f5dc",
                font=("Consolas", 8), anchor="w"
            ).grid(row=r, column=base_c, sticky="w", padx=(0, 4), pady=1)

            ent = tk.Entry(
                grid_frame, width=7, bg=_BG_INPUT, fg="#d9f99d",
                insertbackground="#4ade80", font=("Consolas", 8), relief=tk.FLAT
            )
            ent.insert(0, str(getattr(config, chiave)))
            ent.grid(row=r, column=base_c + 1, sticky="ew", padx=(0, 10 if col_pair == 0 else 0), pady=1, ipady=1)
            self.entries[chiave] = ent

        self.var_start_minimized = tk.BooleanVar(value=bool(getattr(config, "START_MINIMIZED", False)))
        self.bool_vars: dict[str, tk.BooleanVar] = {"START_MINIMIZED": self.var_start_minimized}
        tk.Checkbutton(
            sec_thr,
            text="Avvia minimizzato nella System Tray",
            variable=self.var_start_minimized,
            bg=_BG_PANEL, fg="#d4f5dc", selectcolor=_BG_INPUT,
            activebackground=_BG_PANEL, activeforeground="#ffffff",
            font=("Consolas", 8), anchor="w",
        ).pack(fill=tk.X, pady=(4, 0))

    def _costruisci_sezione_gaming(self, body: tk.Frame) -> None:
        sec_gaming = tk.LabelFrame(
            body, text=" Profilo Gaming Mode ",
            bg=_BG_PANEL, fg="#ffb74d", font=("Consolas", 8, "bold"),
            padx=8, pady=4, bd=1, relief=tk.SOLID,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        sec_gaming.pack(fill=tk.X, pady=(5, 0))

        preset_row = tk.Frame(sec_gaming, bg=_BG_PANEL)
        preset_row.pack(fill=tk.X, pady=(0, 5))
        tk.Label(
            preset_row, text="Preset rapidi:", bg=_BG_PANEL, fg="#b0b0b0",
            font=("Segoe UI", 8), anchor="w"
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.preset_buttons: dict[str, tk.Button] = {}
        for nome_preset in config.GAMING_PRESETS:
            btn = tk.Button(
                preset_row,
                text=nome_preset,
                bg="#141e17",
                fg="#b8f2c2",
                activebackground="#1f3326",
                activeforeground="#d9f99d",
                font=("Consolas", 8, "bold"),
                relief=tk.FLAT,
                highlightbackground=_BORDER_CRT,
                highlightthickness=1,
                padx=8,
                pady=1,
                cursor="hand2",
                command=lambda p=nome_preset: self.applica_preset_gaming(p),
            )
            btn.pack(side=tk.LEFT, padx=(0, 5))
            self.preset_buttons[nome_preset] = btn

        gaming_opts = (
            ("GAMING_INCLUDE_SERVICES", "Pausa servizi background"),
            ("GAMING_INCLUDE_NET_TUNING", "Net Tuning (anti-jitter)"),
            ("GAMING_INCLUDE_WIN_TUNING", "Win Gaming Tuning (MMCSS / 0x26)"),
            ("GAMING_INCLUDE_DEFENDER_CAP", "Defender Scan Cap 20% (idle)"),
            ("GAMING_CLOSE_BACKGROUND_APPS", "Chiudi browser / overlay"),
            ("GAMING_AUTO_GAME_BOOST", "Auto-Game Boost (CPU HIGH)"),
            ("GAMING_CREATE_RESTORE_POINT", "Punto di ripristino pre-tuning"),
            ("GAMING_DISABLE_MOUSE_ACCEL", "Disattiva accelerazione mouse"),
            ("ISLC_PURGE_IGNORE_FREE_RAM", "Svuota Standby anche con RAM libera"),
        )
        gaming_grid = tk.Frame(sec_gaming, bg=_BG_PANEL)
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
                bg=_BG_PANEL, fg="#d4f5dc", selectcolor=_BG_INPUT,
                activebackground=_BG_PANEL, activeforeground="#ffffff",
                font=("Consolas", 8), anchor="w",
            ).grid(row=r, column=c, sticky="w", padx=(0, 6), pady=0)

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

    def applica_preset_gaming(self, nome_preset: str) -> bool:
        """Applica uno dei preset Gaming Mode ai checkbox correnti (richiede Save per persistere)."""
        preset = config.GAMING_PRESETS.get(nome_preset)
        if not isinstance(preset, dict):
            return False
        for chiave, val in preset.items():
            if chiave in self.bool_vars:
                self.bool_vars[chiave].set(bool(val))
        self._mostra_messaggio(f"Preset '{nome_preset}' caricato (clicca Save per applicare).", "#ffb74d")
        return True

    def ripristina_default(self):
        for chiave, ent in self.entries.items():
            default_val = config.USER_SETTINGS_SCHEMA[chiave]["default"]
            ent.delete(0, tk.END)
            ent.insert(0, str(default_val))
        for chiave, var in self.bool_vars.items():
            var.set(bool(config.USER_SETTINGS_SCHEMA[chiave]["default"]))
        self._mostra_messaggio("Valori predefiniti caricati (clicca Save per applicare).", "#ffb74d")

    def _raccogli_valori_correnti(self) -> dict:
        valori = {chiave: ent.get().strip() for chiave, ent in self.entries.items()}
        for chiave, var in self.bool_vars.items():
            valori[chiave] = bool(var.get())
        return valori

    def esporta_profilo(self):
        """Esporta il profilo corrente (senza API Key) in un file JSON portabile."""
        dest = filedialog.asksaveasfilename(
            parent=self,
            title="Esporta profilo PC Agent AI",
            defaultextension=".json",
            initialfile="pc_agent_profile.json",
            filetypes=[("JSON files", "*.json")],
        )
        if not dest:
            return
        ok, msg = config.esporta_user_settings_json(dest, self._raccogli_valori_correnti())
        self._mostra_messaggio(msg, "#4ade80" if ok else "#ff5252")

    def importa_profilo(self):
        """Importa un profilo JSON nei campi della finestra (richiede Save per applicare)."""
        src = filedialog.askopenfilename(
            parent=self,
            title="Importa profilo PC Agent AI",
            filetypes=[("JSON files", "*.json")],
        )
        if not src:
            return
        ok, puliti, msg = config.importa_user_settings_json(src)
        if not ok:
            self._mostra_messaggio(msg, "#ff5252")
            return
        for chiave, val in puliti.items():
            if chiave in self.entries:
                self.entries[chiave].delete(0, tk.END)
                self.entries[chiave].insert(0, str(val))
            elif chiave in self.bool_vars:
                self.bool_vars[chiave].set(bool(val))
        self._mostra_messaggio(f"{msg} Clicca Save per applicare.", "#ffb74d")

    def salva(self):
        modello_precedente = config.GEMINI_MODEL
        valori = self._raccogli_valori_correnti()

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
