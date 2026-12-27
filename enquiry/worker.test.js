// Run with `node --test enquiry/worker.test.js` (Node 24). A real SQLite database stands in
// for Cloudflare's, and a recorder stands in for Resend: nothing is sent.
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "./worker.js";

const SITE = "https://weddingroomfinder.co.uk";
const ROOMS = {
  "town-hall": { place: "Oak Room, Town Hall", council_id: "testham", council: "Testham Council", email: "ceremonies@testham.example" },
};
const read = (name) => readFileSync(new URL(name, import.meta.url), "utf8");
const inDays = (n) => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);

let sqlite, env, sent, resendDown, alertDown, verdict, checked, later;
const realFetch = globalThis.fetch;
const realError = console.error;

beforeEach(() => {
  sqlite = new DatabaseSync(":memory:");
  sqlite.exec(read("migrations/0001_enquiries.sql"));
  const statement = (sql, args = []) => ({
    bind: (...values) => statement(sql, values),
    first: async () => sqlite.prepare(sql).get(...args) ?? null,
    run: async () => ({ meta: { changes: Number(sqlite.prepare(sql).run(...args).changes) } }),
  });
  env = {
    SITE_URL: SITE, MAIL_DOMAIN: "weddingroomfinder.co.uk",
    RESEND_API_KEY: "key", TURNSTILE_SECRET_KEY: "secret",
    DB: { prepare: (sql) => statement(sql) },
    SITE: { fetch: async () => Response.json(ROOMS) },
    LIMITER: { limit: async () => ({ success: true }) },
  };
  sent = []; resendDown = false; alertDown = false; checked = []; later = [];
  verdict = { success: true, action: "enquiry", hostname: "weddingroomfinder.co.uk" };
  console.error = () => {};
  globalThis.fetch = async (url, init) => {
    if (url.startsWith("https://challenges.cloudflare.com/")) {
      checked.push(JSON.parse(init.body));
      return verdict ? Response.json(verdict) : new Response("", { status: 503 });
    }
    if (resendDown) return new Response("{}", { status: 500 });
    if (alertDown && JSON.parse(init.body).from.includes("alerts")) return new Response("{}", { status: 500 });
    sent.push(JSON.parse(init.body));
    return Response.json({ id: `sent-${sent.length}` });
  };
});
afterEach(() => { globalThis.fetch = realFetch; console.error = realError; });

const ask = (change = {}, headers = {}) =>
  worker.fetch(new Request(`${SITE}/api/enquiry`, {
    method: "POST",
    headers: { Origin: SITE, "Content-Type": "application/json", ...headers },
    body: JSON.stringify({ room: "town-hall", date: inDays(200), email: "couple@example.com", message: "Is this date free, please?", website: "", check: "pass", ...change }),
  }), env, { waitUntil: (work) => later.push(work) });

const row = () => sqlite.prepare("SELECT * FROM enquiries").get();
const count = () => sqlite.prepare("SELECT COUNT(*) AS n FROM enquiries").get().n;

test("the council is told where the couple came from, and how to write to them", async () => {
  const response = await ask();
  assert.equal(response.status, 200);
  assert.deepEqual(sent[0].to, ["ceremonies@testham.example"]);
  assert.equal(sent[0].reply_to, undefined, "Reply goes to the site, not to the couple");
  assert.ok(sent[0].text.includes("click their email address: couple@example.com"));
  assert.match(sent[0].html, /<a href="mailto:couple@example\.com\?subject=Re%3A%20WeddingRoomFinder[^"]*">couple@example\.com<\/a>/);
  assert.ok(sent[0].from.endsWith("<enquiries@weddingroomfinder.co.uk>"));
  assert.ok(sent[0].subject.startsWith("WeddingRoomFinder enquiry: Oak Room, Town Hall"));
  assert.ok(sent[0].text.startsWith("A couple found this room on WeddingRoomFinder"));
  assert.ok(sent[0].text.includes("Is this date free, please?"));
  const { ref } = await response.json();
  assert.ok(sent[0].subject.includes(ref));
  assert.equal(row().ref, ref);
});

test("the council is told how to have its room changed or removed", async () => {
  await ask();
  for (const body of [sent[0].text, sent[0].html.replaceAll("&#39;", "'")]) {
    assert.match(body, /information corrected, its pictures changed, or the room taken off the website\? Write to us at enquiries@weddingroomfinder\.co\.uk/);
  }
});

