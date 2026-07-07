"""Verification of the construction-time transport dispatch.

Run from the repository root with:  python3 tests/test_transport.py

Covers the dispatch mechanics against synthetic classes, an end-to-end run of
the real modules against a fake in-process agent REST server, the old-agent
fallback probe decision, and the exception hierarchy. Stdlib only (plus
`requests`, which the client itself needs) — no test framework required.
"""
import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PASS = []


def check(name, condition):
    if condition:
        PASS.append(name)
        print(f"  ok  {name}")
    else:
        print(f"FAIL  {name}")
        sys.exit(1)


import Transport
from Transport import AgentTransportDispatch, probeRESTModule, soap_fallback_hosts
from errors import (AgentError, SOAPError, RESTError,
                    RESTTimeoutError, RESTResponseError)

captured_warnings = []


class ListHandler(logging.Handler):
    def emit(self, record):
        captured_warnings.append(record.getMessage())


logging.getLogger("Transport").addHandler(ListHandler())

# ---------------------------------------------------------------- Part A ---
print("Part A: dispatch mechanics against synthetic classes")

counts = {"twin": 0, "soap": 0}


class FakeTwin:
    def __init__(self, host, **kwargs):
        counts["twin"] += 1
        self.host = host
        self.kwargs = kwargs


class FakeSOAPBase:
    def __init__(self, host, **kwargs):
        counts["soap"] += 1
        self.host = host
        self.kwargs = kwargs


class FakeModule(AgentTransportDispatch, FakeSOAPBase):
    REST_TWIN = FakeTwin


os.environ.pop("AGENT_TRANSPORT", None)

# (a) REST-available: __new__ returns the twin, SOAP __init__ never runs,
#     twin __init__ runs exactly once
m = FakeModule("host-a")
check("(a) returns the twin instance", type(m) is FakeTwin)
check("(a) twin __init__ ran exactly once", counts["twin"] == 1)
check("(a) SOAP __init__ never ran", counts["soap"] == 0)

# (b) positional and keyword host forms, kwargs forwarded
m2 = FakeModule(host = "host-b")
m3 = FakeModule("host-c", port = 1234)
check("(b) keyword host form works", m2.host == "host-b")
check("(b) kwargs forwarded to the twin", m3.kwargs.get("port") == 1234)

# (c) isinstance/issubclass answer True for twin instances
check("(c) isinstance(twin, FakeModule)", isinstance(m, FakeModule))
check("(c) issubclass(FakeTwin, FakeModule)", issubclass(FakeTwin, FakeModule))

# (d) subclass without its own REST_TWIN constructs as the pure subclass,
#     overrides intact, and does NOT claim twin instances
class SubModule(FakeModule):
    def marker(self):
        return "sub"


s = SubModule("host-d")
check("(d) subclass constructs as itself", type(s) is SubModule)
check("(d) subclass override intact", s.marker() == "sub")
check("(d) subclass __init__ ran the SOAP body", counts["soap"] == 1)
check("(d) twin is NOT an instance of the subclass", not isinstance(m, SubModule))

# (e) AGENT_TRANSPORT decision table
class RefusingTwin:
    def __init__(self, host, **kwargs):
        raise RESTResponseError(500, "old agent", f"http://{host}")


class HangingTwin:
    def __init__(self, host, **kwargs):
        raise RESTTimeoutError(300, "POST /sessions")


class FallbackModule(AgentTransportDispatch, FakeSOAPBase):
    REST_TWIN = RefusingTwin


os.environ["AGENT_TRANSPORT"] = "soap"
counts["twin"] = 0
forced = FakeModule("host-e")
check("(e) soap: twin never constructed", counts["twin"] == 0)
check("(e) soap: SOAP instance returned", type(forced) is FakeModule)

os.environ["AGENT_TRANSPORT"] = "rest"
try:
    FallbackModule("host-f")
    check("(e) rest: probe failure raises", False)
except RESTResponseError:
    check("(e) rest: probe failure raises", True)

os.environ.pop("AGENT_TRANSPORT", None)
before = len(captured_warnings)
fb1 = FallbackModule("host-g")
fb2 = FallbackModule("host-g")
warns = captured_warnings[before:]
check("(e) auto: falls back to SOAP", type(fb1) is FallbackModule and type(fb2) is FallbackModule)
check("(e) auto: warns once per host", len(warns) == 1 and "host-g" in warns[0])


class TimeoutModule(AgentTransportDispatch, FakeSOAPBase):
    REST_TWIN = HangingTwin


try:
    TimeoutModule("host-h")
    check("(e) auto: timeout propagates, no double wait", False)
except RESTTimeoutError:
    check("(e) auto: timeout propagates, no double wait", True)

# ---------------------------------------------------------------- Part B ---
print("Part B: real modules against a fake in-process agent")

SESSION_TOKEN = "c2Vzc2lvbjE"
PROCESS_TOKEN = "cHJvY2VzczE"
# Mirrors the real agent: no reader thread; GET output does readAvailable
# while the process runs and a blocking EOF read once it is dead. The process
# stays "running" for two status polls, emitting output that MUST be drained
# meanwhile, with a remainder only readable after death.
state = {"status_calls": 0, "drained_while_running": 0}


def agent_is_dead():
    return state["status_calls"] >= 3


