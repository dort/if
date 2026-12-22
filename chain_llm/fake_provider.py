"""A stand-in for the model provider that logs every request it receives.

It answers any POST with one fixed chat completion holding a single tool call,
or, with --responses, with the completions from a JSON file in order: the n-th
request gets the n-th entry of the file's array, and the last entry repeats.
Each request is appended to the log file and flushed to disk before the answer
is sent, so the log is an independent record of what reached the provider.

Usage: python -m chain_llm.fake_provider [--bind ADDRESS] --port 8089 --log FILE [--responses FILE]

Each log line is a JSON object: time, path, has_authorization (whether an
Authorization header was sent; its value is never logged), session, attempt and
request_deploy_id (from the X-Session, X-Attempt and X-Request-Deploy-Id
headers, null if absent), body (base64 of the request body), status (HTTP
status) and response_body (base64 of the exact reply selected before sending).
"""
import argparse
import base64
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

COMPLETION = json.dumps({
    "id": "fake-completion", "object": "chat.completion", "created": 0, "model": "fake",
    "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "call_1", "type": "function",
                        "function": {"name": "send", "arguments": "{\"content\": \"reply from the fake provider\"}"}}]}}],
    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
}).encode()


class Handler(BaseHTTPRequestHandler):
    # One request at a time (HTTPServer is single-threaded), so the counter needs no lock.
    log_file = None
    responses = [COMPLETION]
    status = 200
    served = 0

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        answer = self.responses[min(Handler.served, len(self.responses) - 1)]
        Handler.served += 1
        self.log_file.write(json.dumps({
            "time": time.time(), "path": self.path, "has_authorization": "Authorization" in self.headers,
            "session": self.headers.get("X-Session"),
            "attempt": self.headers.get("X-Attempt"), "request_deploy_id": self.headers.get("X-Request-Deploy-Id"),
            "body": base64.b64encode(body).decode(), "status": self.status,
            "response_body": base64.b64encode(answer).decode()}) + "\n")
        self.log_file.flush()
        os.fsync(self.log_file.fileno())
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *arguments):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bind", default="127.0.0.1", help="address to listen on")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--responses", help="JSON file holding an array of chat completion objects")
    arguments = parser.parse_args()
    if arguments.responses:
        with open(arguments.responses) as file:
            Handler.responses = [json.dumps(completion).encode() for completion in json.load(file)]
    Handler.log_file = open(arguments.log, "a")
    HTTPServer((arguments.bind, arguments.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