test("what the couple types cannot become part of the email's code", async () => {
  await ask({ message: '<img src=x onerror="a"> & <b>hello</b>', email: "o'neil&co@example.com" });
  assert.ok(!/<img|<b>/.test(sent[0].html));
  assert.ok(sent[0].html.includes("&#60;b&#62;hello"));
  assert.ok(sent[0].html.includes('href="mailto:o&#39;neil%26co@example.com?subject='));
  assert.ok(sent[0].text.includes("<b>hello</b>"), "the plain version keeps their words");
});

test("nothing about the couple is stored", async () => {
  await ask({ message: "We are Sam and Alex. Is this free?" });
  assert.deepEqual(Object.keys(row()).sort(), ["council_id", "ref", "room_id", "sent_at", "wedding_date"]);
  assert.ok(!/couple@example|Sam|Alex/.test(JSON.stringify(row())));
});

test("the page cannot choose who receives the email", async () => {
  await ask({ to: "victim@example.org", council_email: "victim@example.org" });
  assert.deepEqual(sent[0].to, ["ceremonies@testham.example"]);
  for (const room of ["nowhere", "__proto__", "constructor", null, ["town-hall"]]) {
    assert.equal((await ask({ room })).status, 400);
  }
  assert.equal(sent.length, 1);
});

test("test mode sends everything to the test address", async () => {
  env.ENQUIRY_TEST_TO = "owner@example.net";
  await ask();
  assert.deepEqual(sent[0].to, ["owner@example.net"]);
});

test("the owner is told of each enquiry, but nothing about the couple", async () => {
  env.ALERT_TO = " owner@example.net ";
  const { ref } = await (await ask({ message: "We are Sam and Alex. Is this free?" })).json();
  await Promise.all(later);
  assert.equal(sent.length, 2);
  const [council, alert] = sent;
  assert.deepEqual(council.to, ["ceremonies@testham.example"]);
  assert.ok(!JSON.stringify(council).includes("owner@example.net"), "the council never sees the owner's address");
  assert.deepEqual(alert.to, ["owner@example.net"]);
  assert.ok(alert.subject.startsWith("New enquiry: Oak Room, Town Hall, "));
  for (const part of ["Council: Testham Council", "Room: Oak Room, Town Hall", `Reference: ${ref}`, "was sent to the council"]) {
    assert.ok(alert.text.includes(part), part);
  }
  assert.ok(!/couple@example|Sam|Alex/.test(JSON.stringify(alert)));
});

test("in test mode the alert says the council was not written to", async () => {
  Object.assign(env, { ALERT_TO: "owner@example.net", ENQUIRY_TEST_TO: "owner@example.net" });
  await ask();
  await Promise.all(later);
  assert.ok(sent[1].subject.startsWith("Test enquiry: "));
  assert.ok(sent[1].text.includes("the council did not receive this enquiry"));
});

test("a failed alert does not affect the couple, and a failed enquiry sends no alert", async () => {
  env.ALERT_TO = "owner@example.net";
  alertDown = true;
  assert.equal((await ask()).status, 200);
  await Promise.all(later);
  assert.equal(sent.length, 1);
  assert.equal(count(), 1);
  later = []; resendDown = true;
  assert.equal((await ask()).status, 500);
  assert.equal(later.length, 0);
});

test("bad input is refused and nothing is sent", async () => {
  const bad = [
    { email: "nonsense" }, { email: "a@b.com, c@d.com" }, { email: "a@b.com\nBcc: c@d.com" },
    { date: "2027-02-30" }, { date: inDays(-3) }, { date: inDays(900) }, { date: "soon" },
    { message: "Please sign in at council-login.example.com/pay today" }, { message: "See EVIL.com for the invoice" },
    { message: "See evil\u3002com for the invoice" }, { message: "Pay at evil.zip:80/x today" }, { message: "Open 192.0.2.7 to pay" },
    { message: "short" }, { message: "x".repeat(2001) }, { message: "Look at https://spam.example now" },
  ];
  for (const change of bad) assert.equal((await ask(change)).status, 400, JSON.stringify(change).slice(0, 60));
  assert.equal((await ask({}, { Origin: "https://elsewhere.example" })).status, 403);
  assert.equal((await ask({ website: "http://bot" })).status, 200); // spam trap: silently dropped
  assert.equal(sent.length, 0);
  assert.equal(count(), 0);
});

