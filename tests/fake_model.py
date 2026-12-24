"""A local stand-in for an OpenAI-compatible service. `script` is a list of
functions: each gets the last tool result and returns (tool, args) or text."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer


@contextmanager
def fake_model(script):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            step = script[len(requests)]
            requests.append(body)
            reply = step(body["messages"][-1]["content"])
            message = {"role": "assistant", "content": None}
            if isinstance(reply, str):
                message["content"] = reply
            else:
                name, args = reply
                args = args if isinstance(args, str) else json.dumps(args)
                message["tool_calls"] = [{
                    "id": f"call_{len(requests)}", "type": "function",
                    "function": {"name": name, "arguments": args},
                    "extra_content": {"signature": "keep-me"}}]
            data = json.dumps({
                "id": "x", "object": "chat.completion", "created": 0, "model": "fake",
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2,
                          "total_tokens": 12}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
