"""Bound the launcher gateway's upstream reads without replaying account writes."""

from contextlib import contextmanager
from contextvars import ContextVar
import http.client
import ssl
import time

from player_tls_channels import PlayerTlsChannels


TRANSPORT_ERRORS = (OSError, http.client.HTTPException)
_budget = ContextVar("launcher_upstream_budget", default=(None, 6))


@contextmanager
def request_budget(seconds, *, connect_timeout=None):
    end = time.monotonic() + seconds
    parent, parent_connect = _budget.get()
    deadline = min(parent, end) if parent is not None else end
    token = _budget.set((deadline, parent_connect if connect_timeout is None else connect_timeout))
    try:
        yield
    finally:
        _budget.reset(token)


def remaining():
    deadline, _ = _budget.get()
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError("区服请求已超过可用等待时间")
    return timeout


@contextmanager
def upstream_channel(remote):
    deadline, connect_timeout = _budget.get()
    if deadline is None:
        with remote.channels.open(remote.http_port) as channel:
            yield channel
        return

    timeout = remaining()
    if isinstance(remote.channels, PlayerTlsChannels):
        stream = remote.channels.open(remote.http_port, timeout=min(connect_timeout, timeout))
    else:
        stream = remote.channels.open(remote.http_port)
    with stream as channel:
        channel.settimeout(remaining())
        yield channel


def _read_public(remote, path, limit, headers, require_length):
    with upstream_channel(remote) as channel:
        conn = http.client.HTTPConnection("127.0.0.1", remote.http_port)
        conn.sock = channel
        try:
            conn.request("GET", path, headers={"Connection": "close", **(headers or {})})
            channel.settimeout(remaining())
            response = conn.getresponse()
            if response.status in (502, 503, 504):
                raise OSError("区服公共接口暂不可用")
            if response.status != 200:
                return response.status, b""
            if require_length and (response.length is None or not 0 <= response.length <= limit):
                raise ValueError("区服热更新响应大小无效")
            expected = response.length
            data = bytearray()
            while not response.isclosed() and len(data) <= limit:
                channel.settimeout(remaining())
                chunk = response.read1(min(64 * 1024, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) > limit:
                raise ValueError("区服公共响应超出大小限制")
            if expected is not None and len(data) != expected:
                raise http.client.IncompleteRead(bytes(data), expected - len(data))
            return response.status, bytes(data)
        finally:
            conn.close()


def public_get(remote, path, limit, *, headers=None, require_length=False, budget=18):
    """Retry only credential-free reads, with a shared deadline when one is active."""
    with request_budget(budget):
        try:
            return _read_public(remote, path, limit, headers, require_length)
        except ssl.SSLCertVerificationError:
            raise
        except TRANSPORT_ERRORS:
            if remaining() <= 0.25:
                raise
            time.sleep(0.2)
            return _read_public(remote, path, limit, headers, require_length)
