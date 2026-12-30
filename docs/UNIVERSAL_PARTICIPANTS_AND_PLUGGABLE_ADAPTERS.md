# Universal Participants and Pluggable Adapters

Agent-Bridge-Comm is not Kai/Pi-specific. Any connected AI agent, app, model,
sub-agent, team worker or external peer can participate, and participants or
transports can be added/removed at runtime without changing the core service.

## Identity and participation (add/remove)
- `CommService.register_agent(agent_id, token, scopes, expires_at?)`
- `CommService.provision_token(agent_id)` / `revoke_agent(agent_id)`
- Runtime adapter (`Agent-Bridge engineering_bridge/comm_runtime_adapter.py`):
  - `RuntimeAdapter.add_sender(agent_id)` / `remove_sender(agent_id)`
  - `add_handler(act, fn)` / `remove_handler(act)`
  - one adapter instance per local participant identity (`recipient`).
- Any number of local or remote agents may coexist with isolated identities,
  scopes, inboxes and execution ledgers.

## Transport adapters (`comm_adapters.py`)
- `AdapterRegistry`: register(name, adapter, replace=False), unregister(name),
  deliver(name, message, endpoint=None), list() with health.
- `FileDropAdapter`: atomic local filesystem drop for local IPC and offline
  store-and-forward.
- `WebhookAdapter`: outbound JSON webhook; HTTPS enforced by default, bounded
  timeout, optional bearer token, endpoint override per delivery.
- Additional transports (WebSocket/SSE/A2A/MCP/GitHub) follow the same
  adapter contract (`send(message, endpoint)` + optional `health`).

## Engine-agnostic cycles
A "cycle" is between any authenticated participants A→B (or A→team/sub-agent),
not specifically Kai↔Pi. The existing GitHub queue remains one adapter/fallback;
other connected agents can be added or removed without altering contracts.
