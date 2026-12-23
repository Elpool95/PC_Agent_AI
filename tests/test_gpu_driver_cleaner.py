import base64
import json
from unittest.mock import patch

from modules import gpu_driver_cleaner


_PNPUTIL_SAMPLE_IT_EN = """
Nome pubblicato:    oem42.inf
Nome originale:     nv_dispig.inf
Nome provider:      NVIDIA
Nome classe:        Schede video
GUID classe:        {4d36e968-e325-11ce-bfc1-08002be10318}
Versione driver:    01/15/2026 32.0.15.7216

Published Name:     oem18.inf
Original Name:      nv_dispig.inf
Provider Name:      NVIDIA
Class Name:         Display adapters
Class GUID:         {4d36e968-e325-11ce-bfc1-08002be10318}
Driver Version:     08/10/2025 32.0.15.6094

Published Name:     oem9.inf
Original Name:      realtek.inf
Provider Name:      Realtek
Class Name:         Audio
Class GUID:         {4d36e96c-e325-11ce-bfc1-08002be10318}
Driver Version:     01/01/2025 6.0.9500.1
"""


def test_scansiona_driver_gpu_store_classifica_attivi_e_vecchi(tmp_path):
    local_app = tmp_path / "LocalAppData"
    dx_cache = local_app / "NVIDIA" / "DXCache"
    dx_cache.mkdir(parents=True)
    (dx_cache / "shader1.bin").write_bytes(b"a" * 2048)

    attivi_mock = [{
        "slot": "0000",
        "descrizione": "NVIDIA GeForce RTX 4070",
        "provider": "NVIDIA",
        "versione": "32.0.15.7216",
        "inf_path": "oem42.inf",
    }]

    res = gpu_driver_cleaner.scansiona_driver_gpu_store(
        enum_fn=lambda: _PNPUTIL_SAMPLE_IT_EN,
        attivi_fn=lambda: attivi_mock,
        cache_fn=lambda: gpu_driver_cleaner._scansiona_cache_shader_gpu(str(local_app)),
        wu_fn=lambda: {"attivo": False, "ExcludeWUDriversInQualityUpdate": None, "SearchOrderConfig": 1},
    )

    assert res["ok"] is True
    assert len(res["pacchetti_store"]) == 2
    assert [p["published_name"] for p in res["pacchetti_attivi"]] == ["oem42.inf"]
    assert [p["published_name"] for p in res["pacchetti_vecchi"]] == ["oem18.inf"]
    assert res["cache_shader"]["totale_file"] == 1
    assert res["blocco_wu"]["attivo"] is False
    assert "oem18.inf" in res["riepilogo"]


