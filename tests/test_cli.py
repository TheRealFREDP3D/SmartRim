
from unittest.mock import MagicMock, patch

import pytest
import requests

from smartrim import cli, counselor
from smartrim.mcp_client import McpClient


def test_mcp_client_ping_success():
    client = McpClient("http://localhost:8787/")
    with patch("requests.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_post.return_value = mock_resp

        ok, err = client.ping(timeout=1.0)
        assert ok is True
        assert err is None
        mock_post.assert_called_once()


def test_mcp_client_ping_failure():
    client = McpClient("http://localhost:8787/")
    with patch("requests.post", side_effect=requests.exceptions.ConnectionError("Connection refused")):
        ok, err = client.ping(timeout=1.0)
        assert ok is False
        assert "Connection refused" in err


def test_counselor_ping():
    with patch.object(counselor._client, "ping", return_value=(True, None)) as mock_ping:
        ok, err = counselor.ping()
        assert ok is True
        assert err is None
        mock_ping.assert_called_once()


def test_cli_run_ping():
    with patch.object(cli.c, "ping", return_value=(True, None)):
        res = cli.run_ping()
        assert res["status"] == "connected"
        assert res["error"] is None

    with patch.object(cli.c, "ping", return_value=(False, "timeout")):
        res = cli.run_ping()
        assert res["status"] == "offline"
        assert res["error"] == "timeout"


def test_cli_check_connection():
    with patch.object(cli.c, "ping", return_value=(True, None)):
        assert cli.check_connection() is True

    with patch.object(cli.c, "ping", return_value=(False, "Connection refused")):
        assert cli.check_connection() is False


@pytest.mark.parametrize("argv", [[], ["--http"], ["--help"]])
def test_cli_mcp_server_forwards_argv(argv):
    with patch("smartrim.simple_mcp_server.main") as server_main:
        assert cli.run_mcp_server(argv) == 0
    server_main.assert_called_once_with(argv)


def test_cli_mcp_server_disabled_http_reaches_server_parser(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["mcp-server", "--http"])
    assert exc.value.code == 2
    assert "legacy HTTP/SSE transport is disabled" in capsys.readouterr().err


def test_mod_status_reports_offline_without_reading_state(monkeypatch, capsys):
    class OfflineClient:
        def ping(self):
            return False, "connection refused"

    monkeypatch.setattr(cli.mc, "ModClient", OfflineClient)
    assert cli.run_mod_status([]) == 1
    assert "connection refused" in capsys.readouterr().out


def test_mod_status_prints_colony_summary_and_time(monkeypatch, capsys):
    class ConnectedClient:
        def ping(self):
            return True, None

        def get_mode(self):
            return "counselor"

        def get_summary(self):
            return {
                "colonists": {"total": 3, "downed": 1},
                "resources": {"food": 12, "medicine": 4, "silver": 20},
                "threats": 2,
                "biome": "Temperate forest",
            }

        def get_time(self):
            return {"date": "3rd of Aprimay, 5500", "tick": 123}

    monkeypatch.setattr(cli.mc, "ModClient", ConnectedClient)
    assert cli.run_mod_status([]) == 0
    output = capsys.readouterr().out
    assert "Mode: counselor" in output
    assert "Colonists: 3 (downed: 1)" in output
    assert "Food: 12, Medicine: 4, Silver: 20" in output
    assert "Game time: 3rd of Aprimay, 5500 (tick 123)" in output


def test_mod_monitor_refuses_offline_server(monkeypatch, capsys):
    class OfflineMonitor:
        def is_mod_available(self):
            return False

        def run(self, poll_interval):
            raise AssertionError("offline monitor must not poll")

    monkeypatch.setattr("smartrim.mod_monitor.ModMonitor", OfflineMonitor)
    assert cli.run_mod_monitor([]) == 1
    assert "Mod server not reachable" in capsys.readouterr().err


def test_mod_monitor_forwards_interval_and_stops_on_interrupt(monkeypatch):
    calls = []

    class InterruptedMonitor:
        def is_mod_available(self):
            return True

        def run(self, poll_interval):
            calls.append(("run", poll_interval))
            raise KeyboardInterrupt

        def stop(self):
            calls.append(("stop",))

    monkeypatch.setattr("smartrim.mod_monitor.ModMonitor", InterruptedMonitor)
    assert cli.run_mod_monitor(["5"]) == 0
    assert calls == [("run", 5.0), ("stop",)]
