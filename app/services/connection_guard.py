"""Bound idle/incomplete-header connections without timing out WSGI execution.

Adapter for the pinned Waitress 3.0.2 channel/parser hooks. Budgets use the
actual TCP peer, so deployments sharing a reverse proxy may tune them at the
factory call. This is a bounded slow-header defence, not a traffic-DDoS filter.
"""
from copy import copy
from functools import partial
import time

from waitress.channel import HTTPChannel
from waitress.parser import HTTPRequestParser, ParsingError, crack_first_line, get_header_lines
from waitress.rfc7230 import HEADER_FIELD_RE
from waitress.server import BaseWSGIServer, create_server
from waitress.utilities import Error

from app.services.report_evidence import REPORT_SAVE_MAX_BYTES, REPORT_SAVE_PATH
from app.services.upload_guard import MAX_IMAGE_BYTES

# Waitress rejects >= its limit, while Flask accepts a request of exactly the cap.
_DEFAULT_REQUEST_BODY_LIMIT = MAX_IMAGE_BYTES + 1


class _TooManyUploads(Error):
    code = 429
    reason = "Too Many Requests"


class _HeaderParser(HTTPRequestParser):
    def __init__(self, adj, on_headers):
        super().__init__(adj)
        self.body_deadline = None
        self._on_headers = on_headers

    def parse_header(self, header_plus):
        first_line, separator, headers = header_plus.partition(b"\r\n")
        if not separator:
            raise ParsingError("HTTP message header invalid")
        _, _, version = crack_first_line(first_line.rstrip())
        if version not in (b"1.0", b"1.1"):
            raise ParsingError("Only HTTP/1.0 and HTTP/1.1 are supported")
        # Use Waitress's own unfolding and field grammar. Check before its
        # parser removes Transfer-Encoding after selecting a body decoder.
        names = set()
        for line in get_header_lines(headers):
            field = HEADER_FIELD_RE.match(line)
            if field is None:
                raise ParsingError("Invalid header")
            names.add(field.group("name").lower())
        if b"content-length" in names and b"transfer-encoding" in names:
            raise ParsingError("Content-Length and Transfer-Encoding cannot be combined")
        super().parse_header(header_plus)
        if (
            self.command == "POST"
            and self.path == REPORT_SAVE_PATH
            and self.adj.max_request_body_size == _DEFAULT_REQUEST_BODY_LIMIT
            and self.headers.get("CONTENT_TYPE", "").partition(";")[0].strip().lower() == "multipart/form-data"
        ):
            # Waitress checks the body limit after this hook. Adjust this request only.
            self.adj = copy(self.adj)
            self.adj.max_request_body_size = REPORT_SAVE_MAX_BYTES + 1

    def received(self, data):
        had_headers = self.headers_finished
        consumed = super().received(data)
        if self.headers_finished and not had_headers:
            self._on_headers(self)
        return consumed


