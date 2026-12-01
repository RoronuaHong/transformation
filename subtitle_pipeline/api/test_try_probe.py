from __future__ import annotations

from api.try_service import _hls_host_error, probe_url_duration, probe_urls, submit_url


def test_probe_urls_counts_and_blocks_douyin_without_cookies(monkeypatch) -> None:
    monkeypatch.setattr(
        "api.try_service._cookies_file_covers_platform",
        lambda _platform: False,
    )
    out = probe_urls(
        [
            "https://www.bilibili.com/video/BV1xx411c7mD",
            "https://www.douyin.com/video/7123456789012345678",
        ]
    )
    assert out["valid_count"] == 2
    assert out["counts"]["bilibili"] == 1
    assert out["counts"]["douyin"] == 1
    assert out["platforms"]["bilibili"]["ok"] is True
    assert out["platforms"]["douyin"]["ok"] is False
    assert out["block_submit"] is True


def test_probe_urls_accepts_m3u8(monkeypatch) -> None:
    monkeypatch.setattr("api.try_service._hls_host_error", lambda _url: None)
    monkeypatch.setattr(
        "api.try_service.probe_url_duration",
        lambda _url: {"ok": True, "duration_sec": 120.0, "platform": "hls"},
    )
    m3u8 = (
        "https://img1.bbxcw.com/hls_mps/635d29886cb2d52f7cdf6566ef0b323f2a384e86/"
        "720/index.m3u8?auth_key=abc"
    )
    out = probe_urls([m3u8])
    assert out["valid_count"] == 1
    assert out["counts"]["hls"] == 1
    assert out["block_submit"] is False
    assert out["duration_sec"] == 120.0


def test_hls_host_guard_blocks_private_and_allows_override(monkeypatch) -> None:
    monkeypatch.delenv("VITUAL_ALLOW_PRIVATE_MEDIA_HOSTS", raising=False)
    assert _hls_host_error("http://127.0.0.1/live/index.m3u8") == (
        "private/local media hosts are blocked"
    )
    assert _hls_host_error("http://192.168.1.10/live/index.m3u8") == (
        "private/local media hosts are blocked"
    )
    assert _hls_host_error("ftp://example.com/live/index.m3u8") == (
        "only http/https media URLs are allowed"
    )
    monkeypatch.setenv("VITUAL_ALLOW_PRIVATE_MEDIA_HOSTS", "1")
    assert _hls_host_error("http://127.0.0.1/live/index.m3u8") is None


def test_probe_url_duration_blocks_private_hls(monkeypatch) -> None:
    monkeypatch.delenv("VITUAL_ALLOW_PRIVATE_MEDIA_HOSTS", raising=False)
    out = probe_url_duration("http://127.0.0.1:8080/live/index.m3u8")
    assert out["ok"] is False
    assert out["error"] == "private/local media hosts are blocked"


def test_hls_host_guard_rejects_invalid_port(monkeypatch) -> None:
    monkeypatch.delenv("VITUAL_ALLOW_PRIVATE_MEDIA_HOSTS", raising=False)
    assert _hls_host_error("http://example.com:abc/live/index.m3u8") == (
        "invalid media URL port"
    )


def test_submit_url_blocks_private_hls(monkeypatch) -> None:
    monkeypatch.delenv("VITUAL_ALLOW_PRIVATE_MEDIA_HOSTS", raising=False)
    out = submit_url("http://127.0.0.1:8080/live/index.m3u8")
    assert out["ok"] is False
    assert out["error"] == "private/local media hosts are blocked"


def test_probe_urls_checks_every_hls_url(monkeypatch) -> None:
    monkeypatch.setattr(
        "api.try_service._hls_host_error",
        lambda url: "private/local media hosts are blocked" if "127.0.0.1" in url else None,
    )
    monkeypatch.setattr(
        "api.try_service.probe_url_duration",
        lambda _url: {"ok": True, "duration_sec": 120.0, "platform": "hls"},
    )
    out = probe_urls(
        [
            "https://img1.bbxcw.com/720/index.m3u8?auth_key=abc",
            "http://127.0.0.1:8080/live/index.m3u8",
        ]
    )
    assert out["valid_count"] == 1
    assert out["invalid_count"] == 1
    assert out["invalid"][0]["error"] == "private/local media hosts are blocked"


def test_probe_urls_accepts_pasted_netscape_for_douyin(monkeypatch) -> None:
    monkeypatch.setattr(
        "api.try_service._cookies_file_covers_platform",
        lambda _platform: False,
    )
    pasted = "# Netscape HTTP Cookie File\n.douyin.com\tTRUE\t/\tTRUE\t9999999999\tsessionid\tabc12345"
    out = probe_urls(
        ["https://www.douyin.com/video/7123456789012345678"],
        pasted_cookies=pasted,
    )
    assert out["platforms"]["douyin"]["ok"] is True
    assert out["block_submit"] is False
