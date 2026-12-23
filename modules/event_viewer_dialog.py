# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Finestra modale per visualizzare errori Windows Event Log e diagnostica sospensione/schermo."""

import os
import threading
import tkinter as tk
from tkinter import scrolledtext, ttk

from config import settings as config
from modules import windows_events

_BG_DARK = "#0b0f0c"
_BG_PANEL = "#0e1410"
_BG_INPUT = "#141e17"
_BORDER_CRT = "#2b4a33"
_FG_TEXT = "#d4f5dc"
_FONT_UI = ("Consolas", 8)
_FONT_MONO = ("Consolas", 8)

_ORE_MAP: dict[str, int] = {
    "1 ora": 1,
    "6 ore": 6,
    "24 ore": 24,
    "3 giorni": 72,
    "7 giorni": 168,
}

_CAT_LABEL_TO_KEY: dict[str, str] = {
    "Tutti": "tutti",
    "Sospensione & Schermo": "power_sleep",
    "GPU & Display": "gpu_display",
    "Dischi & Storage": "disk_storage",
    "Crash App": "app_crash",
}


class EventViewerDialog(tk.Toplevel):
    """Finestra di diagnostica Windows Event Log e analisi sospensione/schermo."""

    def __init__(self, parent, on_ask_ai=None, auto_load: bool = True):
        super().__init__(parent)
        self.on_ask_ai = on_ask_ai
        self._eventi_correnti: list[dict] = []
        self._eventi_filtrati: list[dict] = []
        self._caricamento_attivo = False
        self._ultimo_report_testo = ""

        self.title("Windows Event & Diagnostics — PC Agent AI")
        self.configure(bg=_BG_DARK)
        self.geometry("760x500")
        self.minsize(660, 420)
        self.transient(parent)

        icon_path = os.path.join(config.BASE_DIR, "doc", "assets", "icon.ico")
        if os.path.isfile(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

        self._configura_stile_ttk()
        self._costruisci_ui()
        if auto_load:
            self.aggiorna_eventi()

    def _configura_stile_ttk(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "WinErr.Treeview",
            background=_BG_INPUT,
            foreground=_FG_TEXT,
            fieldbackground=_BG_INPUT,
            borderwidth=0,
            rowheight=19,
            font=_FONT_MONO,
        )
        style.configure(
            "WinErr.Treeview.Heading",
            background="#141e17",
            foreground="#ffd54f",
            relief="flat",
            font=("Consolas", 8, "bold"),
        )
        style.map(
            "WinErr.Treeview",
            background=[("selected", "#1b5e20")],
            foreground=[("selected", "#d9f99d")],
        )
        style.configure(
            "WinErr.TCombobox",
            fieldbackground=_BG_INPUT,
            background="#141e17",
            foreground="#d9f99d",
            arrowcolor="#4ade80",
            bordercolor=_BORDER_CRT,
            lightcolor=_BORDER_CRT,
            darkcolor=_BORDER_CRT,
            insertcolor="#4ade80",
            padding=2,
        )
        style.map(
            "WinErr.TCombobox",
            fieldbackground=[("readonly", _BG_INPUT)],
            foreground=[("readonly", "#d9f99d")],
            selectbackground=[("readonly", "#1b5e20")],
            selectforeground=[("readonly", "#d9f99d")],
        )
        for orient in ("Vertical", "Horizontal"):
            style.configure(
                f"WinErr.{orient}.TScrollbar",
                background="#141e17",
                troughcolor=_BG_DARK,
                bordercolor=_BORDER_CRT,
                arrowcolor="#4ade80",
            )

    def _costruisci_ui(self) -> None:
        self._costruisci_barra_filtri()
        self._costruisci_footer()
        self._costruisci_area_centrale()

    def _costruisci_barra_filtri(self) -> None:
        top = tk.Frame(
            self, bg=_BG_PANEL, padx=8, pady=6,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        top.pack(fill=tk.X, padx=8, pady=(6, 4))
        for col_ctrl in (1, 3, 5, 7):
            top.columnconfigure(col_ctrl, weight=1, uniform="evt_ctrl")

        self.var_registro = tk.StringVar(value="System")
        self.var_livello = tk.StringVar(value="Critical,Error")
        self.var_periodo = tk.StringVar(value="24 ore")
        self.var_categoria = tk.StringVar(value="Tutti")
        self.var_cerca = tk.StringVar(value="")

        self._aggiungi_combo(top, 0, "Registro:", self.var_registro, ["System", "Application", "System + App"], 11)
        self._aggiungi_combo(
            top, 2, "Livello:", self.var_livello,
            ["Critical,Error", "All", "Critical", "Error", "Warning"], 13,
        )
        self._aggiungi_combo(top, 4, "Periodo:", self.var_periodo, list(_ORE_MAP.keys()), 9)
        self._aggiungi_combo(top, 6, "Focus:", self.var_categoria, list(_CAT_LABEL_TO_KEY.keys()), 18)

        tk.Label(top, text="Cerca:", bg=_BG_PANEL, fg="#b8f2c2", font=_FONT_UI, anchor="w").grid(
            row=1, column=0, sticky="w", padx=(2, 4), pady=(6, 0)
        )
        self.entry_cerca = tk.Entry(
            top,
            textvariable=self.var_cerca,
            bg=_BG_INPUT,
            fg="#d9f99d",
            insertbackground="#4ade80",
            relief=tk.FLAT,
            highlightbackground=_BORDER_CRT,
            highlightthickness=1,
            font=_FONT_UI,
        )
        self.entry_cerca.grid(row=1, column=1, columnspan=3, sticky="nsew", padx=(0, 8), pady=(6, 0), ipady=2)
        self.var_cerca.trace_add("write", lambda *_: self._applica_filtro_locale())

        self.btn_aggiorna = tk.Button(
            top,
            text="Aggiorna",
            bg="#141e17",
            fg="#b8f2c2",
            activebackground="#1f3326",
            activeforeground="#d9f99d",
            font=("Consolas", 8, "bold"),
            relief=tk.FLAT,
            highlightbackground=_BORDER_CRT,
            highlightthickness=1,
            cursor="hand2",
            padx=8,
            pady=2,
            command=self.aggiorna_eventi,
        )
        self.btn_aggiorna.grid(row=1, column=4, columnspan=2, sticky="nsew", padx=(0, 8), pady=(6, 0))

        self.btn_diag_sleep = tk.Button(
            top,
            text="Diagnostica Sospensione",
            bg="#1b5e20",
            fg="#d9f99d",
            activebackground="#2e7d32",
            activeforeground="#ffffff",
            font=("Consolas", 8, "bold"),
            relief=tk.FLAT,
            highlightbackground="#4ade80",
            highlightthickness=1,
            cursor="hand2",
            padx=8,
            pady=2,
            command=self.esegui_diagnostica_sospensione,
        )
        self.btn_diag_sleep.grid(row=1, column=6, columnspan=2, sticky="nsew", pady=(6, 0))

    def _aggiungi_combo(
        self,
        parent: tk.Frame,
        col: int,
        label: str,
        var: tk.StringVar,
        values: list[str],
        width: int,
    ) -> ttk.Combobox:
        tk.Label(parent, text=label, bg=_BG_PANEL, fg="#cccccc", font=_FONT_UI, anchor="w").grid(
            row=0, column=col, sticky="w", padx=(2, 4)
        )
        cb = ttk.Combobox(
            parent, textvariable=var, values=values, state="readonly",
            width=width, style="WinErr.TCombobox", font=_FONT_UI,
        )
        cb.grid(row=0, column=col + 1, sticky="ew", padx=(0, 8 if col < 6 else 0))
        cb.bind("<<ComboboxSelected>>", lambda _e: self.aggiorna_eventi())
        return cb

    def _costruisci_area_centrale(self) -> None:
        paned = tk.PanedWindow(self, orient=tk.VERTICAL, bg=_BG_DARK, sashwidth=5, sashrelief=tk.FLAT)
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        tree_frame = tk.Frame(
            paned, bg=_BG_INPUT,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        cols = ("level", "time", "log", "provider", "id", "message")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", style="WinErr.Treeview")

        headings = [
            ("level", "Livello", 72, tk.W, False),
            ("time", "Data / Ora", 132, tk.W, False),
            ("log", "Registro", 76, tk.W, False),
            ("provider", "Origine (Provider)", 165, tk.W, False),
            ("id", "ID", 52, tk.CENTER, False),
            ("message", "Messaggio", 340, tk.W, True),
        ]
        for col, title, width, anchor, stretch in headings:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, minwidth=50, anchor=anchor, stretch=stretch)

        self.tree.tag_configure("Critical", foreground="#ff5252")
        self.tree.tag_configure("Error", foreground="#ff8a65")
        self.tree.tag_configure("Warning", foreground="#ffd54f")

        yscroll = ttk.Scrollbar(
            tree_frame, orient=tk.VERTICAL, command=self.tree.yview,
            style="WinErr.Vertical.TScrollbar",
        )
        xscroll = ttk.Scrollbar(
            tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview,
            style="WinErr.Horizontal.TScrollbar",
        )
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        yscroll.pack(side=tk.RIGHT, fill=tk.Y)
        xscroll.pack(side=tk.BOTTOM, fill=tk.X)
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._su_selezione_evento)

        detail_frame = tk.Frame(
            paned, bg=_BG_PANEL,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        self.txt_dettaglio = scrolledtext.ScrolledText(
            detail_frame,
            height=9,
            wrap=tk.WORD,
            bg=_BG_INPUT,
            fg=_FG_TEXT,
            font=_FONT_MONO,
            state=tk.DISABLED,
            relief=tk.FLAT,
            padx=8,
            pady=8,
        )
        self.txt_dettaglio.pack(fill=tk.BOTH, expand=True)

        paned.add(tree_frame, minsize=210)
        paned.add(detail_frame, minsize=140)

    def _costruisci_footer(self) -> None:
        footer = tk.Frame(
            self, bg=_BG_PANEL, padx=8, pady=6,
            highlightbackground=_BORDER_CRT, highlightthickness=1,
        )
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=8, pady=(2, 8))

        self.lbl_stato = tk.Label(
            footer,
            text="Pronto.",
            bg=_BG_PANEL,
            fg="#9e9e9e",
            font=_FONT_UI,
            anchor="w",
        )
        self.lbl_stato.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.btn_chiudi = tk.Button(
            footer,
            text="Chiudi",
            bg="#261616",
            fg="#ffb74d",
            activebackground="#3d2222",
            activeforeground="#ffd54f",
            font=("Consolas", 8, "bold"),
            relief=tk.FLAT,
            highlightbackground="#4a2b2b",
            highlightthickness=1,
            padx=10,
            pady=2,
            command=self.destroy,
        )
        self.btn_chiudi.pack(side=tk.RIGHT, padx=(6, 0))

        self.btn_copia = tk.Button(
            footer,
            text="Copia Dettaglio",
            bg="#141e17",
            fg="#b8f2c2",
            activebackground="#1f3326",
            activeforeground="#d9f99d",
            font=("Consolas", 8, "bold"),
            relief=tk.FLAT,
            highlightbackground=_BORDER_CRT,
            highlightthickness=1,
            padx=9,
            pady=2,
            command=self.copia_dettaglio,
        )
        self.btn_copia.pack(side=tk.RIGHT, padx=(6, 0))

        if self.on_ask_ai is not None:
            self.btn_ask_ai = tk.Button(
                footer,
                text="Analizza con AI",
                bg="#1b5e20",
                fg="#d9f99d",
                activebackground="#2e7d32",
                activeforeground="#ffffff",
                font=("Consolas", 8, "bold"),
                relief=tk.FLAT,
                highlightbackground="#4ade80",
                highlightthickness=1,
                padx=9,
                pady=2,
                command=self.chiedi_ad_ai,
            )
            self.btn_ask_ai.pack(side=tk.RIGHT)
        else:
            self.btn_ask_ai = None

    def _imposta_stato(self, testo: str, colore: str = "#9e9e9e") -> None:
        if self.winfo_exists():
            self.lbl_stato.config(text=testo, fg=colore)

    def _imposta_dettaglio(self, testo: str) -> None:
        if not self.winfo_exists():
            return
        self._ultimo_report_testo = testo
        self.txt_dettaglio.config(state=tk.NORMAL)
        self.txt_dettaglio.delete("1.0", tk.END)
        self.txt_dettaglio.insert(tk.END, testo)
        self.txt_dettaglio.config(state=tk.DISABLED)

    def aggiorna_eventi(self) -> None:
        """Avvia in background la lettura degli Event Log secondo i filtri selezionati."""
        if self._caricamento_attivo:
            return
        self._caricamento_attivo = True
        self._imposta_stato("Caricamento eventi Windows in corso...", "#4fc3f7")

        reg = self.var_registro.get()
        lvl = self.var_livello.get()
        ore = _ORE_MAP.get(self.var_periodo.get(), 24)
        cat = _CAT_LABEL_TO_KEY.get(self.var_categoria.get(), "tutti")

        def _worker():
            res = windows_events.leggi_eventi_windows(
                registro=reg,
                livello=lvl,
                ore=ore,
                categoria=cat,
                limite=120,
            )
            if self.winfo_exists():
                self.after(0, self._on_eventi_caricati, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_eventi_caricati(self, res: dict) -> None:
        self._caricamento_attivo = False
        if not self.winfo_exists():
            return
        if not res.get("ok"):
            err = res.get("errore", "Errore lettura eventi.")
            self._eventi_correnti = []
            self._applica_filtro_locale()
            self._imposta_stato(err, "#ff5252")
            self._imposta_dettaglio(err)
            return

        self._eventi_correnti = res.get("eventi", [])
        self._applica_filtro_locale()
        conteggi = res.get("conteggi", {})
        tot = len(self._eventi_correnti)
        stato = (
            f"Trovati {tot} eventi — "
            f"Critical: {conteggi.get('Critical', 0)} | "
            f"Error: {conteggi.get('Error', 0)} | "
            f"Warning: {conteggi.get('Warning', 0)}"
        )
        colore = "#ff5252" if conteggi.get("Critical", 0) > 0 else "#81c784"
        self._imposta_stato(stato, colore)
        if not self._eventi_correnti:
            self._imposta_dettaglio("Nessun evento trovato con i filtri selezionati.")
        elif self._eventi_filtrati and self.tree.get_children():
            first_id = self.tree.get_children()[0]
            self.tree.selection_set(first_id)
            self.tree.focus(first_id)
            self._su_selezione_evento()

    def _applica_filtro_locale(self) -> None:
        query = self.var_cerca.get().strip().lower()
        for item in self.tree.get_children():
            self.tree.delete(item)

        self._eventi_filtrati = []
        for idx, ev in enumerate(self._eventi_correnti):
            haystack = f"{ev.get('provider', '')} {ev.get('id', '')} {ev.get('message', '')}".lower()
            if query and query not in haystack:
                continue
            self._eventi_filtrati.append(ev)
            msg_flat = ev.get("message", "").replace("\r", " ").replace("\n", " ")[:140]
            tag = ev.get("level", "")
            self.tree.insert(
                "",
                tk.END,
                iid=str(len(self._eventi_filtrati) - 1),
                values=(
                    ev.get("level", ""),
                    ev.get("time", ""),
                    ev.get("log_name", ""),
                    ev.get("provider", ""),
                    ev.get("id", ""),
                    msg_flat,
                ),
                tags=(tag,) if tag in ("Critical", "Error", "Warning") else (),
            )
            _ = idx

    def _su_selezione_evento(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        try:
            idx = int(sel[0])
        except (TypeError, ValueError):
            return
        if idx < 0 or idx >= len(self._eventi_filtrati):
            return
        ev = self._eventi_filtrati[idx]
        dettaglio = (
            f"Livello  : {ev.get('level')}\n"
            f"Data/Ora : {ev.get('time')}\n"
            f"Registro : {ev.get('log_name')}\n"
            f"Origine  : {ev.get('provider')}\n"
            f"Event ID : {ev.get('id')}\n"
            f"{'-' * 60}\n"
            f"{ev.get('message')}"
        )
        self._imposta_dettaglio(dettaglio)

    def esegui_diagnostica_sospensione(self) -> None:
        """Esegue la diagnostica dedicata su timeout schermo, sospensione e log Power/Display."""
        if self._caricamento_attivo:
            return
        self._caricamento_attivo = True
        self.var_registro.set("System")
        self.var_livello.set("All")
        self.var_periodo.set("3 giorni")
        self.var_categoria.set("Sospensione & Schermo")
        self._imposta_stato("Analisi sospensione, powercfg ed eventi Power/Display in corso...", "#4fc3f7")

        def _worker():
            diag = windows_events.ottieni_diagnostica_sospensione()
            report = windows_events.formatta_report_sospensione(diag)
            if self.winfo_exists():
                self.after(0, self._on_diagnostica_pronta, diag, report)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_diagnostica_pronta(self, diag: dict, report: str) -> None:
        self._caricamento_attivo = False
        if not self.winfo_exists():
            return
        self._eventi_correnti = diag.get("eventi", [])
        self._applica_filtro_locale()
        self._imposta_dettaglio(report)
        avvisi = diag.get("avvisi") or []
        if avvisi:
            self._imposta_stato(f"Diagnostica completata: {len(avvisi)} avvisi rilevati.", "#ffb74d")
        else:
            self._imposta_stato("Diagnostica sospensione completata.", "#81c784")

    def copia_dettaglio(self) -> None:
        """Copia negli appunti il testo mostrato nel pannello dettagli."""
        testo = self._ultimo_report_testo.strip()
        if not testo:
            return
        self.clipboard_clear()
        self.clipboard_append(testo)
        self._imposta_stato("Dettaglio copiato negli appunti.", "#81c784")

    def chiedi_ad_ai(self) -> None:
        """Invia l'evento o il report selezionato alla chat AI principale per l'analisi."""
        if self.on_ask_ai is None:
            return
        testo = self._ultimo_report_testo.strip()
        if not testo:
            self._imposta_stato("Seleziona prima un evento o esegui una diagnostica.", "#ffb74d")
            return
        prompt = (
            "Analizza questo evento/report di Windows e spiegami la probabile causa e i passi per risolvere:\n\n"
            f"{testo[:2500]}"
        )
        self.on_ask_ai(prompt)
