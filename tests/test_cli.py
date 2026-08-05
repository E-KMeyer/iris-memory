from __future__ import annotations

import json

from iris_memory.cli import main


def test_cli_forget_removes_payload_and_keeps_chain_valid(tmp_path, capsys):
    root = tmp_path / "store"
    assert main(["--store", str(root), "init"]) == 0
    capsys.readouterr()

    assert main(
        ["--store", str(root), "add", "classified marker", "--project", "demo"]
    ) == 0
    added = json.loads(capsys.readouterr().out)

    assert main(
        [
            "--store",
            str(root),
            "forget",
            added["id"],
            "--reason",
            "retention-policy",
        ]
    ) == 0
    redaction = json.loads(capsys.readouterr().out)
    assert redaction["target_event_id"] == added["id"]

    assert main(
        [
            "--store",
            str(root),
            "search",
            "classified marker",
            "--project",
            "demo",
            "--json",
        ]
    ) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert main(["--store", str(root), "verify", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"valid": True, "errors": []}
