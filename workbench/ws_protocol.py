"""Server-side RFC 6455 for a pre-authorized HTTP/1.1 upgrade."""

import base64
import binascii
import hashlib
import json
import socket
import struct
import threading


CONTINUATION, TEXT, BINARY, CLOSE, PING, PONG = 0, 1, 2, 8, 9, 10
_OPCODES = {CONTINUATION, TEXT, BINARY, CLOSE, PING, PONG}
_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_MESSAGE_SIZE = 16 * 1024 * 1024


class WebSocketError(ValueError):
    """Invalid protocol data, with the status used for the close response."""

    def __init__(self, message, status=1002):
        super().__init__(message)
        self.status = status


class _UpgradedConnection:
    def __init__(self, handler):
        self._reader = handler.rfile
        self._socket = handler.connection
        self._lock = threading.Lock()
        self._closing = False

    def recv(self, size):
        # HTTP parsing may already have buffered the first WebSocket frame.
        read = getattr(self._reader, "read1", self._reader.read)
        return read(size)

    def sendall(self, data):
        with self._lock:
            if self._closing:
                raise BrokenPipeError("WebSocket is closing")
            if data[0] == 0x88:
                self._closing = True
            self._socket.sendall(data)

    def shutdown(self, how):
        self._socket.shutdown(how)

    def close(self):
        self._socket.close()


def accept_websocket(handler):
    """Accept a validated HTTP request and return a socket-like WebSocket stream.

    The caller authorizes the origin and session before this function and owns
    the upgraded connection until it closes. A rejected upgrade returns None.
    """
    headers = handler.headers
    version = headers.get("Sec-WebSocket-Version")
    key = headers.get("Sec-WebSocket-Key", "").strip()
    try:
        valid_key = len(base64.b64decode(key, validate=True)) == 16
    except (ValueError, binascii.Error):
        valid_key = False
    connection = {token.strip().lower() for token in headers.get("Connection", "").split(",")}
    if (
        handler.command != "GET" or handler.request_version != "HTTP/1.1"
        or headers.get("Upgrade", "").strip().lower() != "websocket"
        or "upgrade" not in connection or not headers.get("Host")
        or not valid_key
    ):
        handler.send_error(400, "Invalid WebSocket upgrade")
        return None
    if version != "13":
        handler.send_response(426)
        handler.send_header("Sec-WebSocket-Version", "13")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return None
    accept = base64.b64encode(hashlib.sha1(key.encode("ascii") + _GUID).digest())
    handler.protocol_version = "HTTP/1.1"
    handler.send_response(101)
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept.decode("ascii"))
    handler.end_headers()
    handler.wfile.flush()
    handler.close_connection = True
    return _UpgradedConnection(handler)


def _read_exact(sock, size, *, allow_eof=False):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            if allow_eof and not data:
                return None
            raise EOFError("WebSocket frame ended early")
        data.extend(chunk)
    return bytes(data)


def _read_client_frame(sock, budget):
    header = _read_exact(sock, 2, allow_eof=True)
    if header is None:
        return None
    first, second = header
    fin, opcode, length = bool(first & 0x80), first & 0x0F, second & 0x7F
    if first & 0x70 or opcode not in _OPCODES or not second & 0x80:
        raise WebSocketError("Invalid WebSocket frame header")
    if opcode >= CLOSE and (not fin or length > 125):
        raise WebSocketError("Invalid WebSocket control frame")
    if length == 126:
        length = int.from_bytes(_read_exact(sock, 2), "big")
        if length < 126:
            raise WebSocketError("Non-minimal WebSocket frame length")
    elif length == 127:
        length = int.from_bytes(_read_exact(sock, 8), "big")
        if length < 65536 or length >= 1 << 63:
            raise WebSocketError("Invalid WebSocket frame length")
    if opcode < CLOSE and length > budget:
        raise WebSocketError("WebSocket message is too large", 1009)
    mask = _read_exact(sock, 4)
    payload = bytes(value ^ mask[index % 4] for index, value in enumerate(_read_exact(sock, length)))
    return fin, opcode, payload


def _validate_utf8(payload):
    try:
        payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WebSocketError("Invalid WebSocket UTF-8", 1007) from exc


def _validate_close(payload):
    if not payload:
        return
    code = int.from_bytes(payload[:2], "big")
    if len(payload) == 1 or not (1000 <= code <= 1003 or 1007 <= code <= 1014 or 3000 <= code <= 4999):
        raise WebSocketError("Invalid WebSocket close status")
    _validate_utf8(payload[2:])


def recv_frame(sock):
    """Read (opcode, bytes), reassembling fragments. Return None at clean EOF.

    Ping receives an automatic pong. Close is acknowledged and closes the stream.
    Use one reader per connection.
    """
    message = bytearray()
    message_opcode = None
    try:
        while True:
            frame = _read_client_frame(sock, _MAX_MESSAGE_SIZE - len(message))
            if frame is None:
                if message_opcode is not None:
                    raise EOFError("WebSocket fragmented message ended early")
                return None
            fin, opcode, payload = frame
            if opcode == CLOSE:
                _validate_close(payload)
                close_ws(sock, payload)
                return opcode, payload
            if opcode >= PING:
                if opcode == PING:
                    send_frame(sock, PONG, payload)
                if message_opcode is None:
                    return opcode, payload
                continue
            if (message_opcode is None) == (opcode == CONTINUATION):
                raise WebSocketError("Unexpected WebSocket continuation")
            if message_opcode is None:
                message_opcode = opcode
            message.extend(payload)
            if fin:
                if message_opcode == TEXT:
                    _validate_utf8(message)
                return message_opcode, bytes(message)
    except WebSocketError as exc:
        close_ws(sock, struct.pack("!H", exc.status))
        raise


def send_frame(sock, opcode, payload):
    """Send a complete, unmasked server frame."""
    if opcode not in _OPCODES or opcode == CONTINUATION:
        raise ValueError("Unsupported server opcode")
    size = len(payload)
    if opcode >= CLOSE and size > 125:
        raise ValueError("WebSocket control payload exceeds 125 bytes")
    if size < 126:
        header = bytes((0x80 | opcode, size))
    elif size < 65536:
        header = struct.pack("!BBH", 0x80 | opcode, 126, size)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 127, size)
    sock.sendall(header + payload)


def send_text(sock, text):
    send_frame(sock, TEXT, text.encode("utf-8"))


def send_json(sock, obj):
    send_text(sock, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def close_ws(sock, payload=b"\x03\xe8"):
    """Send a Close frame and release the transport."""
    try:
        send_frame(sock, CLOSE, payload)
    except OSError:
        pass
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        sock.close()
