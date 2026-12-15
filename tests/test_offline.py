"""The whole deterministic path runs with every network connection refused."""

import socket

import pytest
from fastapi.testclient import TestClient

from bankguard.cli import main
from bankguard.core.settings import Settings
from bankguard.web.app import create_app


@pytest.fixture
def no_network(monkeypatch):
    attempts = []

    def refuse(self, address, *args, **kwargs):
        attempts.append(address)
        raise OSError(f"network blocked in test: {address}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", lambda address, *a, **k: refuse(None, address))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: refuse(None, a[:2]))
    monkeypatch.delenv("BANKGUARD_OLLAMA_MODEL", raising=False)
    return attempts


def test_seed_train_investigate_export_and_web_without_network(tmp_path, no_network, capsys):
    home = str(tmp_path)
    main(["--home", home, "seed"])
    main(["--home", home, "train"])
    capsys.readouterr()
    main(["--home", home, "incidents", "--limit", "1"])
    incident = capsys.readouterr().out.split()[1]
    main(["--home", home, "investigate", incident])
    main(["--home", home, "investigate", incident, "--agent"])  # no model configured: labelled fallback
    out = capsys.readouterr().out
    assert "Mode: fallback" in out and "No local model is configured" in out
    main(["--home", home, "export", incident])
    assert "Checksums: match" in capsys.readouterr().out
    client = TestClient(create_app(Settings(home=tmp_path, ollama_model=None)))
    assert client.get(f"/incidents/{incident}").status_code == 200
    assert no_network == []
