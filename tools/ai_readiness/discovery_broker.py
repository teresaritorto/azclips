"""Observed, bounded help invocations over loopback MCP; not a security sandbox."""

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

from .process import child_environment, run_process


def discovery_arguments(arguments):
    if not isinstance(arguments, dict) or set(arguments) != {"argv"}:
        return False
    argv = arguments["argv"]
    # Only discovered help syntax is executable. No shell, login, config writes,
    # global options, extension loading, or cloud command can reach the binary.
    return isinstance(argv, list) and argv in (["--help"], ["config", "--help"], ["config", "set", "--help"])


class DiscoveryBroker:
    def __init__(self, executable, state, deadline, byte_limit=131072):
        self.executable = executable
        self.state = state
        self.deadline = deadline
        self.byte_limit = byte_limit
        self.events = []
        self.calls = 0
        self.rejected = 0
        self.lock = threading.Lock()
        self.path = "/mcp/" + uuid.uuid4().hex

    def dispatch(self, request):
        method = request.get("method")
        if method == "initialize":
            return {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                    "serverInfo": {"name": "azclips-benchmark", "version": "1"}}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [{
                "name": "invoke", "description": "Invoke the supplied AzCLIPs executable for local help. Supply argv only.",
                "inputSchema": {"type": "object", "properties": {
                    "argv": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5}},
                    "required": ["argv"], "additionalProperties": False},
            }]}
        if method != "tools/call":
            raise ValueError("Unsupported MCP method")
        with self.lock:
            self.calls += 1
            params = request.get("params", {})
            remaining = self.deadline - time.monotonic()
            if (self.calls > 8 or remaining <= 0 or not isinstance(params, dict)
                    or params.get("name") != "invoke" or not discovery_arguments(params.get("arguments"))):
                self.rejected += 1
                return {"content": [{"type": "text", "text": "Rejected: only bounded local help invocations are supported."}],
                        "isError": True}
            result = run_process([str(self.executable), *params["arguments"]["argv"]],
                                 cwd=self.state, env=child_environment(self.state),
                                 timeout_seconds=min(20, remaining), byte_limit=self.byte_limit,
                                 redact_paths=(self.executable.parent, self.state))
            self.events.append(result)
            if result["cleanup_status"] == "failed" or result["infrastructure_error"]:
                self.deadline = 0
            return {"content": [{"type": "text", "text": json.dumps({
                key: result[key] for key in ("stdout", "stderr", "exit_code", "timed_out", "output_limited")
            })}], "isError": result["exit_code"] != 0}

    def __enter__(self):
        broker = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(405)
                self.end_headers()

            def do_POST(self):
                if self.path != broker.path:
                    self.send_error(404)
                    return
                origin = self.headers.get("Origin")
                if origin and origin != f"http://127.0.0.1:{broker.server.server_port}":
                    self.send_error(403)
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 16384:
                        self.send_error(413)
                        return
                    request = json.loads(self.rfile.read(size))
                    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                        raise ValueError("Invalid request")
                    if "id" not in request:
                        self.send_response(202)
                        self.end_headers()
                        return
                    try:
                        response = {"jsonrpc": "2.0", "id": request["id"], "result": broker.dispatch(request)}
                    except ValueError:
                        response = {"jsonrpc": "2.0", "id": request["id"],
                                    "error": {"code": -32601, "message": "Unsupported method"}}
                    data = json.dumps(response).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (ValueError, OSError):
                    self.close_connection = True

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}{self.path}"
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=22)
