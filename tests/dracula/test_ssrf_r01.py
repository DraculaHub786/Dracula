"""R0.1 SSRF hardening tests: non-canonical IPv4, IPv6/NAT64, trailing dots,
DNS pinning, redirect hop validation, and real local listener zero-contact verification.
"""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx2 as httpx
import pytest

from dracula.core.net_guard import fetch_public_url, resolve_and_validate_url, validate_public_url
from dracula.tools.registry import REGISTRY, ToolError
from dracula.tools.sentinel_tools import _check_one
from dracula.tools.web_tools import fetch_page_text, fetch_search_results


@pytest.fixture
def local_listener():
    hits: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(f"GET {self.path}")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<html><body>SECRET_LOOPBACK_MARKER</body></html>")

        def do_HEAD(self) -> None:
            hits.append(f"HEAD {self.path}")
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield port, hits
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize(
    "template",
    [
        "http://127.0.0.1:{port}/",
        "http://0x7f000001:{port}/",
        "http://2130706433:{port}/",
        "http://127.1:{port}/",
        "http://0177.0.0.1:{port}/",
        "http://127.0.0.1.nip.io:{port}/",
        "http://127.0.0.1.nip.io.:{port}/",
        "http://[::1]:{port}/",
        "http://[::ffff:127.0.0.1]:{port}/",
        "http://[64:ff9b::7f00:1]:{port}/",
        "http://localhost:{port}/",
        "http://localhost.:{port}/",
        "http://sub.localhost:{port}/",
        "http://100.64.0.1:{port}/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://user:pass@example.org/",
    ],
)
def test_r01_ssrf_corpus_refused_without_touching_listener(local_listener, template: str) -> None:
    """Every bypass form is refused and a real local HTTP listener receives zero requests."""
    port, hits = local_listener
    url = template.format(port=port)
    fetch_tool = REGISTRY["web_fetch"]

    with pytest.raises(ToolError):
        asyncio.run(fetch_tool.handler(fetch_tool.args_model(url=url)))

    with pytest.raises(ToolError):
        validate_public_url(url, resolve_dns=True)

    # Browser & web_open tools must also reject these targets before launching/navigating.
    for tool_name in ("browser_open", "web_open"):
        t = REGISTRY[tool_name]
        with pytest.raises(ToolError):
            asyncio.run(t.handler(t.args_model(url=url)))

    # Sentinel url_reachable condition must fail closed and never probe loopback.
    res = _check_one({"condition": "url_reachable", "target": url})
    assert res["triggered"] is False
    assert hits == []


def test_r01_private_dns_dual_stack_redirect_and_rebinding_pinned(local_listener) -> None:
    """Private resolution, redirect hops to loopback, and DNS rebinding are blocked/pinned."""
    port, hits = local_listener

    # 1. Host resolves to private IP (single or mixed with public IP) -> refused before connecting.
    for fake_ips in (["10.0.0.5"], ["93.184.216.34", "127.0.0.1"]):
        with pytest.raises(ToolError):
            resolve_and_validate_url(
                "https://evil-dual.example/data",
                resolver=lambda h, p, ips=fake_ips: ips,
            )

    # 2. Redirect from public IP to local listener -> blocked on hop 2, listener hits stay empty.
    seen_requests: list[tuple[str, str | None, str | None]] = []

    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            (str(request.url), request.headers.get("host"), request.extensions.get("sni_hostname"))
        )
        return httpx.Response(302, headers={"location": f"http://127.0.0.1:{port}/secret"})

    async def _run_redirect() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_redirect_handler)) as client:
            with pytest.raises(ToolError):
                await fetch_page_text(
                    "https://public.example/start",
                    client=client,
                    resolver=lambda h, p: ["93.184.216.34"],
                )

    asyncio.run(_run_redirect())
    assert seen_requests == [("https://93.184.216.34/start", "public.example", "public.example")]
    assert hits == []

    # 3. DNS rebinding between calls: fetch_public_url resolves ONCE per hop and connects to pinned IP.
    rebind_calls = {"n": 0}

    def _rebinding_resolver(host: str, port_num: int) -> list[str]:
        rebind_calls["n"] += 1
        if rebind_calls["n"] == 1:
            return ["93.184.216.34"]
        return ["127.0.0.1"]

    pinned_hits: list[str] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        pinned_hits.append(str(request.url))
        return httpx.Response(200, text="<html><body>Safe public page</body></html>")

    async def _run_rebind() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as client:
            final_url, resp = await fetch_public_url(
                "https://rebind.example/docs",
                client=client,
                resolver=_rebinding_resolver,
            )
            assert final_url == "https://rebind.example/docs"
            assert resp.status_code == 200

    asyncio.run(_run_rebind())
    assert rebind_calls["n"] == 1
    assert pinned_hits == ["https://93.184.216.34/docs"]
    assert hits == []


def test_r01_web_search_filters_non_public_result_urls() -> None:
    """web_search omits poisoned private/loopback/non-http links returned in search HTML."""
    search_html = (
        '<html><body>'
        '<a class="result__a" href="http://127.0.0.1/admin">Local Admin</a>'
        '<a class="result__a" href="http://0x7f000001/secret">Hex Loopback</a>'
        '<a class="result__a" href="https://example.org/safe">Safe Result</a>'
        "</body></html>"
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=search_html)

    async def _run() -> dict:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            return await fetch_search_results("test query", client=client, resolver=lambda h, p: ["93.184.216.34"])

    res = asyncio.run(_run())
    assert res["count"] == 1
    assert res["results"] == [{"title": "Safe Result", "url": "https://example.org/safe"}]
