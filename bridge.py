#!/usr/bin/env python3
"""
AgentRun -> OpenAI-compatible bridge for 9Router.

AgentRun speaks a runs API (POST /v2/agents/{agent_id}/runs, then poll),
9Router expects an OpenAI-compatible upstream (GET /v1/models,
POST /v1/chat/completions). This bridge translates between the two.

Pure Python stdlib, no dependencies. Works in Termux, Linux, anywhere
with python3.

Config (environment variables):
  AGENTRUN_API_KEY     required, your AgentRun API key (Bearer)
  AGENTRUN_BASE_URL    default https://api.agentrun.ai
  AGENTRUN_AGENT_ID    default agent used when the requested model does
                       not match an agent id (also listed in /v1/models)
  AGENTRUN_MAX_COST_USD  per-run cost cap, default 1.00
                       (AgentRun refuses caps below $1.00 at effort low)
  AGENTRUN_EFFORT      low | medium | high, default low
  AGENTRUN_POLL_S      poll interval seconds, default 2
  AGENTRUN_TIMEOUT_S   run timeout seconds, default 600
  BRIDGE_HOST          default 127.0.0.1
  BRIDGE_PORT          default 20200
  BRIDGE_API_KEY       optional. If set, incoming requests must carry
                       "Authorization: Bearer <BRIDGE_API_KEY>".
                       Use this as the API key in 9Router's connection.
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AGENTRUN_API_KEY = os.environ.get("AGENTRUN_API_KEY", "").strip()
AGENTRUN_BASE_URL = os.environ.get("AGENTRUN_BASE_URL", "https://api.agentrun.ai").rstrip("/")
DEFAULT_AGENT_ID = os.environ.get("AGENTRUN_AGENT_ID", "").strip()
MAX_COST_USD = float(os.environ.get("AGENTRUN_MAX_COST_USD", "1.00"))
EFFORT = os.environ.get("AGENTRUN_EFFORT", "low").strip() or "low"
POLL_S = float(os.environ.get("AGENTRUN_POLL_S", "2"))
TIMEOUT_S = float(os.environ.get("AGENTRUN_TIMEOUT_S", "600"))
BRIDGE_HOST = os.environ.get("BRIDGE_HOST", "127.0.0.1")
BRIDGE_PORT = int(os.environ.get("BRIDGE_PORT", "20200"))
BRIDGE_API_KEY = os.environ.get("BRIDGE_API_KEY", "").strip()

# AgentRun sits behind Cloudflare, which 403s the Python default UA.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class AgentRunError(Exception):
    def __init__(self, status, payload):
        super().__init__(f"AgentRun HTTP {status}: {payload}")
        self.status = status
        self.payload = payload


def agentrun(method, path, body=None, timeout=60):
    url = AGENTRUN_BASE_URL + path
    data = None
    headers = {"User-Agent": UA, "Authorization": f"Bearer {AGENTRUN_API_KEY}"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            payload = {"raw": raw[:1000]}
        raise AgentRunError(e.code, payload)


def list_agents():
    """Return AgentRun agents as seen by the API key. Never raises."""
    try:
        _, out = agentrun("GET", "/v2/agents")
        return out.get("agents", []) or []
    except Exception:
        return []


def resolve_agent_id(model):
    """Model name in 9Router = agent_id in AgentRun.

    Falls back to AGENTRUN_AGENT_ID, then to the first agent the key sees.
    """
    model = (model or "").strip()
    agents = list_agents()
    ids = []
    for a in agents:
        aid = a.get("agent_id") or (a.get("definition") or {}).get("id")
        if aid:
            ids.append(aid)
    if model and model in ids:
        return model
    if model and model not in ("auto", "") and not ids:
        # No agent list visible; trust the requested model as an agent id.
        return model
    if DEFAULT_AGENT_ID:
        return DEFAULT_AGENT_ID
    if ids:
        return ids[0]
    return model or ""


def messages_to_content(messages):
    """Flatten OpenAI messages into one AgentRun input.content string."""
    parts = []
    for m in messages or []:
        role = m.get("role", "user")
        content = m.get("content", "")
        if isinstance(content, list):
            texts = []
            for c in content:
                if isinstance(c, dict) and c.get("type") in ("text", "input_text"):
                    texts.append(str(c.get("text", "")))
                elif isinstance(c, str):
                    texts.append(c)
            content = "\n".join(texts)
        content = str(content).strip()
        if not content:
            continue
        if role == "system":
            parts.append(f"[System]\n{content}")
        elif role == "assistant":
            parts.append(f"Assistant: {content}")
        elif role == "tool":
            parts.append(f"Tool result: {content}")
        else:
            parts.append(f"User: {content}")
    return "\n\n".join(parts).strip()


def run_agent(agent_id, content):
    body = {
        "input": {"content": content},
        "max_cost_usd": MAX_COST_USD,
        "effort": EFFORT,
    }
    status, out = agentrun("POST", f"/v2/agents/{agent_id}/runs", body=body)
    if status not in (200, 201, 202):
        raise AgentRunError(status, out)
    run_id = out.get("run_id")
    if not run_id:
        raise AgentRunError(502, {"error": "AgentRun reply had no run_id", "got": out})
    deadline = time.time() + TIMEOUT_S
    current = out
    while time.time() < deadline:
        st = current.get("status")
        if st == "completed":
            return current
        if st in ("failed", "cancelled", "canceled", "error", "ended"):
            # 'ended' without completed is treated as finished; the caller
            # checks result presence. Fail loudly for the others.
            if st == "ended" and (current.get("result") or {}).get("final_answer"):
                return current
            raise AgentRunError(502, {"error": f"run ended with status {st}",
                                      "run": current})
        time.sleep(POLL_S)
        _, current = agentrun("GET", f"/v2/runs/{run_id}")
    raise AgentRunError(504, {"error": f"run {run_id} timed out after {TIMEOUT_S}s"})


def extract_answer(run):
    result = run.get("result") or {}
    answer = result.get("final_answer")
    if answer is None:
        answer = result.get("output")
    if answer is None:
        answer = ""
    if not isinstance(answer, str):
        answer = json.dumps(answer, ensure_ascii=False)
    return answer


def extract_usage(run):
    tokens = ((run.get("cost") or {}).get("tokens") or {})
    inp = int(tokens.get("input") or 0)
    outp = int(tokens.get("output") or 0)
    return {"prompt_tokens": inp, "completion_tokens": outp,
            "total_tokens": inp + outp}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("[bridge] " + (fmt % args) + "\n")

    def _send_json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, code, message, err_type="invalid_request_error"):
        self._send_json(code, {"error": {"message": str(message),
                                         "type": err_type, "code": code}})

    def _check_auth(self):
        if not BRIDGE_API_KEY:
            return True
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {BRIDGE_API_KEY}":
            return True
        self._error(401, "Invalid bridge API key", "authentication_error")
        return False

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path in ("/", "/health"):
            self._send_json(200, {"status": "ok", "bridge": "agentrun-9router"})
            return
        if path == "/v1/models":
            if not self._check_auth():
                return
            models = []
            seen = set()
            for a in list_agents():
                aid = a.get("agent_id") or (a.get("definition") or {}).get("id")
                if aid and aid not in seen:
                    seen.add(aid)
                    models.append({"id": aid, "object": "model",
                                   "created": 0, "owned_by": "agentrun"})
            if DEFAULT_AGENT_ID and DEFAULT_AGENT_ID not in seen:
                models.append({"id": DEFAULT_AGENT_ID, "object": "model",
                               "created": 0, "owned_by": "agentrun"})
            self._send_json(200, {"object": "list", "data": models})
            return
        self._error(404, f"Unknown path {path}")

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path != "/v1/chat/completions":
            self._error(404, f"Unknown path {path}")
            return
        if not self._check_auth():
            return
        if not AGENTRUN_API_KEY:
            self._error(500, "AGENTRUN_API_KEY is not set on the bridge",
                        "server_error")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length) or b"{}")
        except Exception as e:
            self._error(400, f"Bad JSON body: {e}")
            return
        model_req = req.get("model", "")
        stream = bool(req.get("stream"))
        content = messages_to_content(req.get("messages"))
        if not content:
            self._error(400, "No message content")
            return
        try:
            agent_id = resolve_agent_id(model_req)
            if not agent_id:
                self._error(400, "No AgentRun agent available. Set "
                                 "AGENTRUN_AGENT_ID or create an agent first.")
                return
            run = run_agent(agent_id, content)
            answer = extract_answer(run)
            usage = extract_usage(run)
        except AgentRunError as e:
            self._error(502 if e.status >= 500 else e.status,
                        json.dumps(e.payload, ensure_ascii=False)[:2000],
                        "upstream_error")
            return
        except Exception as e:
            self._error(502, f"Bridge error: {e}", "upstream_error")
            return

        created = int(time.time())
        cid = "chatcmpl-" + str(run.get("run_id") or created)
        if not stream:
            self._send_json(200, {
                "id": cid, "object": "chat.completion", "created": created,
                "model": model_req or agent_id,
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": answer},
                             "finish_reason": "stop"}],
                "usage": usage,
            })
            return
        # Streaming: the run is already finished (AgentRun is async), so the
        # answer is sent as one content chunk, then the finish chunk.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        # No Content-Length on a stream, so the connection must close at
        # [DONE] or clients that read to EOF hang.
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def chunk(delta, finish=None, with_usage=False):
            obj = {"id": cid, "object": "chat.completion.chunk",
                   "created": created, "model": model_req or agent_id,
                   "choices": [{"index": 0, "delta": delta,
                                "finish_reason": finish}]}
            if with_usage:
                obj["usage"] = usage
            return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode()

        try:
            self.wfile.write(chunk({"role": "assistant", "content": ""}))
            if answer:
                self.wfile.write(chunk({"content": answer}))
            self.wfile.write(chunk({}, finish="stop", with_usage=True))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    if not AGENTRUN_API_KEY:
        sys.stderr.write("WARNING: AGENTRUN_API_KEY is not set. "
                         "/v1/models works, chat calls will fail.\n")
    server = ThreadingHTTPServer((BRIDGE_HOST, BRIDGE_PORT), Handler)
    print(f"AgentRun bridge listening on http://{BRIDGE_HOST}:{BRIDGE_PORT}/v1 "
          f"(default agent: {DEFAULT_AGENT_ID or 'auto'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
