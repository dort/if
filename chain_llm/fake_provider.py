"""A stand-in for the model provider that logs every request it receives.

It answers any POST with one fixed chat completion holding a single tool call.
Each request is appended to the log file and flushed to disk before the answer
is sent, so the log is an independent record of what reached the provider.

Usage: python -m chain_llm.fake_provider --port 8089 --log FILE

Each log line is a JSON object: time, path, session, attempt and
request_deploy_id (from the X-Session, X-Attempt and X-Request-Deploy-Id
headers, null if absent), and body (base64 of the request body).
"""
import argparse
import base64
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COMPLETION = json.dumps({
    "id": "fake-completion", "object": "chat.completion", "created": 0, "model": "fake",
    "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "call_1", "type": "function",
                        "function": {"name": "send", "arguments": "{\"content\": \"reply from the fake provider\"}"}}]}}],
    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
}).encode()


class Handler(BaseHTTPRequestHandler):
    log_file = None

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.log_file.write(json.dumps({
            "time": time.time(), "path": self.path, "session": self.headers.get("X-Session"),
            "attempt": self.headers.get("X-Attempt"), "request_deploy_id": self.headers.get("X-Request-Deploy-Id"),
            "body": base64.b64encode(body).decode()}) + "\n")
        self.log_file.flush()
        os.fsync(self.log_file.fileno())
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(COMPLETION)))
        self.end_headers()
        self.wfile.write(COMPLETION)

    def log_message(self, *arguments):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log", required=True)
    arguments = parser.parse_args()
    Handler.log_file = open(arguments.log, "a")
    ThreadingHTTPServer(("127.0.0.1", arguments.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
