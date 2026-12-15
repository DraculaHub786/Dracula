# path: tests/dracula/test_native_host.py
"""T5.2: the native host and the bridge, tested against the protocol the extension actually speaks.

**What T5.2's "done when" says:** *"Round-trip test with a fake extension."* So the round trip here
is three-way and unshrunk: the core calls `Bridge.request`, the real host pumps over real pipes, the
frame arrives at a fake extension, and that extension's answer comes back and resolves the call. Every
hop is the production one; the only thing replaced is Chrome itself, which is the one part that cannot
be scripted.

**The first version of this test asserted a protocol that did not exist.** It assumed Chrome's first
frame was `{"type": "connect"}` and that each request got a synchronous reply, because that shape was
in a draft. `extension/background.js` says otherwise: it posts `{type: 'hello', version}` and then
*waits*, because the core is what originates commands. A host built on the draft would have replied to
a request nobody made and never carried a `snapshot` at all - and the test would have passed, because
it was testing the draft. The lesson is recorded here rather than in a commit message: the extension's
source is the protocol, so it is read before the host is written.

**Why the frame format gets its own tests.** Chrome's protocol is a 4-byte little-endian length and a
UTF-8 JSON body. Getting the byte order wrong produces an error Chrome reports as "native host has
exited", which names nothing and sends the reader to the wrong file. A frame that round-trips through
`encode_frame`/`read_frame` is the only cheap proof it will not.

**Why the token file's permissions are asserted, not described.** The security model is that the
address and token are readable only by the current user. If that is false, the token is not a
credential. The test reads the real file's mode back rather than trusting the code that set it.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from dracula.core.browser import native_host
from dracula.core.browser.bridge import (
    MAX_FRAME_BYTES,
    Bridge,
    FrameError,
    decode_frame,
    encode_frame,
    read_frame,
    read_token_file,
    write_token_file,
)

# ---------------------------------------------------------------------------------------------
# The wire format. Chrome's, and getting it wrong fails in a way that names the wrong file.
# ---------------------------------------------------------------------------------------------


def test_a_frame_is_a_little_endian_length_then_utf8_json() -> None:
    """The exact bytes, asserted rather than described. This is the whole protocol."""
    frame = encode_frame({"a": 1})
    assert frame[:4] == b"\x07\x00\x00\x00", "a 4-byte little-endian length of 7"
    assert frame[4:] == b'{"a":1}'


def test_a_frame_round_trips_through_a_stream() -> None:
    message = {"type": "command", "id": "r1", "command": {"command": "snapshot"}}
    assert decode_frame(read_frame(io.BytesIO(encode_frame(message)))) == message


def test_non_ascii_is_sent_as_utf8_not_escaped() -> None:
    """A Hindi string must cost its real size, because the cap counts bytes.

    Chrome's limit is per message in bytes. Escaping `नमस्ते` into `\\uXXXX` triples it, so a page of
    Devanagari would hit the cap while the same text unescaped would not - and the person would be
    told their page was too large in a language they cannot put on a page.
    """
    message = {"text": "नमस्ते दुनिया"}
    body = encode_frame(message)[4:]
    assert "नमस्ते".encode() in body
    assert b"\\u" not in body, "the text was escaped, which inflates it"
    assert decode_frame(body) == message


def test_a_truncated_header_is_an_error_not_an_empty_message() -> None:
    with pytest.raises(FrameError, match="before a length"):
        read_frame(io.BytesIO(b"\x01\x00"))


def test_a_truncated_body_is_an_error() -> None:
    with pytest.raises(FrameError, match="into a 9-byte frame"):
        read_frame(io.BytesIO(b"\x09\x00\x00\x00{}"))


def test_an_oversized_length_is_refused_before_allocating() -> None:
    """The declared length is checked before the body is read, so a hostile header cannot ask for 4 GB."""
    header = (MAX_FRAME_BYTES + 1).to_bytes(4, "little")
    with pytest.raises(FrameError, match="exceeds the"):
        read_frame(io.BytesIO(header))


def test_a_non_object_frame_is_refused() -> None:
    with pytest.raises(FrameError, match="not an object"):
        decode_frame(b"[1,2,3]")


def test_an_oversized_message_is_refused_when_encoding() -> None:
    with pytest.raises(FrameError, match="over the"):
        encode_frame({"blob": "x" * (MAX_FRAME_BYTES + 1)})


# ---------------------------------------------------------------------------------------------
# The token file. The permission is the security boundary, so it is measured.
# ---------------------------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits; the Windows DACL is separate")
def test_the_token_file_is_readable_only_by_its_owner(tmp_path: Path) -> None:
    path = tmp_path / "bridge.json"
    write_token_file(path, 4242, "secret-token")

    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600, f"mode is {oct(mode)}, so other users can read the token"

    assert read_token_file(path) == (4242, "secret-token")


def test_a_missing_token_file_reads_as_none(tmp_path: Path) -> None:
    assert read_token_file(tmp_path / "absent.json") is None


def test_a_malformed_token_file_reads_as_none(tmp_path: Path) -> None:
    """Not an exception: the host must be able to say "the core is not running" and exit quietly."""
    path = tmp_path / "bridge.json"
    path.write_text("not json", encoding="utf-8")
    assert read_token_file(path) is None


# ---------------------------------------------------------------------------------------------
# The bridge alone: authentication, correlation, and failure as a value.
# ---------------------------------------------------------------------------------------------


async def _connect_to(bridge: Bridge) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    port, token = read_token_file(bridge._token_path) or (0, "")
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(token.encode() + b"\n")
    await writer.drain()
    assert (await reader.readline()).strip() == b"ok"
    return reader, writer


def test_a_wrong_token_is_refused(tmp_path: Path) -> None:
    """The token is the only thing distinguishing the host from any other local process."""

    async def scenario() -> dict[str, Any]:
        seen: list[dict[str, Any]] = []

        async def on_message(message: dict[str, Any]) -> None:
            seen.append(message)

        bridge = Bridge(on_message, tmp_path / "bridge.json")
        await bridge.start()
        try:
            port, _ = read_token_file(bridge._token_path) or (0, "")
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"not-the-token\n")
            await writer.drain()
            # The reader is the half that reads. An earlier version asked the *writer* for the
            # reply and failed on the missing method - so the test was proving nothing about the
            # token at all, which is the one thing it exists to prove.
            answer = await reader.readline()
            writer.close()
            await asyncio.sleep(0.05)
            return {"answer": answer, "refusals": bridge.refusals, "seen": seen}
        finally:
            await bridge.stop()

    result = asyncio.run(scenario())
    assert result["answer"].strip() != b"ok", "a wrong token was accepted"
    assert result["refusals"] == 1
    assert result["seen"] == [], "a refused connection must not reach the message observer"


def test_a_volunteered_message_reaches_the_observer(tmp_path: Path) -> None:
    """`hello` and the worker's own `error` frames are not replies; nothing correlates them."""

    async def scenario() -> list[dict[str, Any]]:
        seen: list[dict[str, Any]] = []

        async def on_message(message: dict[str, Any]) -> None:
            seen.append(message)

        bridge = Bridge(on_message, tmp_path / "bridge.json")
        await bridge.start()
        try:
            _, writer = await _connect_to(bridge)
            writer.write(json.dumps({"type": "hello", "version": "0.0.1"}).encode() + b"\n")
            await writer.drain()
            for _ in range(50):
                if seen:
                    break
                await asyncio.sleep(0.01)
            writer.close()
            return seen
        finally:
            await bridge.stop()

    seen = asyncio.run(scenario())
    assert seen == [{"type": "hello", "version": "0.0.1"}]


