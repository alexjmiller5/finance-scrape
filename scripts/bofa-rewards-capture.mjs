#!/usr/bin/env bun
// Read-only BofA per-purchase rewards. Drives the open rewards page's own statement filter and
// keeps the JSON the page receives, because the endpoint refuses requests the page did not make.
import { parseArgs } from "node:util";
const { values } = parseArgs({
  options: {
    target: { type: "string" },
    account: { type: "string" },
    port: { type: "string", default: "9222" },
  },
});
if (!values.target || !values.account)
  throw Error("--target (the owned tab, on the card's rewards page) and --account are required");

const collector = async () => {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const until = async (check) => {
    for (let i = 0; i < 80; i++) {
      const found = check();
      if (found) return found;
      await wait(150);
    }
    throw Error("The rewards page did not respond as expected");
  };
  const $ = (id) => document.getElementById(id);
  const responses = [];
  const { open } = XMLHttpRequest.prototype;
  XMLHttpRequest.prototype.open = function (method, url) {
    if (String(url).includes("redeemActivity"))
      this.addEventListener("loadend", () =>
        responses.push({
          status: this.status,
          body: typeof this.response === "string" ? this.response : JSON.stringify(this.response),
        }),
      );
    return open.apply(this, arguments);
  };
  const choose = (id, match) => {
    const option = [...$(id).options].find(match);
    if (!option) throw Error("Missing filter option in " + id);
    $(id).value = option.value;
    $(id).dispatchEvent(new Event("change", { bubbles: true }));
  };
  const showFilter = async () => {
    if (!$("transaction-filter-time-range")) (await until(() => $("filter-form-trigger"))).click();
    await until(() => $("transaction-filter-time-range"));
    await wait(300);
    choose("transaction-filter-time-range", (o) => o.value === "statementPeriod");
    await until(() => $("transaction-statement-period")?.options.length);
    await wait(250);
  };
  try {
    await showFilter();
    const periods = [...$("transaction-statement-period").options].map((o) => o.textContent.trim());
    const captures = [];
    for (const period of periods) {
      await showFilter();
      choose("transaction-statement-period", (o) => o.textContent.trim() === period);
      await wait(250);
      const seen = responses.length;
      $("apply-btn").click();
      const { status, body } = await until(() => responses[seen]);
      if (status !== 200) throw Error(`Rewards for ${period}: HTTP ${status}`);
      const { redeemActivity, errorInfo } = JSON.parse(body);
      captures.push({ period, observed_at: new Date().toISOString(), body: { redeemActivity, errorInfo } });
      await wait(250);
    }
    return captures;
  } finally {
    XMLHttpRequest.prototype.open = open;
  }
};

const tabs = await (await fetch(`http://127.0.0.1:${values.port}/json/list`)).json();
const tab = tabs.find((t) => t.id === values.target);
if (!tab) throw Error("Owned bank tab absent");
if (!new URL(tab.url).hostname.endsWith(".bankofamerica.com")) throw Error("Open the card's rewards page first");
const socket = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  socket.onopen = resolve;
  socket.onerror = reject;
});
const reply = await new Promise((resolve, reject) => {
  socket.onmessage = (event) => resolve(JSON.parse(event.data));
  socket.onclose = () => reject(Error("The tab closed during the capture"));
  socket.send(
    JSON.stringify({
      id: 1,
      method: "Runtime.evaluate",
      params: { expression: `(${collector})()`, awaitPromise: true, returnByValue: true },
    }),
  );
});
socket.onclose = null;
socket.close();
const failure = reply.error?.message ?? reply.result.exceptionDetails?.exception?.description;
if (failure) throw Error(failure);
const captures = reply.result.result.value;
if (!captures.some((c) => c.body.redeemActivity?.length)) throw Error("No reward rows in any statement; not a usable capture");
console.log(JSON.stringify({ account_id: values.account, observed_at: new Date().toISOString(), captures }, null, 1));
