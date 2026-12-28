"use strict";
const $ = id => document.getElementById(id);
let token = sessionStorage.getItem("comm_token") || "";
$("token").value = token;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + token, ...(opts.headers || {}) },
  });
  const data = await res.json().catch(() => ({ ok: false, error: "bad response" }));
  return { status: res.status, data };
}

async function loadHealth() {
  const res = await fetch("/api/health");
  const data = await res.json().catch(() => ({}));
  const service = data.service || {};
  $("health").textContent = data.ok && service.ok ? "healthy" : "attention";
  $("health").className = "badge " + (data.ok && service.ok ? "ok" : "bad");
}

function renderMessages(el, messages, allowAck, recipient) {
  el.innerHTML = "";
  if (!messages.length) { el.innerHTML = '<p class="muted">No messages.</p>'; return; }
  for (const m of messages) {
    const div = document.createElement("div");
    div.className = "msg";
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = `#${m.sequence} · ${m.act} · ${m.sender} → ${m.recipient} · ${m.status} · ${m.message_id}`;
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(m.payload, null, 1);
    div.append(meta, pre);
    if (allowAck && (m.status === "delivered" || m.status === "queued")) {
      const b = document.createElement("button");
      b.textContent = "Acknowledge";
      b.onclick = async () => {
        const r = await api(`/api/message/${encodeURIComponent(m.message_id)}/ack`, {
          method: "POST", body: JSON.stringify({ recipient }),
        });
        if (!r.data.ok) alert(r.data.error || "ack failed");
        await loadInbox();
      };
      div.append(b);
    }
    el.append(div);
  }
}

async function loadInbox() {
  const who = $("inboxWho").value.trim();
  const r = await api(`/api/inbox?recipient=${encodeURIComponent(who)}`);
  if (!r.data.ok) { $("inbox").innerHTML = `<p class="muted">${r.data.error || "error"}</p>`; return; }
  renderMessages($("inbox"), r.data.messages || [], true, who);
}

async function loadOutbox() {
  const who = $("outboxWho").value.trim();
  const r = await api(`/api/outbox?sender=${encodeURIComponent(who)}`);
  if (!r.data.ok) { $("outbox").innerHTML = `<p class="muted">${r.data.error || "error"}</p>`; return; }
  renderMessages($("outbox"), r.data.messages || [], false, "");
}

async function loadDead() {
  const r = await api("/api/dead");
  if (!r.data.ok) { $("dead").innerHTML = `<p class="muted">${r.data.error || "error"}</p>`; return; }
  renderMessages($("dead"), r.data.messages || [], false, "");
}

$("saveToken").onclick = () => { token = $("token").value.trim(); sessionStorage.setItem("comm_token", token); loadAll(); };
$("sendForm").onsubmit = async ev => {
  ev.preventDefault();
  const body = {
    sender: $("sender").value.trim(), recipient: $("recipient").value.trim(),
    act: $("act").value, payload: $("payload").value,
  };
  const d = $("dedupe").value.trim(); if (d) body.dedupe_key = d;
  const r = await api("/api/messages", { method: "POST", body: JSON.stringify(body) });
  $("sendResult").textContent = JSON.stringify(r.data, null, 2);
  if (r.data.ok) { $("payload").value = ""; loadAll(); }
};
$("loadInbox").onclick = loadInbox;
$("loadOutbox").onclick = loadOutbox;
$("loadDead").onclick = loadDead;
$("deliverBtn").onclick = async () => {
  const r = await api("/api/deliver", { method: "POST", body: "{}" });
  if (!r.data.ok) alert(r.data.error || "deliver failed");
  loadInbox(); loadHealth();
};

function loadAll() { loadHealth(); loadInbox(); loadOutbox(); }
loadAll();
