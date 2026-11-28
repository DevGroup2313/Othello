import sqlite3

import httpx
import pytest

from othello import audit
from othello.netguard import OfflineModeError, is_local_host, is_local_url, make_client


def test_audit_chain_verifies_and_is_append_only(db, admin):
    audit.record(db, stage="settings", action="one", user=admin, details={"a": 1})
    audit.record(db, stage="collection", action="two", user=None, target_type="run", target_id=5)
    result = audit.verify_chain(db)
    assert result == {"ok": True, "checked": 2, "first_bad_id": None}
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE audit_log SET action = 'changed' WHERE id = 1")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM audit_log WHERE id = 1")
    rows = audit.query(db)
    assert [r["action"] for r in rows] == ["two", "one"]
    assert rows[1]["actor"] == "ada" and rows[0]["actor"] == "system"


def test_audit_detects_tampering(db, admin):
    audit.record(db, stage="settings", action="one", user=admin)
    audit.record(db, stage="settings", action="two", user=admin)
    db.execute("DROP TRIGGER audit_log_no_update")
    db.execute("UPDATE audit_log SET details_json = '{\"forged\":true}' WHERE id = 1")
    result = audit.verify_chain(db)
    assert result["ok"] is False and result["first_bad_id"] == 1


def test_audit_rejects_unknown_stage(db):
    with pytest.raises(ValueError):
        audit.record(db, stage="nonsense", action="x")


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "192.168.1.5", "10.0.0.7", "mac-mini.local"])
def test_local_hosts(host):
    assert is_local_host(host)


@pytest.mark.parametrize("host", ["example.com", "8.8.8.8", "api.anthropic.com", ""])
def test_internet_hosts(host):
    assert not is_local_host(host)


def test_is_local_url():
    assert is_local_url("http://127.0.0.1:11434/api/chat")
    assert not is_local_url("https://api.openai.com/v1")


def test_offline_client_blocks_internet_but_allows_local():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    with make_client(offline=True, transport=transport) as client:
        assert client.get("http://127.0.0.1:11434/api/tags").text == "ok"
        with pytest.raises(OfflineModeError):
            client.get("https://example.com/feed")
    with make_client(offline=False, transport=transport) as client:
        assert client.get("https://example.com/feed").text == "ok"


def test_offline_client_blocks_redirect_to_internet():
    def handler(request):
        if request.url.host == "127.0.0.1":
            return httpx.Response(302, headers={"Location": "https://example.com/elsewhere"})
        return httpx.Response(200, text="should not get here")

    with make_client(offline=True, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(OfflineModeError):
            client.get("http://127.0.0.1:8080/start")