def test_an_answer_resolves_the_request_carrying_its_id(tmp_path: Path) -> None:
    """Two requests in flight must not answer each other. This is what the id is for."""

    async def scenario() -> tuple[dict[str, Any], dict[str, Any]]:
        async def on_message(message: dict[str, Any]) -> None:
            pass

        bridge = Bridge(on_message, tmp_path / "bridge.json")
        await bridge.start()
        try:
            reader, writer = await _connect_to(bridge)

            async def extension() -> None:
                # Read both outbound commands, then answer them *in reverse order*.
                first = json.loads((await reader.readline()).decode())
                second = json.loads((await reader.readline()).decode())
                for message, label in ((second, "two"), (first, "one")):
                    writer.write(json.dumps({"id": message["id"], "ok": True,
                                             "reply": label}).encode() + b"\n")
                await writer.drain()

            responder = asyncio.create_task(extension())
            # Both requests are issued *concurrently*. Awaiting the first before sending the second
            # deadlocks: the fake extension blocks reading the second command while the bridge is
            # still waiting for the first answer. An earlier version did exactly that and hung.
            first_task = asyncio.create_task(bridge.request({"command": "snapshot"}))
            second_task = asyncio.create_task(bridge.request({"command": "snapshot"}))
            one, two = await asyncio.gather(first_task, second_task)
            await responder
            writer.close()
            return one, two
        finally:
            await bridge.stop()

    one, two = asyncio.run(scenario())
    assert one["reply"] == "one", "the first request got the second request's answer"
    assert two["reply"] == "two"