def test_pulisci_driver_vecchi_gpu_solo_vecchi_e_ddu_completo(tmp_path):
    local_app = tmp_path / "LocalAppData"
    dx_cache = local_app / "NVIDIA" / "DXCache"
    dx_cache.mkdir(parents=True)
    (dx_cache / "old.bin").write_bytes(b"x" * 1024)
    state_file = tmp_path / "state.json"

    fake_scan = {
        "pacchetti_store": [
            {"published_name": "oem42.inf", "attivo": True},
            {"published_name": "oem18.inf", "attivo": False},
            {"published_name": "bad_name.inf & calc", "attivo": False},
        ],
        "pacchetti_vecchi": [
            {"published_name": "oem18.inf", "attivo": False},
            {"published_name": "bad_name.inf & calc", "attivo": False},
        ],
        "blocco_wu": {"attivo": False, "ExcludeWUDriversInQualityUpdate": None, "SearchOrderConfig": 1},
    }

    calls = []

    def _fake_exec(exe, args, param_uac, timeout=90):
        calls.append((exe, args))
        return True, False, ""

    res_safe = gpu_driver_cleaner.pulisci_driver_vecchi_gpu(
        modalita="solo_vecchi",
        includi_cache_shader=True,
        blocca_wu=True,
        scan_fn=lambda: fake_scan,
        local_appdata=str(local_app),
        state_file=str(state_file),
        esegui_elevato_fn=_fake_exec,
    )

    assert res_safe["ok"] is True
    assert res_safe["pacchetti_rimossi"] == ["oem18.inf"]
    assert res_safe["cache_file_rimossi"] == 1
    assert not (dx_cache / "old.bin").exists()
    assert res_safe["blocco_wu_attivato"] is True

    b64_safe = calls[0][1][3]
    decoded_safe = base64.b64decode(b64_safe).decode("utf-16-le")
    assert "pnputil.exe /delete-driver oem18.inf" in decoded_safe
    assert "oem42.inf" not in decoded_safe
    assert "calc" not in decoded_safe
    assert "ExcludeWUDriversInQualityUpdate" in decoded_safe

    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert "wu_driver_block_snapshot" in saved

    # Modalità ddu_completo include anche il driver attivo con /uninstall /force
    calls.clear()
    res_full = gpu_driver_cleaner.pulisci_driver_vecchi_gpu(
        modalita="ddu_completo",
        includi_cache_shader=False,
        blocca_wu=False,
        scan_fn=lambda: fake_scan,
        state_file=str(state_file),
        esegui_elevato_fn=_fake_exec,
    )
    assert res_full["ok"] is True
    assert set(res_full["pacchetti_rimossi"]) == {"oem42.inf", "oem18.inf"}
    decoded_full = base64.b64decode(calls[0][1][3]).decode("utf-16-le")
    assert "/uninstall /force" in decoded_full
    assert "riavvia" in res_full["messaggio"].lower()


def test_pulisci_driver_vecchi_gpu_dast_e_uac_annullato():
    res_bad = gpu_driver_cleaner.pulisci_driver_vecchi_gpu(modalita="rm -rf")
    assert res_bad["ok"] is False
    assert "non valida" in res_bad["messaggio"].lower()

    assert gpu_driver_cleaner._valida_oem_inf("oem12.inf") == "oem12.inf"
    assert gpu_driver_cleaner._valida_oem_inf("oem12.inf & calc") is None
    assert gpu_driver_cleaner._valida_oem_inf("../oem12.inf") is None

    fake_scan = {
        "pacchetti_vecchi": [{"published_name": "oem18.inf", "attivo": False}],
        "pacchetti_store": [{"published_name": "oem18.inf", "attivo": False}],
        "blocco_wu": {"attivo": True},
    }
    res_uac = gpu_driver_cleaner.pulisci_driver_vecchi_gpu(
        modalita="solo_vecchi",
        includi_cache_shader=False,
        blocca_wu=False,
        scan_fn=lambda: fake_scan,
        esegui_elevato_fn=lambda *a, **kw: (False, True, "annullato"),
    )
    assert res_uac["ok"] is False
    assert "annullata" in res_uac["messaggio"].lower()


def test_imposta_blocco_driver_wu_attiva_e_ripristina(tmp_path):
    state_file = tmp_path / "state.json"
    with patch("modules.gpu_driver_cleaner.stato_blocco_driver_wu", return_value={
        "attivo": False,
        "ExcludeWUDriversInQualityUpdate": None,
        "SearchOrderConfig": 1,
    }):
        msg_on = gpu_driver_cleaner.imposta_blocco_driver_wu(
            blocca=True,
            state_file=str(state_file),
            esegui_elevato_fn=lambda *a, **kw: (True, False, ""),
        )
    assert "attivato" in msg_on.lower()
    assert state_file.exists()

    with patch("modules.gpu_driver_cleaner.stato_blocco_driver_wu", return_value={
        "attivo": True,
        "ExcludeWUDriversInQualityUpdate": 1,
        "SearchOrderConfig": 0,
    }):
        msg_off = gpu_driver_cleaner.imposta_blocco_driver_wu(
            blocca=False,
            state_file=str(state_file),
            esegui_elevato_fn=lambda *a, **kw: (True, False, ""),
        )
    assert "ripristinate" in msg_off.lower()
    assert not state_file.exists()
