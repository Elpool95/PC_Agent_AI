# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Componenti ASCII / Code-Particle in stile Commodore 64 + Fallout RobCo Terminal."""

import tkinter as tk

# Ritratto ASCII ad alta densità (16 righe, Consolas 8) ispirato al profilo cybernetico
# che si dissolve a sinistra in frammenti di codice e token C64/RobCo.
ASCII_PORTRAIT_LINES: tuple[tuple[tuple[str, str], ...], ...] = (
    (
        ("  ·  .  ", "ascii_dim"),
        ("var ", "ascii_cyan"),
        ("0xA1", "ascii_dim"),
        (" fn(){", "ascii_cyan"),
        ("::##", "ascii_amber"),
        ("▓▓@@", "ascii_gold"),
        ("      ", "ascii_dim"),
    ),
    (
        (" ·  ; ", "ascii_dim"),
        ("SYS ", "ascii_cyan"),
        ("49152", "ascii_green"),
        (" {cpu}", "ascii_cyan"),
        ("::###", "ascii_amber"),
        ("████@", "ascii_gold"),
        ("    ", "ascii_dim"),
    ),
    (
        ("   · ", "ascii_dim"),
        ("POKE ", "ascii_cyan"),
        ("53280", "ascii_green"),
        (" [0]", "ascii_dim"),
        (".:##", "ascii_amber"),
        ("▓▓████@", "ascii_gold"),
        ("   ", "ascii_dim"),
    ),
    (
        (" · ", "ascii_dim"),
        ("let ", "ascii_cyan"),
        ("x=0x7F ", "ascii_green"),
        ("gpu:", "ascii_amber"),
        (":.##", "ascii_amber"),
        ("██▓▓██@", "ascii_gold"),
        ("  ", "ascii_dim"),
    ),
    (
        ("  // ", "ascii_dim"),
        ("if(irq)", "ascii_cyan"),
        (" msi ", "ascii_green"),
        ("· ", "ascii_dim"),
        ("::#", "ascii_amber"),
        ("▓█", "ascii_gold"),
        ("░▒", "ascii_cyan"),
        ("███@", "ascii_gold"),
        (" ", "ascii_dim"),
    ),
    (
        (" · ", "ascii_dim"),
        ("for(i=0;", "ascii_cyan"),
        ("i<N;", "ascii_green"),
        ("++i)", "ascii_cyan"),
        (" · ", "ascii_dim"),
        ("#▓", "ascii_amber"),
        ("███", "ascii_gold"),
        ("@@> ", "ascii_gold"),
    ),
    (
        ("   ", "ascii_dim"),
        ("ram.free", "ascii_cyan"),
        ("()", "ascii_green"),
        (" · ", "ascii_dim"),
        ("0x00 ", "ascii_amber"),
        (":#", "ascii_amber"),
        ("▓███", "ascii_gold"),
        ("██> ", "ascii_gold"),
    ),
    (
        (" · ", "ascii_dim"),
        ("PEEK(", "ascii_cyan"),
        ("64", "ascii_green"),
        (") ", "ascii_cyan"),
        ("net.ms", "ascii_green"),
        (" ::", "ascii_amber"),
        ("#▓▓███", "ascii_gold"),
        ("@ ", "ascii_gold"),
    ),
    (
        ("  ; ", "ascii_dim"),
        ("drs.fps", "ascii_cyan"),
        ("=141", "ascii_green"),
        (" · ", "ascii_dim"),
        (":.##", "ascii_amber"),
        ("▓▓███", "ascii_gold"),
        ("@@  ", "ascii_gold"),
    ),
    (
        (" · ", "ascii_dim"),
        ("ddu.clean", "ascii_cyan"),
        ("()", "ascii_green"),
        (" { ", "ascii_amber"),
        ("::##", "ascii_amber"),
        ("██▓▓█", "ascii_gold"),
        ("@\\  ", "ascii_gold"),
    ),
    (
        ("   · ", "ascii_dim"),
        ("LOAD\"", "ascii_cyan"),
        ("*", "ascii_gold"),
        ("\",8,1", "ascii_cyan"),
        (" ·", "ascii_dim"),
        (":#", "ascii_amber"),
        ("▓▓███", "ascii_gold"),
        ("@  ", "ascii_gold"),
    ),
    (
        (" ·  ", "ascii_dim"),
        ("ai.eval", "ascii_cyan"),
        ("(x)", "ascii_green"),
        (" · ", "ascii_dim"),
        ("::##", "ascii_amber"),
        ("▓▓███", "ascii_gold"),
        ("@   ", "ascii_gold"),
    ),
    (
        ("   ", "ascii_dim"),
        ("io.nvme", "ascii_cyan"),
        ("==OK", "ascii_green"),
        (" ·", "ascii_dim"),
        (".:##", "ascii_amber"),
        ("▓▓██", "ascii_gold"),
        ("@@   ", "ascii_gold"),
    ),
    (
        (" · ", "ascii_dim"),
        ("READY.", "ascii_cyan"),
        (" 0xFF", "ascii_green"),
        (" · ", "ascii_dim"),
        (":#", "ascii_amber"),
        ("▓██", "ascii_gold"),
        ("@@    ", "ascii_gold"),
    ),
    (
        ("   ·  ", "ascii_dim"),
        ("return ", "ascii_cyan"),
        ("0;", "ascii_green"),
        ("  · ", "ascii_dim"),
        (":#", "ascii_amber"),
        ("▓█", "ascii_gold"),
        ("@     ", "ascii_gold"),
    ),
    (
        ("  ·    ", "ascii_dim"),
        ("} //", "ascii_cyan"),
        (" end ", "ascii_dim"),
        ("· ", "ascii_dim"),
        (":.", "ascii_amber"),
        ("#@", "ascii_gold"),
        ("      ", "ascii_dim"),
    ),
)