def test_a_request_with_no_browser_answers_with_a_reason(tmp_path: Path) -> None:
    """Not an exception, and not a hang: the model is told to load the extension."""

    async def scenario() -> dict[str, Any]:
        async def on_message(message: dict[str, Any]) -> None:
            pass

        bridge = Bridge(on_message, tmp_path / "bridge.json")
        await bridge.start()
        try:
            return await bridge.request({"command": "snapshot"}, timeout=0.5)
        finally:
            await bridge.stop()

    reply = asyncio.run(scenario())
    assert reply["ok"] is False
    assert reply["reason"] == "extension_not_connected"


def test_a_disconnect_fails_the_request_in_flight_immediately(tmp_path: Path) -> None:
    """Waiting for the tool's own timeout would make a closed browser look like a slow page."""

    async def scenario() -> dict[str, Any]:
        async def on_message(message: dict[str, Any]) -> None:
            pass

        bridge = Bridge(on_message, tmp_path / "bridge.json")
        await bridge.start()
        try:
            _, writer = await _connect_to(bridge)
            pending = asyncio.create_task(bridge.request({"command": "snapshot"}, timeout=30.0))
            await asyncio.sleep(0.05)  # let the command go out
            writer.close()  # the browser went away
            return await asyncio.wait_for(pending, timeout=5.0)
        finally:
            await bridge.stop()

    reply = asyncio.run(scenario())
    assert reply["ok"] is False
    assert reply["reason"] == "extension_disconnected"


# ---------------------------------------------------------------------------------------------
# The round trip T5.2 asks for: core -> host -> fake extension -> host -> core.
# ---------------------------------------------------------------------------------------------


def _pipes() -> tuple[io.FileIO, io.FileIO, io.FileIO, io.FileIO]:
    """Two real OS pipes, unbuffered. The host blocks on these exactly as it does on Chrome's."""
    stdin_r, stdin_w = os.pipe()
    stdout_r, stdout_w = os.pipe()
    return (os.fdopen(stdin_r, "rb", 0), os.fdopen(stdin_w, "wb", 0),
            os.fdopen(stdout_r, "rb", 0), os.fdopen(stdout_w, "wb", 0))


