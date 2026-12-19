#!/usr/bin/env bun
// Read-only Ben activity. The browser supplies its own session; no credential is printed or saved.
import { parseArgs } from "node:util";
const { values } = parseArgs({
  options: {
    target: { type: "string" },
    port: { type: "string", default: "9222" },
  },
});
if (!values.target)
  throw Error("--target must identify the finance run's owned Ben card tab");
const api = "https://api.thanksben.com/cockpit/v1.0/";
const targets = await (
  await fetch(`http://127.0.0.1:${values.port}/json/list`)
).json();
const tab = targets.find((t) => t.id === values.target);
if (!tab) throw Error("Owned provider tab absent");
const portal = new URL(tab.url),
  cardID = portal.pathname.match(/^\/wallet\/card\/([a-f0-9-]{36})$/)?.[1];
if (
  !portal.hostname.endsWith(".thanksben.com") ||
  portal.protocol !== "https:" ||
  !cardID
)
  throw Error("Open the owned Ben card activity first");
const cardURL = api + "managed-cards/" + cardID + "/";
const socket = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  socket.onopen = resolve;
  socket.onerror = reject;
});
let sequence = 0;
const calls = new Map();
let receive;
const credential = new Promise((resolve, reject) => {
  receive = resolve;
  setTimeout(() => {
    socket.close();
    reject(Error("Provider read credential not observed"));
  }, 30000).unref();
});
socket.onmessage = (event) => {
  const message = JSON.parse(event.data);
  if (calls.has(message.id)) {
    calls.get(message.id)(message);
    calls.delete(message.id);
  }
  if (
    message.method === "Network.requestWillBeSent" &&
    message.params.request.url.startsWith(cardURL)
  ) {
    const headers = message.params.request.headers,
      key = Object.keys(headers).find(
        (k) => k.toLowerCase() === "authorization",
      );
    if (key) receive(headers[key]);
  }
};
const call = (method, params = {}) =>
  new Promise((resolve) => {
    const id = ++sequence;
    calls.set(id, resolve);
    socket.send(JSON.stringify({ id, method, params }));
  });
await call("Network.enable");
await call("Page.reload");
const bearer = await credential;
socket.close();
const read = async (url) => {
  const response = await fetch(url, {
    headers: {
      Authorization: bearer,
      Origin: portal.origin,
      Referer: portal.origin + "/",
    },
    redirect: "error",
  });
  if (!response.ok) throw Error("Ben activity HTTP " + response.status);
  return response.json();
};
const transactions = await read(cardURL + "transactions/"),
  wallets = await read(api + "wallets/");
if (!Array.isArray(transactions) || !Array.isArray(wallets.managed_cards))
  throw Error("Unexpected provider activity shape");
const wallet = wallets.managed_cards.find((w) => w.id?.id === cardID);
if (!wallet) throw Error("Wallet identity mismatch");
// Allowlist benefit facts. Physical card fields and credential-bearing receipt URLs stay out.
const metadata = Object.fromEntries(
  ["balances", "currency", "card_display_name"].map((k) => [k, wallet[k]]),
);
metadata.allowance = Object.fromEntries(
  [
    "name",
    "amount",
    "amount_currency",
    "interval",
    "next_schedule_at",
    "rollover",
    "employee_renewal_timezone",
    "max_rollover_amount",
    "recurring",
  ].map((k) => [k, wallet.allowance?.[k]]),
);
for (const record of transactions) record.receipt_url = null;
const capture = {
  captured_at: new Date().toISOString(),
  provider: "Ben",
  managed_card_id: cardID,
  wallet: metadata,
  transactions,
};
// Reuse the finance landing redactor; it never receives the browser credential.
const helper = new URL("./ingest", import.meta.url).pathname;
const redact = Bun.spawn(
  [
    "python3",
    "-c",
    "import json,runpy,sys; f=runpy.run_path(sys.argv[1])['sanitize_account_digits']; print(json.dumps(f(json.load(sys.stdin))))",
    helper,
  ],
  {
    stdin: new Response(JSON.stringify(capture)),
    stdout: "pipe",
    stderr: "pipe",
  },
);
const output = await new Response(redact.stdout).text();
if (await redact.exited) throw Error("Finance privacy redaction failed");
process.stdout.write(output);