_ASCII_TAG_COLORS: dict[str, str] = {
    "ascii_dim": "#3d5a45",
    "ascii_cyan": "#4fc3f7",
    "ascii_green": "#4ade80",
    "ascii_amber": "#ffb74d",
    "ascii_gold": "#ffd54f",
    "ascii_white": "#d9f99d",
}


def configura_tag_ascii(text_widget: tk.Text) -> None:
    """Registra i tag monospace colorati su un widget Text/ScrolledText."""
    font_ascii = ("Consolas", 8)
    font_ascii_bold = ("Consolas", 8, "bold")
    for tag, color in _ASCII_TAG_COLORS.items():
        use_bold = tag in ("ascii_gold", "ascii_white", "ascii_green")
        text_widget.tag_config(tag, foreground=color, font=font_ascii_bold if use_bold else font_ascii)


def formatta_barra_ascii(percent: float, width: int = 12) -> str:
    """Formatta una barra di avanzamento ASCII/Unicode compatta (es. '[██████░░░░░░] 50%')."""
    try:
        pct = max(0.0, min(100.0, float(percent)))
    except (TypeError, ValueError):
        pct = 0.0
    filled = round((pct / 100.0) * width)
    return f"[{'█' * filled}{'░' * (width - filled)}] {round(pct)}%"


def mini_barra_crt(percent: float | None, width: int = 6) -> str:
    """Restituisce una mini-barra CRT stile Pip-Boy/C64 (es. '[███░░░]')."""
    if percent is None:
        return f"[{'░' * width}]"
    try:
        pct = max(0.0, min(100.0, float(percent)))
    except (TypeError, ValueError):
        return f"[{'░' * width}]"
    filled = round((pct / 100.0) * width)
    return f"[{'█' * filled}{'░' * (width - filled)}]"


def mini_barra_crt_segmenti(
    percent: float | None,
    active_col: str,
    width: int = 6,
    dim_col: str = "#3d5e46",
    bracket_col: str = "#5b8a67",
) -> list[tuple[str, str]]:
    """Restituisce segmenti colorati per '[█░░░░░]' separando '█' acceso da '░' attenuato."""
    if percent is None:
        return [("[", bracket_col), ("░" * width, dim_col), ("]", bracket_col)]
    try:
        pct = max(0.0, min(100.0, float(percent)))
    except (TypeError, ValueError):
        return [("[", bracket_col), ("░" * width, dim_col), ("]", bracket_col)]
    filled = round((pct / 100.0) * width)
    empty = width - filled
    segs: list[tuple[str, str]] = [("[", bracket_col)]
    if filled > 0:
        segs.append(("█" * filled, active_col))
    if empty > 0:
        segs.append(("░" * empty, dim_col))
    segs.append(("]", bracket_col))
    return segs


