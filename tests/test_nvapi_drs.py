from unittest.mock import patch

from modules import nvapi_drs


def test_apri_pannello_nvidia_usa_nvcplui_se_presente(tmp_path):
    fake_exe = tmp_path / "NVIDIA Corporation" / "Control Panel Client" / "nvcplui.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_text("stub", encoding="utf-8")

    with patch.dict("os.environ", {"ProgramFiles": str(tmp_path)}), \
         patch("modules.nvapi_drs.subprocess.Popen") as m_popen:
        assert nvapi_drs.apri_pannello_nvidia() is True

    m_popen.assert_called_once()
    assert m_popen.call_args[0][0] == [str(fake_exe)]


def test_apri_pannello_nvidia_usa_app_id_uwp_verificato():
    valid_id = "NVIDIACorp.NVIDIAControlPanel_56jybvy8sckqj!NVIDIACorp.NVIDIAControlPanel"
    with patch("modules.nvapi_drs.os.path.isfile", return_value=False), \
         patch("modules.nvapi_drs.subprocess.check_output", return_value=valid_id), \
         patch("modules.nvapi_drs.os.startfile", create=True) as m_startfile:
        assert nvapi_drs.apri_pannello_nvidia() is True

    m_startfile.assert_called_once_with(f"shell:AppsFolder\\{valid_id}")


def test_apri_pannello_nvidia_fallback_nvidia_app():
    with patch("modules.nvapi_drs.os.path.isfile", return_value=False), \
         patch("modules.nvapi_drs.subprocess.check_output", return_value="com.nvidia.nvapp"), \
         patch("modules.nvapi_drs.os.startfile", create=True) as m_startfile:
        assert nvapi_drs.apri_pannello_nvidia() is True

    m_startfile.assert_called_once_with("shell:AppsFolder\\com.nvidia.nvapp")


def test_apri_pannello_nvidia_non_apre_documenti_se_assente_o_malformato():
    with patch("modules.nvapi_drs.os.path.isfile", return_value=False), \
         patch("modules.nvapi_drs.subprocess.check_output", return_value=""), \
         patch("modules.nvapi_drs.subprocess.Popen") as m_popen:
        assert nvapi_drs.apri_pannello_nvidia() is False
    m_popen.assert_not_called()

    # DAST: AppID con metacaratteri shell rifiutato
    with patch("modules.nvapi_drs.os.path.isfile", return_value=False), \
         patch("modules.nvapi_drs.subprocess.check_output", return_value="BadId & calc.exe"), \
         patch("modules.nvapi_drs.subprocess.Popen") as m_popen2:
        assert nvapi_drs.apri_pannello_nvidia() is False
    m_popen2.assert_not_called()
