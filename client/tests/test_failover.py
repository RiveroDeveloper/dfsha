"""Changes must reach the NameNode that is up when the first one is not."""
import httpx
import pytest

from client import APIError
from client.http import NameNodeHTTP


def transport(monkeypatch, http, error):
    calls = []

    def request(method, url, **_):
        calls.append(url)
        if url.startswith("http://nn1"):
            raise error
        return httpx.Response(200, json={"ok": True}, request=httpx.Request(method, url))

    monkeypatch.setattr(http.session, "request", request)
    return calls


def test_a_change_goes_to_the_next_namenode_when_the_first_is_down(monkeypatch):
    http = NameNodeHTTP(["http://nn1", "http://nn2"])
    calls = transport(monkeypatch, http, httpx.ConnectError("refused"))
    assert http.request("POST", "/v1/fs/mkdir") == {"ok": True}
    assert calls == ["http://nn1/v1/fs/mkdir", "http://nn2/v1/fs/mkdir"]


def test_a_change_is_not_repeated_if_it_may_have_arrived(monkeypatch):
    http = NameNodeHTTP(["http://nn1", "http://nn2"])
    calls = transport(monkeypatch, http, httpx.ReadTimeout("no answer"))
    with pytest.raises(APIError):
        http.request("POST", "/v1/fs/mkdir")
    assert len(calls) == 1
