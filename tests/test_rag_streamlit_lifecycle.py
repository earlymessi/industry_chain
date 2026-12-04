from types import SimpleNamespace
from unittest.mock import Mock

from metaforge.services import rag_streamlit as service


def test_live_python_launcher_does_not_mask_dead_streamlit_port(monkeypatch):
    launcher=Mock();launcher.poll.return_value=None
    monkeypatch.setattr(service,'_streamlit_proc',launcher)
    monkeypatch.setattr(service,'_port_open',lambda *a:False)
    assert service.streamlit_running() is False


def test_dead_owned_process_is_cleared(monkeypatch):
    launcher=Mock();launcher.poll.return_value=1
    monkeypatch.setattr(service,'_streamlit_proc',launcher)
    monkeypatch.setattr(service,'_port_open',lambda *a:False)
    assert not service.streamlit_running() and service._streamlit_proc is None


def test_windows_shutdown_stops_only_owned_launcher_tree(monkeypatch):
    launcher=Mock(pid=12345);launcher.poll.return_value=None
    run=Mock()
    monkeypatch.setattr(service,'_streamlit_proc',launcher)
    monkeypatch.setattr(service,'sys',SimpleNamespace(platform='win32'))
    monkeypatch.setattr(service.subprocess,'run',run)
    service.stop_streamlit()
    assert run.call_args.args[0]==['taskkill','/PID','12345','/T','/F']
    launcher.wait.assert_called_once_with(timeout=5)
    assert service._streamlit_proc is None


def test_shutdown_does_not_touch_an_unowned_external_service(monkeypatch):
    run=Mock()
    monkeypatch.setattr(service,'_streamlit_proc',None)
    monkeypatch.setattr(service.subprocess,'run',run)
    service.stop_streamlit()
    run.assert_not_called()
