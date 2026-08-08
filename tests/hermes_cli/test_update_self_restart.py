"""Regression tests for updates launched from inside a gateway service."""

from types import SimpleNamespace

import pytest

from hermes_cli import update_cmd


class TestSelfGatewayRestart:
    def test_external_update_keeps_normal_restart_path(self, monkeypatch):
        """An update outside the gateway must not create a deferred restart."""
        monkeypatch.setattr(
            update_cmd,
            "_is_current_process_descendant_of_gateway",
            lambda main_pid: False,
        )
        defer = lambda *args: pytest.fail("external update must not defer")
        monkeypatch.setattr(update_cmd, "_defer_systemd_gateway_restart", defer)

        assert (
            update_cmd._defer_self_gateway_restart_if_needed(
                "hermes-gateway", "user", 1234
            )
            is None
        )

    def test_self_update_defers_restart_instead_of_signaling_gateway(self, monkeypatch):
        """A cron child schedules an out-of-band restart and avoids the drain deadlock."""
        calls = []
        monkeypatch.setattr(
            update_cmd,
            "_is_current_process_descendant_of_gateway",
            lambda main_pid: main_pid == 1234,
        )
        monkeypatch.setattr(update_cmd.os, "getpid", lambda: 5678)
        monkeypatch.setattr(
            update_cmd,
            "_defer_systemd_gateway_restart",
            lambda *args: calls.append(args) or True,
        )

        result = update_cmd._defer_self_gateway_restart_if_needed(
            "hermes-gateway", "user", 1234
        )

        assert result is True
        assert calls == [("hermes-gateway", "user", 5678)]

    def test_self_update_reports_failed_schedule(self, monkeypatch):
        monkeypatch.setattr(
            update_cmd,
            "_is_current_process_descendant_of_gateway",
            lambda main_pid: True,
        )
        monkeypatch.setattr(update_cmd.os, "getpid", lambda: 5678)
        monkeypatch.setattr(
            update_cmd,
            "_defer_systemd_gateway_restart",
            lambda *args: False,
        )

        assert (
            update_cmd._defer_self_gateway_restart_if_needed(
                "hermes-gateway", "user", 1234
            )
            is False
        )

    @pytest.mark.parametrize(
        ("scope", "scope_flag"),
        [("user", "--user"), ("system", None)],
    )
    def test_deferred_restart_uses_transient_unit_and_waits_for_updater(
        self, monkeypatch, scope, scope_flag
    ):
        calls = []

        def fake_run(command, **kwargs):
            calls.append((command, kwargs))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(update_cmd.subprocess, "run", fake_run)

        assert update_cmd._defer_systemd_gateway_restart("hermes-gateway", scope, 5678)

        assert len(calls) == 1
        command, kwargs = calls[0]
        assert command[0] == "systemd-run"
        assert scope_flag in command if scope_flag else "--user" not in command
        assert "--no-block" in command
        assert "--collect" in command
        assert any(
            item.startswith("--unit=hermes-update-restart-5678-") for item in command
        )
        assert "/bin/sh" in command
        assert "kill -0" in command[command.index("-c") + 1]
        assert "sleep 2" in command[command.index("-c") + 1]
        expected_restart = [
            "systemctl",
            *(["--user"] if scope == "user" else []),
            "restart",
            "hermes-gateway",
        ]
        assert command[command.index("systemctl") :] == expected_restart
        assert kwargs["timeout"] == 10