class FakeAgent(BaseHTTPRequestHandler):
    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/agent/sessions":
            self._json(201, {"sessionToken": SESSION_TOKEN, "sessionId": "session1"})
        elif self.path == f"/agent/sessions/{SESSION_TOKEN}/processes/script":
            self._json(201, {"processId": "process1", "processToken": PROCESS_TOKEN})
        else:
            self._json(404, {"error": "no such route"})

    def do_GET(self):
        base = f"/agent/sessions/{SESSION_TOKEN}/processes/{PROCESS_TOKEN}"
        if self.path == base:
            state["status_calls"] += 1
            self._json(200, {"status": "stopped" if agent_is_dead() else "running"})
        elif self.path == f"{base}/output":
            if agent_is_dead():
                self._json(200, {"output": "from the fake agent\n"})
            else:
                state["drained_while_running"] += 1
                chunk = "hello " if state["drained_while_running"] == 1 else ""
                self._json(200, {"output": chunk})
        else:
            self._json(404, {"error": "no such route"})

    def do_DELETE(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class OldAgent(BaseHTTPRequestHandler):
    """Pre-REST agent: catch-all handler answers 500 + text/html."""
    def _html(self):
        body = b"<html><body>Internal Server Error</body></html>"
        self.send_response(500)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_DELETE = lambda self: self._html()

    def log_message(self, *args):
        pass


new_agent = ThreadingHTTPServer(("127.0.0.1", 0), FakeAgent)
old_agent = ThreadingHTTPServer(("127.0.0.1", 0), OldAgent)
threading.Thread(target = new_agent.serve_forever, daemon = True).start()
threading.Thread(target = old_agent.serve_forever, daemon = True).start()
NEW_PORT = new_agent.server_address[1]
OLD_PORT = old_agent.server_address[1]

from SOAP.ProcessModuleImpl import ProcessModuleImpl
from REST.ProcessModuleImpl import ProcessModuleImpl as RESTProcessModuleImpl

pm = ProcessModuleImpl("127.0.0.1", port = NEW_PORT)
check("e2e: construction hands back the REST twin", type(pm) is RESTProcessModuleImpl)
check("e2e: isinstance(twin, ProcessModuleImpl)", isinstance(pm, ProcessModuleImpl))
check("e2e: REST session opened", pm.session.session_id == "session1")

pid = pm.start_script_process("echo hello")
check("e2e: start_script_process returns the process id", pid == "process1")
check("e2e: process_id property tracks it", pm.process_id == "process1")

out = pm.stop_process(pid)
check("e2e: full output assembled from drained chunks + EOF read",
      out == "hello from the fake agent\n")
check("e2e: status polled until no longer running", state["status_calls"] >= 3)
check("e2e: output drained while the process was running",
      state["drained_while_running"] >= 1)

# SOAP-parity contract of stop_process on degenerate ids
check("e2e: stop_process(None) returns '' like SOAP", pm.stop_process(None) == "")
check("e2e: stop_process on unknown id returns '' like SOAP (404 swallowed)",
      pm.stop_process("no-such-process") == "")

# copy/pickle guard: a copy would share live session state and force-kill
# the original's processes from its destructor
import copy as copy_module
import pickle
for op, fn in (("copy", lambda: copy_module.copy(pm)),
               ("deepcopy", lambda: copy_module.deepcopy(pm)),
               ("pickle", lambda: pickle.dumps(pm))):
    try:
        fn()
        check(f"guard: {op} of a live client raises TypeError", False)
    except TypeError:
        check(f"guard: {op} of a live client raises TypeError", True)

# invalid timeouts fail fast at the call site that sets them
for bad in (0, None):
    try:
        pm.set_timeout(bad)
        check(f"guard: set_timeout({bad!r}) raises ValueError", False)
    except ValueError:
        check(f"guard: set_timeout({bad!r}) raises ValueError", True)

# old-agent probe decision with the real twin
soap_fallback_hosts.clear()
before = len(captured_warnings)
probe = probeRESTModule(RESTProcessModuleImpl, "127.0.0.1", port = OLD_PORT)
check("e2e: old agent (500+html) probes to None -> SOAP fallback", probe is None)
check("e2e: fallback warned once", len(captured_warnings[before:]) == 1)

# in this snapshot the SOAP transport is an interface stub, so the fallback
# construction path must surface the elision rather than half-build anything
try:
    ProcessModuleImpl("127.0.0.1", port = OLD_PORT)
    check("e2e: fallback reaches the (elided) legacy SOAP transport", False)
except NotImplementedError:
    check("e2e: fallback reaches the (elided) legacy SOAP transport", True)

os.environ["AGENT_TRANSPORT"] = "rest"
try:
    probeRESTModule(RESTProcessModuleImpl, "127.0.0.1", port = OLD_PORT)
    check("e2e: AGENT_TRANSPORT=rest raises on old agent", False)
except RESTError:
    check("e2e: AGENT_TRANSPORT=rest raises on old agent", True)
os.environ.pop("AGENT_TRANSPORT", None)

# connection-refused (agent fully down) also probes to fallback in auto mode
down_port = old_agent.server_address[1]
old_agent.shutdown()
old_agent.server_close()
soap_fallback_hosts.clear()
probe = probeRESTModule(RESTProcessModuleImpl, "127.0.0.1", port = down_port)
check("e2e: connection refused probes to None -> SOAP fallback", probe is None)

# ---------------------------------------------------------------- Part C ---
print("Part C: wiring and exception hierarchy")

check("SOAPError and RESTError share the AgentError ancestor",
      issubclass(SOAPError, AgentError) and issubclass(RESTError, AgentError))
check("REST_TWIN wired on the SOAP class",
      ProcessModuleImpl.__dict__.get("REST_TWIN") is RESTProcessModuleImpl)

pm._process_tokens.clear()  # keep __del__ from re-contacting the fake agent
new_agent.shutdown()
new_agent.server_close()
print(f"\nALL {len(PASS)} CHECKS PASSED")