class GuardedHTTPChannel(HTTPChannel):
    def __init__(self, server, sock, addr, adj, map=None, *, header_timeout,
                 pending_header_limit, per_peer_header_limit, body_timeout,
                 pending_body_limit, per_peer_body_limit, header_grace):
        self._header_timeout = header_timeout
        self._header_grace = header_grace
        self._body_timeout = body_timeout
        self._pending_body_limit = pending_body_limit
        self._per_peer_body_limit = per_peer_body_limit
        self._accepted_at = self._activity_at = time.monotonic()
        self._header_started_at = self._accepted_at
        self._servicing = 0
        self._peer = addr[0] if isinstance(addr, tuple) else addr
        # Give new connections an IO scheduling allowance. Only mature slow
        # headers consume this budget; healthy keep-alives are a separate state.
        waiting = [channel for channel in list(map.values())
                   if isinstance(channel, GuardedHTTPChannel)
                   and channel.mature_header(self._accepted_at)]
        peers = [channel for channel in waiting if channel._peer == self._peer]
        if len(peers) >= per_peer_header_limit:
            oldest = min(peers, key=lambda channel: channel._header_started_at)
            oldest.handle_close()
            waiting.remove(oldest)
        if len(waiting) >= pending_header_limit:
            min(waiting, key=lambda channel: channel._header_started_at).handle_close()
        super().__init__(server, sock, addr, adj, map=map)
        self.parser_class = self._make_parser

    def _make_parser(self, adj):
        if self._header_started_at is None:
            self._header_started_at = time.monotonic()
        return _HeaderParser(adj, self._headers_received)

    def _headers_received(self, parser):
        # Blank request blocks never enter WSGI. Keep their original reception
        # window, including when they follow a successful keep-alive request.
        if parser.empty:
            parser.expect_continue = False
            return
        self._header_started_at = None
        if parser.completed:
            # In particular, a parser-level 413 must not send 100 Continue;
            # Waitress's continue path would mark that parser incomplete again.
            parser.expect_continue = False
            return
        parser.body_deadline = time.monotonic() + self._body_timeout
        uploads = [channel for channel in list(self._map.values())
                   if isinstance(channel, GuardedHTTPChannel) and channel is not self
                   and channel.receiving_body()]
        peer_uploads = sum(channel._peer == self._peer for channel in uploads)
        if len(uploads) >= self._pending_body_limit or peer_uploads >= self._per_peer_body_limit:
            # ErrorTask preserves pipelined response order and closes only after
            # the rejection is sent. Existing accepted uploads are untouched.
            parser.error = _TooManyUploads("Concurrent upload budget reached; retry later")
            parser.completed = True
            parser.expect_continue = False

    def receiving_body(self):
        return (self.connected and not self.will_close and not self.close_when_flushed
                and self.request is not None and self.request.headers_finished
                and not self.request.completed)

    def waiting_for_headers(self):
        return (self.connected and not self.requests and not self._servicing and not self.total_outbufs_len
                and not self.will_close and not self.close_when_flushed
                and self._header_started_at is not None)

    def mature_header(self, now):
        return self.waiting_for_headers() and now - self._header_started_at >= self._header_grace

    def reclaimable_keepalive(self, now):
        return (self.connected and not self.requests and not self._servicing and not self.total_outbufs_len
                and not self.will_close and not self.close_when_flushed and self.request is None
                and self._header_started_at is None and now - self._activity_at >= self._header_grace)

    def check_deadlines(self):
        # Preserve both queued/executing requests and already-produced output.
        if not self.connected or self.requests or self._servicing or self.total_outbufs_len:
            return
        now = time.monotonic()
        if now - self._activity_at >= self.adj.channel_timeout:
            self.will_close = True
        if self._header_started_at is not None:
            deadline = self._header_started_at + self._header_timeout
        elif self.receiving_body():
            deadline = self.request.body_deadline
        else:
            return
        if deadline is not None and now >= deadline:
            self.will_close = True

    def readable(self):
        self.check_deadlines()
        return super().readable()

    def received(self, data):
        self.check_deadlines()
        if self.will_close:
            return False
        if data:
            self._activity_at = time.monotonic()
        return super().received(data)

    def _flush_some(self, do_close=True):
        # A worker may send a pipelined 100 Continue after requests is popped;
        # serialize it with the IO loop's otherwise-unlocked idle-channel flush.
        with self.outbuf_lock:
            sent = super()._flush_some(do_close)
        if sent:
            self._activity_at = time.monotonic()
        return sent

    def service(self):
        with self.requests_lock:
            self._servicing += 1
        try:
            return super().service()
        finally:
            with self.requests_lock:
                self._activity_at = time.monotonic()
                remaining = self._servicing - 1
                # Reception cannot progress while the preceding WSGI task is
                # running. Give its pending pipeline tail a fresh allowance.
                parser = self.request
                if not self.requests and not remaining:
                    if self._header_started_at is not None:
                        self._header_started_at = self._activity_at
                    elif parser is not None and not parser.completed and parser.headers_finished:
                        parser.body_deadline = self._activity_at + self._body_timeout
                self._servicing = remaining