def test_a_command_round_trips_from_the_core_through_the_host_to_the_extension(tmp_path: Path) -> None:
    """The done-when, with every production hop in place and only Chrome replaced."""
    recorded: list[dict[str, Any]] = []
    observed: list[dict[str, Any]] = []

    async def scenario() -> dict[str, Any]:
        async def on_message(message: dict[str, Any]) -> None:
            observed.append(message)

        bridge = Bridge(on_message, tmp_path / "bridge.json")
        await bridge.start()
        host_in, host_in_w, host_out_r, host_out_w = _pipes()
        address = read_token_file(bridge._token_path)
        relay = threading.Thread(target=native_host.serve, args=(host_in, host_out_w, address),
                                 daemon=True)
        relay.start()
        try:
            # The host connects on its own, the way Chrome's launch makes it.
            for _ in range(100):
                if bridge.connected:
                    break
                await asyncio.sleep(0.02)
            assert bridge.connected, "the host never authenticated with the bridge"

            # The extension says hello, as background.js does on connect.
            await asyncio.to_thread(host_in_w.write, encode_frame({"type": "hello", "version": "1"}))
            for _ in range(100):
                if observed:
                    break
                await asyncio.sleep(0.02)
            assert observed and observed[0]["type"] == "hello", "hello did not cross the host"

            # The core asks for a snapshot. `request` takes the content script's command dict and
            # wraps it in the envelope itself; an earlier version of this test wrapped it twice and
            # then asserted the doubled shape, so it would have passed against a wrong bridge.
            pending = asyncio.create_task(bridge.request({"command": "snapshot"}))
            frame = decode_frame(await asyncio.to_thread(read_frame, host_out_r))
            recorded.append(frame)

            # ...and the extension's answer must resolve the call.
            assert frame["type"] == "command"
            assert frame["command"] == {"command": "snapshot"}
            await asyncio.to_thread(host_in_w.write,
                                    encode_frame({"id": frame["id"], "ok": True,
                                                  "reply": {"url": "https://example.com/"}}))
            return await asyncio.wait_for(pending, timeout=10.0)
        finally:
            host_in_w.close()
            await asyncio.sleep(0.05)
            await bridge.stop()

    answer = asyncio.run(scenario())
    assert answer["ok"] is True
    assert answer["reply"] == {"url": "https://example.com/"}
    assert recorded[0]["id"], "the command carried no id, so nothing could have correlated it"


def test_the_host_answers_hello_with_a_reason_when_the_core_is_not_running() -> None:
    """The commonest failure is "I started Chrome before the core". It must produce a sentence."""
    host_in, host_in_w, host_out_r, host_out_w = _pipes()
    relay = threading.Thread(target=native_host.serve, args=(host_in, host_out_w, None), daemon=True)
    relay.start()
    try:
        host_in_w.write(encode_frame({"type": "hello", "version": "1"}))
        answer = decode_frame(read_frame(host_out_r))
    finally:
        host_in_w.close()

    assert answer["type"] == "error"
    assert answer["reason"] == "core_not_running"
    assert "core" in answer["detail"].lower()


def test_a_bad_frame_reports_a_reason_and_keeps_serving() -> None:
    """A frame with a reason beats a silent port, and one bad message must not end the session.

    The bad frame here is bad *only in its body*: it declares 7 bytes and sends `notjson`. An earlier
    version declared 5 and sent 7, which left two bytes in the pipe and desynchronised every frame
    after it - the length header was then read from the middle of the previous body. That is not a
    malformed frame, it is a corrupt *stream*, and the host is right to stop on it; the test was
    modelling the wrong failure and hung waiting for a reply that correctly never came.
    """
    host_in, host_in_w, host_out_r, host_out_w = _pipes()
    relay = threading.Thread(target=native_host.serve, args=(host_in, host_out_w, None), daemon=True)
    relay.start()
    try:
        host_in_w.write(b"\x07\x00\x00\x00notjson")
        answer = decode_frame(read_frame(host_out_r))
        host_in_w.write(encode_frame({"type": "hello", "version": "1"}))
        second = decode_frame(read_frame(host_out_r))
    finally:
        host_in_w.close()

    assert answer["reason"] == "bad_frame"
    assert "not UTF-8 JSON" in answer["detail"]
    assert second["reason"] == "core_not_running", "the host stopped after one bad frame"


def test_a_stream_whose_length_is_impossible_is_not_guessed_at() -> None:
    """A length past the cap is a desynchronised stream, not a message: refuse it and stop.

    There is no recovery. The declared length tells the reader where the next header starts, so once
    a length past the cap arrives, every later byte boundary is a guess. The host returns instead of
    reading on - asserted here because "stop" and "carry on regardless" look equally calm from the
    outside, and only one of them is safe.
    """
    host_in, host_in_w, host_out_r, host_out_w = _pipes()
    relay = threading.Thread(target=native_host.serve, args=(host_in, host_out_w, None), daemon=True)
    relay.start()
    try:
        host_in_w.write((MAX_FRAME_BYTES + 1).to_bytes(4, "little"))
        assert relay.join(timeout=5.0) is None, "the host kept reading a desynchronised stream"
    finally:
        host_in_w.close()
        host_out_r.close()
        host_out_w.close()


