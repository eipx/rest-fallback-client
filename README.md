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

- **`RESTGeneric.py`** — a thin JSON-over-HTTP base client (`requests`), with a
  typed error taxonomy (`errors.py`), `(connect, read)` timeout tuples so
  unreachable hosts fail fast, and careful exception mapping
  (`requests.ConnectTimeout` inherits from both `ConnectionError` and
  `Timeout` — it must classify as a *connection* failure so the probe stays
  fallback-eligible).
- **`REST/SessionModuleImpl.py`, `REST/ProcessModuleImpl.py`** — pure REST
  implementations with the same public surface as their SOAP twins.
- **`SOAP/ProcessModuleImpl.py`** — the class every consumer already imports,
  now a transport-negotiating facade: construction probes the host by opening
  a REST session (one HTTP call — no extra cost, SOAP construction also opened
  a session); on failure it logs one warning per host and builds the legacy
  SOAP path instead. A small `delegateToREST` decorator routes each public
  method to whichever transport won. Methods stay defined on the class, so
  callers that invoke them unbound (`ProcessModuleImpl.stop_process(pm, id)`)
  keep working.

### The semantic trap worth knowing about

The legacy SOAP `stopProcess` **blocks until the process's output stream hits
EOF** — that is how callers get the complete stdout. The agent's REST
`DELETE .../processes/{token}` only drains *already-buffered* output, so a
naive port silently truncates the output of any process that is still
running. The REST client therefore reimplements the blocking semantics
client-side: poll the process status until it exits, then `GET .../output`
(a full read once the process is dead), then `DELETE ?force=true` — all under
one shared timeout budget.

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

## Note on what is included

The legacy SOAP transport itself (`SOAPGeneric.py`, `SOAP/SessionModuleImpl.py`)
predates this work and is not part of the snapshot — those files are
interface-only stubs so the facade reads and imports cleanly. The REST path
is complete and functional against an agent implementing the documented
endpoints (`POST /agent/sessions`, `POST .../processes/script`,
`GET .../processes/{token}`, `GET .../output`, `DELETE`).