def _maintain_guarded_channels(server, _wall_time, *, pending_header_limit,
                              per_peer_header_limit):
    # Waitress's default maintenance compares wall time; use monotonic deadlines
    # for these guarded listeners, including if the OS clock is corrected.
    now = time.monotonic()
    if now < getattr(server, "_guard_next_cleanup", 0):
        return
    server._guard_next_cleanup = now + server.adj.cleanup_interval
    for channel in list(server.active_channels.values()):
        channel.check_deadlines()
    # Budget only headers that have had a fixed chance to be received/parsed.
    # The allowance is anchored to this request's start, never to drip activity.
    waiting = [channel for channel in list(server._map.values())
               if isinstance(channel, GuardedHTTPChannel) and channel.mature_header(now)]
    peers = {}
    for channel in waiting:
        peers.setdefault(channel._peer, []).append(channel)
    for channels in peers.values():
        excess = len(channels) - per_peer_header_limit
        if excess > 0:
            for channel in sorted(channels, key=lambda item: item._header_started_at)[:excess]:
                channel.will_close = True
    waiting = [channel for channel in waiting if channel.waiting_for_headers()]
    excess = len(waiting) - pending_header_limit
    if excess > 0:
        for channel in sorted(waiting, key=lambda item: item._header_started_at)[:excess]:
            # readable() is called while asyncore builds its select lists;
            # close via handle_write afterwards, not during that snapshot.
            channel.will_close = True
    # Keep healthy pools intact below capacity. At pressure, reclaim only old
    # idle keep-alives, accounting for slow headers already marked for closure.
    channels = [channel for channel in list(server._map.values())
                if isinstance(channel, GuardedHTTPChannel)]
    projected = len(server._map) - sum(channel.will_close for channel in channels)
    reserve = max(1, min(8, server.adj.connection_limit // 8))
    excess = projected - (server.adj.connection_limit - reserve)
    if excess > 0:
        idle = [channel for channel in channels if channel.reclaimable_keepalive(now)]
        for channel in sorted(idle, key=lambda item: item._activity_at)[:excess]:
            channel.will_close = True


def _readable_with_guard(original_readable, maintain):
    # Waitress schedules maintenance using wall time. Run our throttled check
    # independently so a backwards clock correction cannot postpone reclamation.
    maintain(None)
    return original_readable()


def create_guarded_server(application, *, header_timeout=15, body_timeout=300, header_grace=1,
                          pending_header_limit=48, per_peer_header_limit=16,
                          pending_body_limit=16, per_peer_body_limit=4, **kwargs):
    """Factory usable with ``waitress.serve(..., _server=create_guarded_server)``."""
    kwargs.setdefault("channel_timeout", 30)
    kwargs.setdefault("cleanup_interval", 1)
    kwargs.setdefault("connection_limit", 100)
    kwargs.setdefault("max_request_body_size", _DEFAULT_REQUEST_BODY_LIMIT)
    if header_timeout <= 0 or body_timeout <= 0 or kwargs["channel_timeout"] <= 0:
        raise ValueError("Connection deadlines must be positive")
    if not 0 <= header_grace < float("inf"):
        raise ValueError("Header scheduling grace must be finite and non-negative")
    header_grace = min(header_grace, header_timeout)
    if min(pending_header_limit, per_peer_header_limit, pending_body_limit, per_peer_body_limit) < 1:
        raise ValueError("Pending request budgets must be positive")
    if pending_header_limit + pending_body_limit >= kwargs["connection_limit"] - 2:
        raise ValueError("Pending requests must leave room below the connection limit")
    socket_map = kwargs.get("map")
    if socket_map is None:
        socket_map = kwargs["map"] = {}
    previous_channels = set(socket_map)
    server = create_server(application, **kwargs)
    listeners = [listener for listener in list(socket_map.values())
                 if isinstance(listener, BaseWSGIServer) and listener._fileno not in previous_channels]
    if pending_header_limit + pending_body_limit + len(socket_map) >= kwargs["connection_limit"]:
        server.task_dispatcher.shutdown()
        for descriptor in set(socket_map) - previous_channels:
            channel = socket_map.get(descriptor)
            if channel is not None:
                channel.close()
        raise ValueError("Pending requests must leave room for listeners and completed requests")
    for listener in listeners:
        listener.channel_class = partial(
            GuardedHTTPChannel, header_timeout=header_timeout,
            pending_header_limit=pending_header_limit,
            per_peer_header_limit=per_peer_header_limit,
            body_timeout=body_timeout, pending_body_limit=pending_body_limit,
            per_peer_body_limit=per_peer_body_limit,
            header_grace=header_grace,
        )
        listener.maintenance = partial(
            _maintain_guarded_channels, listener,
            pending_header_limit=pending_header_limit,
            per_peer_header_limit=per_peer_header_limit,
        )
        listener.readable = partial(_readable_with_guard, listener.readable, listener.maintenance)
    return server