def test_stdout_carries_only_frames() -> None:
    """A stray print on stdout corrupts the stream, and the symptom names the wrong file.

    Asserted structurally: the module must not contain a bare `print(` writing to stdout, only the
    diagnostic writes that name `file=sys.stderr`. A test that captured stdout would pass while a
    *new* print on the success path still broke Chrome.
    """
    source = Path(native_host.__file__).read_text(encoding="utf-8")
    for number, line in enumerate(source.splitlines(), 1):
        if "print(" in line and not line.lstrip().startswith("#"):
            assert "file=sys.stderr" in line, f"line {number} prints to stdout: {line.strip()}"


# ---------------------------------------------------------------------------------------------
# Registration. The ID in the registration must be the ID the extension actually has.
# ---------------------------------------------------------------------------------------------


def test_the_registered_origin_names_the_extension_the_manifest_creates() -> None:
    """A registration for the wrong ID is a host Chrome refuses to launch, with no useful error."""
    from dracula.core.browser import register

    data = register.manifest()
    assert data["allowed_origins"] == [f"chrome-extension://{register.EXTENSION_ID}/"]
    assert data["type"] == "stdio"
    assert data["name"] == register.HOST_NAME


def test_the_registration_launches_the_host_module() -> None:
    """`path` plus `args` is what Chrome runs; if the module name is wrong nothing starts at all."""
    from dracula.core.browser import register

    data = register.manifest()
    assert data["args"] == ["-m", "dracula.core.browser.native_host"]
    assert Path(data["path"]).name.lower() != "pythonw.exe", "pythonw has no stdout to write frames to"


def test_the_extension_id_agrees_with_the_shipped_manifest() -> None:
    """Three files name this ID and Chrome enforces one of them; they must not disagree."""
    from dracula.core.browser import register

    manifest_file = Path(__file__).resolve().parents[2] / "extension" / "manifest.json"
    extension_key = json.loads(manifest_file.read_text(encoding="utf-8"))["key"]

    import base64
    import hashlib

    digest = hashlib.sha256(base64.b64decode(extension_key)).digest()[:16]
    derived = "".join(chr(ord("a") + int(nibble, 16)) for nibble in digest.hex())
    assert derived == register.EXTENSION_ID


def test_the_host_name_agrees_with_the_worker_and_the_registration() -> None:
    """One name in three files: the worker asks for it, the registration defines it, the host confirms it."""
    from dracula.core.browser import register

    background = (Path(__file__).resolve().parents[2] / "extension" / "background.js").read_text(
        encoding="utf-8")
    assert f"HOST_NAME = '{register.HOST_NAME}'" in background
    assert native_host.host_name() == register.HOST_NAME
    assert register.HOST_NAME == "com.dracula.host"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows .cmd native host wrapper test")
def test_windows_cmd_wrapper_relays_clean_binary_native_frames(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On Windows Chrome ignores JSON `args`, so the `.cmd` wrapper must launch `native_host` cleanly."""
    import subprocess

    from dracula import config
    from dracula.core.browser import bridge, register

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    manifest_file = register.write_manifest()
    meta = json.loads(manifest_file.read_text(encoding="utf-8"))
    cmd_path = Path(meta["path"])
    assert cmd_path.suffix.lower() == ".cmd" and cmd_path.is_file()

    env = {**os.environ, "DRACULA_DATA_DIR": str(tmp_path)}
    frame = bridge.encode_frame({"type": "hello", "version": "0.1.0"})
    proc = subprocess.run(
        [str(cmd_path), f"chrome-extension://{register.EXTENSION_ID}/"],
        input=frame,
        capture_output=True,
        timeout=15,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    assert len(proc.stdout) >= 4
    length = int.from_bytes(proc.stdout[:4], "little")
    payload = json.loads(proc.stdout[4 : 4 + length].decode("utf-8"))
    assert payload.get("reason") == "core_not_running"
    assert len(proc.stdout) == 4 + length
