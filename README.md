# rest-fallback-client

A REST-first client for a remote script-execution agent, with transparent
fallback to the agent's legacy SOAP interface. Extracted (and de-identified)
from a real SOAP-to-REST migration of an internal test-automation client.

## The problem

Test tooling runs scripts on remote hosts through an agent that historically
exposed only SOAP. Newer agent builds add a REST API on the **same port**, but
the fleet upgrades host by host — so the client must use REST where it exists
and keep working over SOAP everywhere else, without any changes in the many
scripts that already construct the client.

## The design

The transport conditional runs **once, at construction time**, and every
object that ever exists is a pure, fully-initialized, single-transport
instance.

- **`RESTGeneric.py`** — a thin JSON-over-HTTP base client (`requests`), with a
  typed error taxonomy (`errors.py`), `(connect, read)` timeout tuples so
  unreachable hosts fail fast, and careful exception mapping
  (`requests.ConnectTimeout` inherits from both `ConnectionError` and
  `Timeout` — it must classify as a *connection* failure so the probe stays
  fallback-eligible).
- **`REST/SessionModuleImpl.py`, `REST/ProcessModuleImpl.py`** — pure REST
  implementations with the same public surface as their SOAP twins.
- **`Transport.py`** — all transport policy in one place: the probe (opening a
  REST session — one HTTP call, no extra cost, since SOAP construction also
  opened a session), the `AGENT_TRANSPORT` override, warn-once-per-host
  fallback logging, and the `AgentTransportDispatch` mixin that performs the
  dispatch.
- **`SOAP/ProcessModuleImpl.py`** — the class every consumer already imports,
  back to being a *pure SOAP* implementation. It declares its REST counterpart
  in one line (`REST_TWIN = ...`); the mixin's `__new__` probes the host and
  simply returns the constructed REST twin when the agent serves REST.

### How the dispatch works

`AgentTransportDispatch.__new__` returns an object of a *different class* (the
REST twin) when the probe succeeds. CPython's `type.__call__` then skips
`__init__` — it checks the returned object with a C-level subtype test, so the
SOAP `__init__` never runs against a REST-backed object and there is no
half-initialized hybrid state, ever. A small metaclass keeps `isinstance()`
and `issubclass()` honest for callers that type-check against the class they
imported: a class claims its **own** `REST_TWIN`'s instances (and only its
own — a subclass that doesn't declare one neither dispatches nor claims
twins).

Adding REST support to another module is the same one-line declaration —
write the pure REST twin, add `REST_TWIN` to the SOAP class. No per-method
routing decorators, no hand-written property bridges, no split state.

### Why v1 (the delegation facade) was replaced

The first version of this extraction kept the SOAP class as a runtime facade:
construction probed for REST, stashed the twin on the instance, and a
`delegateToREST` decorator routed each public method to whichever transport
won. It worked, but the structure was wrong in ways that compound:

- When REST won, the SOAP `__init__` returned early, leaving an object that
  *is-a* SOAP client whose entire inherited surface was reachable but broken —
  which invariants held was decided at runtime by the remote agent's version.
- Delegation was opt-in per method and enforced by nothing. Every new method
  needed the decorator remembered, every property a hand-written bridge, and a
  forgotten one didn't crash — it silently read stale state from the facade
  half of the split object.
- The pattern lived inline in one module and would have been copy-pasted into
  every sibling module that grows a REST twin.

The facade also propped up a caller idiom of invoking methods unbound through
the class (`ProcessModuleImpl.stop_process(pm, id)`), which only worked
because the class attribute happened to be the decorator's wrapper. v2
retires that idiom (callers use bound calls, as they should) instead of
building permanent machinery to keep it alive.

### The semantic trap worth knowing about

The legacy SOAP `stopProcess` **blocks until the process's output stream hits
EOF** — that is how callers get the complete stdout. The agent's REST
`DELETE .../processes/{token}` only drains *already-buffered* output, so a
naive port silently truncates the output of any process that is still
running.

It gets worse: the agent has **no reader thread** — the child's stdout pipe
is consumed only when a request asks for it. Under SOAP that blocking
read-to-EOF *was* the pipe drain. So a REST client that merely polls status
and reads output at the end deadlocks on any process that writes more than
the OS pipe buffer (~64 KB): the child blocks on `write`, never exits, and
the poll loop times out — output lost. (Found by reviewing the agent's
server source; reproduced before fixed.)

The REST client therefore reimplements the blocking semantics faithfully:
**drain `GET .../output` on every status poll** (a non-blocking
`readAvailable` server-side, which keeps the pipe flowing exactly like
SOAP's blocking read did), accumulate the chunks, and once the process
exits, take the final `GET .../output` (a full EOF read on a dead process)
and `DELETE ?force=true` — every call capped by one shared timeout budget so
a hung agent cannot stall past the caller's deadline.

### Fallback matrix

| Situation | Result |
|---|---|
| agent with REST module | REST used; construction cost identical to SOAP |
| agent running, pre-REST (probe gets a non-JSON error page) | one warning, transparent SOAP fallback |
| agent down (connection refused) | REST probe fails, SOAP fails identically — error surface unchanged from the pre-migration client |
| `AGENT_TRANSPORT=soap` | SOAP only (operational kill switch) |
| `AGENT_TRANSPORT=rest` | REST only; probe failure raises (strict mode for CI) |

Read timeouts deliberately do **not** trigger fallback: a reachable-but-hung
agent would stall SOAP just the same, and falling back would double the wait
while masking the real problem.

Both error hierarchies share the `AgentError` ancestor, so callers that must
survive a host switching transports can catch one exception type while logs
still say which transport actually failed.

## Tests

`python3 tests/test_transport.py` — stdlib-only harness covering the dispatch
mechanics (construction returns the twin, `__init__` skip, kwargs forwarding,
`isinstance` semantics, subclass behavior, the full `AGENT_TRANSPORT` decision
table, warn-once fallback) and an end-to-end run of the real client against a
fake in-process agent that mirrors the real output semantics (`readAvailable`
chunks while running, EOF read once dead) — proving the drain-while-polling
assembly, the old-agent/connection-refused probe decisions, the SOAP-parity
contract on dead/unknown process ids, and the copy/pickle and timeout guards.

## Note on what is included

The legacy SOAP transport itself (`SOAPGeneric.py`, `SOAP/SessionModuleImpl.py`)
predates this work and is not part of the snapshot — those files are
interface-only stubs so the facade reads and imports cleanly. The REST path
is complete and functional against an agent implementing the documented
endpoints (`POST /agent/sessions`, `POST .../processes/script`,
`GET .../processes/{token}`, `GET .../output`, `DELETE`).