test("floods are stopped", async () => {
  for (let i = 0; i < 5; i++) assert.equal((await ask()).status, 200);
  assert.equal((await ask()).status, 429, "one council's daily limit");
  const add = sqlite.prepare("INSERT INTO enquiries VALUES (?, 'other', 'r', '2027-06-12', ?)");
  sqlite.exec("DELETE FROM enquiries");
  for (let i = 0; i < 25; i++) add.run(`x${i}`, Date.now());
  assert.equal((await ask()).status, 429, "everyone's daily limit");
  sqlite.exec("UPDATE enquiries SET sent_at = sent_at - 90000000");
  assert.equal((await ask()).status, 200, "yesterday's messages no longer count");
  env.LIMITER = { limit: async () => ({ success: false }) };
  assert.equal((await ask()).status, 429);
  assert.equal(sent.length, 6);
});

test("messages that arrive together cannot pass the limits", async () => {
  const replies = await Promise.all(Array.from({ length: 20 }, () => ask()));
  assert.equal(replies.filter((reply) => reply.status === 200).length, 5);
  assert.equal(replies.filter((reply) => reply.status === 429).length, 15);
  assert.equal(sent.length, 5);
  assert.equal(count(), 5);
});

test("a body that is too big is refused, whatever its headers say", async () => {
  assert.equal((await ask({ pad: "x".repeat(20000) })).status, 413);
  assert.equal((await ask({ pad: "x".repeat(20000) }, { "Content-Length": "10" })).status, 413);
  assert.equal((await ask({ message: "\u{1F492}".repeat(1000) })).status, 200, "the longest message still fits");
  assert.equal(sent.length, 1);
});

test("ordinary messages are not mistaken for web addresses", async () => {
  for (const message of [
    "Is it free?Thanks.We are 20 guests", "At 10.30am/11.00am on 12.06.2027, please", "10 a.m./p.m. in St.Mary and/or the garden",
    "Please write to sam.lee@example.com too",
  ]) assert.equal((await ask({ message })).status, 200, message);
});

test("the couple's words follow a short label", async () => {
  await ask({ message: "Is the room free that day?" });
  assert.ok(sent[0].text.includes("\n\nTheir message:\n\nIs the room free that day?\n\n"));
});

test("a failed send says so and can be tried again", async () => {
  resendDown = true;
  assert.equal((await ask()).status, 500);
  assert.equal(count(), 0);
  resendDown = false;
  assert.equal((await ask()).status, 200);
});

test("the leads report counts messages per council", async () => {
  await ask();
  await ask({ date: inDays(201) });
  const leads = sqlite.prepare(read("leads.sql")).get();
  assert.equal(leads.council, "testham");
  assert.equal(leads.enquiries, 2);
});

test("robots are stopped: no email, and nothing counted", async () => {
  for (const check of [undefined, "", null, ["pass"], "x".repeat(3000)]) {
    assert.equal((await ask({ check })).status, 403);
  }
  assert.equal(checked.length, 0, "nonsense is refused without asking Cloudflare");
  const good = verdict;
  for (const wrong of [{ success: false }, { action: "other" }, { hostname: "elsewhere.example" }]) {
    verdict = { ...good, ...wrong };
    assert.equal((await ask()).status, 403, JSON.stringify(wrong));
  }
  verdict = null; // Cloudflare's check is down: closed, not open
  assert.equal((await ask()).status, 500);
  assert.equal(sent.length, 0);
  assert.equal(count(), 0);
  verdict = good;
  assert.equal((await ask()).status, 200);
  assert.deepEqual(checked.at(-1), { secret: "secret", response: "pass" });
});

test("without a key or its limiter the Worker refuses politely", async () => {
  for (const key of ["RESEND_API_KEY", "TURNSTILE_SECRET_KEY", "LIMITER"]) {
    const { [key]: value } = env;
    delete env[key];
    assert.equal((await ask()).status, 503);
    env[key] = value;
  }
  assert.equal(sent.length, 0);
});