def indicatore_temp_crt(temp_c: float | None, warn: float, crit: float) -> str:
    """Restituisce un tag termico CRT stile RobCo/Pip-Boy ('[COOL]', '[WARM]', '[HOT!]')."""
    if temp_c is None:
        return "[N/D]"
    try:
        t = float(temp_c)
    except (TypeError, ValueError):
        return "[N/D]"
    if t >= crit:
        return "[HOT!]"
    if t >= warn:
        return "[WARM]"
    return "[COOL]"


_FAN_ROTOR_FRAMES = ("|", "/", "-", "\\")


def rotore_ventola_crt(ciclo: int, valore_rpm_o_pct: str | float | None = None) -> str:
    """Restituisce un rotore ASCII animato ('[|]', '[/]', '[-]', '[\\]') se la ventola gira, altrimenti '[·]'."""
    if valore_rpm_o_pct is not None:
        txt = str(valore_rpm_o_pct).strip()
        if txt in ("", "0", "0%", "0 RPM", "N/D"):
            return "[·]"
    return f"[{_FAN_ROTOR_FRAMES[int(ciclo) % len(_FAN_ROTOR_FRAMES)]}]"


SIMBOLI_TELEMETRIA_CRT: dict[str, str] = {
    "cpu": "≡[▣]≡",
    "ram": "[▤]",
    "disk": "[⛁]",
    "net": "[⇄]",
    "psu": "[⚡]",
}


def simbolo_fulmine_crt() -> str:
    """Restituisce il micro-simbolo CRT fulmine per la riga PSU."""
    return SIMBOLI_TELEMETRIA_CRT["psu"]


def simbolo_telemetria_crt(chiave: str) -> str:
    """Restituisce il micro-simbolo CRT per un componente ('cpu', 'ram', 'disk', 'net', 'psu')."""
    return SIMBOLI_TELEMETRIA_CRT.get(str(chiave or "").lower(), "")


def renderizza_header_telemetria(parent: tk.Widget) -> tk.Frame:
    """Crea l'intestazione CRT in stile Commodore 64 + Fallout RobCo Terminal."""
    bar = tk.Frame(parent, bg="#0e1410")
    bar.pack(fill=tk.X, padx=6, pady=(3, 1))
    segs = (
        ("**** ", "#4fc3f7"),
        ("PC AGENT AI // ROBCO-C64 TERMINAL", "#ffd54f"),
        (" ****  ", "#4fc3f7"),
        ("64K SYS · VAULT-TEC PIP-OS · ", "#4ade80"),
        ("READY.", "#d9f99d"),
    )
    for txt, col in segs:
        tk.Label(bar, text=txt, fg=col, bg="#0e1410", font=("Consolas", 8, "bold"), bd=0, padx=0, pady=0).pack(side=tk.LEFT)
    return bar


def renderizza_banner_ascii(
    text_widget: tk.Text,
    info_righe: list[tuple[str, str]] | None = None,
) -> None:
    """Inserisce il ritratto ASCII ad alta densità con riepilogo RobCo/C64 nella console chat."""
    configura_tag_ascii(text_widget)
    righe_info = info_righe if info_righe is not None else [
        ("┌────────────────────────────────────────┐", "ascii_green"),
        ("│  ROBCO INDUSTRIES / C64-OS UNIFIED     │", "ascii_gold"),
        ("├────────────────────────────────────────┤", "ascii_green"),
        ("│  READY.                                │", "ascii_cyan"),
        ("│  SYS 49152 // TELEMETRIA LIVE ATTIVA   │", "ascii_white"),
        ("│  • CPU · RAM · DISCHI · GPU · RETE     │", "ascii_green"),
        ("│  • GAMING: FPS CAP · NET · MSI · ISLC  │", "ascii_amber"),
        ("│  • TOOLS : WIN ERRORS · GPU DDU · AI   │", "ascii_cyan"),
        ("│  LOAD \"*\",8,1                          │", "ascii_gold"),
        ("└────────────────────────────────────────┘", "ascii_green"),
    ]

    prev_state = str(text_widget.cget("state"))
    text_widget.config(state=tk.NORMAL)
    for idx, segs in enumerate(ASCII_PORTRAIT_LINES):
        for txt, tag in segs:
            text_widget.insert(tk.END, txt, tag)
        if 2 <= idx < 2 + len(righe_info):
            info_txt, info_tag = righe_info[idx - 2]
            text_widget.insert(tk.END, f"  {info_txt}", info_tag)
        text_widget.insert(tk.END, "\n")
    text_widget.insert(tk.END, "\n")
    text_widget.see(tk.END)
    text_widget.config(state=prev_state)
