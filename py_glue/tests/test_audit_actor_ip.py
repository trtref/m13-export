"""Source-IP enrichment retained on the live calibration authority surface."""

from m13_py.server.calibration_flash import _source_ip


class _FakeClient:
    def __init__(self, host: str) -> None:
        self.host = host


class _FakeRequest:
    def __init__(self, headers: dict[str, str], client_host: str | None) -> None:
        self.headers = headers
        self.client = _FakeClient(client_host) if client_host else None


def test_source_ip_prefers_forwarded_first_hop() -> None:
    request = _FakeRequest(
        {"x-forwarded-for": "203.0.113.42, 10.0.0.1"},
        "10.0.0.99",
    )
    assert _source_ip(request) == "203.0.113.42"


def test_source_ip_falls_back_to_client_host() -> None:
    assert _source_ip(_FakeRequest({}, "192.168.1.5")) == "192.168.1.5"


def test_source_ip_falls_back_to_unknown() -> None:
    assert _source_ip(_FakeRequest({}, None)) == "unknown"
