// Run with `node --test inbox/worker.test.js`. A recorder stands in for Resend: nothing is sent.
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import worker from "./worker.js";

// The secret, message and signature of the example in Svix's and Resend's documentation.
const SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw";
const EXAMPLE = {
  body: '{"test": 2432232314}',
  headers: {
    "svix-id": "msg_p5jXN8AQM9LWM0D4loKWxJek",
    "svix-timestamp": "1614265330",
    "svix-signature": "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=",
  },
};

let env, email, calls, readStatus, sendStatus, listed;
const real = { fetch: globalThis.fetch, error: console.error, now: Date.now };

beforeEach(() => {
  env = { RESEND_API_KEY: "key", WEBHOOK_SECRET: SECRET, COPY_TO: "owner@example.net", MAIL_DOMAIN: "weddingroomfinder.co.uk" };
  email = { from: "Registrars <ceremonies@testham.example>", subject: "Our Oak Room", text: "Please change the picture.", html: null, attachments: [] };
  calls = []; readStatus = 200; sendStatus = 200; listed = () => Response.json({ data: [] });
  console.error = () => {};
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, ...init, body: init.body && JSON.parse(init.body) });
    if (url === "https://api.resend.com/emails?limit=100") return listed();
    return init.method === "POST" ? new Response("{}", { status: sendStatus }) : Response.json(email, { status: readStatus });
  };
});
afterEach(() => { globalThis.fetch = real.fetch; console.error = real.error; Date.now = real.now; });

const EVENT = { type: "inbox.email.received", data: { inbox_id: "in", thread_id: "th", email_id: "em", thread: { folder: "inbox" } } };
const post = (body, headers) =>
  worker.fetch(new Request("https://weddingroomfinder.co.uk/api/inbox", { method: "POST", headers, body }), env);
const notify = (event = EVENT, { age = 0, secret = SECRET } = {}) => {
  const body = JSON.stringify(event);
  const time = String(Math.floor(Date.now() / 1000) - age);
  const value = createHmac("sha256", Buffer.from(secret.slice(6), "base64")).update(`msg_1.${time}.${body}`).digest("base64");
  return post(body, { "svix-id": "msg_1", "svix-timestamp": time, "svix-signature": `v1,AAAA v1,${value}` });
};
const copies = () => calls.filter((call) => call.method === "POST").map((call) => call.body);

test("an email to the site is copied to the owner, however it got there", async () => {
  email.attachments = [{ filename: "oak-room.jpg" }];
  assert.equal((await notify()).status, 200);
  assert.equal(calls[0].url, "https://api.resend.com/inboxes/in/threads/th/emails/em");
  const [copy] = copies();
  assert.deepEqual(copy.to, ["owner@example.net"]);
  assert.ok(copy.from.endsWith("<enquiries@weddingroomfinder.co.uk>"));
  assert.equal(copy.subject, "Copy: Our Oak Room");
  for (const part of ["ceremonies@testham.example", "Please change the picture.", "oak-room.jpg", "https://resend.com/inboxes"]) {
    assert.ok(copy.text.includes(part), part);
  }
  assert.equal(copy.html, undefined);
  assert.equal(calls.at(-1).headers["Idempotency-Key"], "inbox-copy-em");
});

test("a flood of email cannot use up the day's sending", async () => {
  const from = "WeddingRoomFinder inbox <enquiries@weddingroomfinder.co.uk>";
  const at = (days) => new Date(Date.now() - days * 86400000).toISOString().slice(0, 10) + " 00:00:01.123456+00";
  const list = (n, extra = []) => () => Response.json({ data: [...Array.from({ length: n }, () => ({ from, created_at: at(0) })), ...extra] });
  // Yesterday's copies and the enquiry form's emails do not count.
  listed = list(19, [{ from, created_at: at(1) }, { from: from.replace(" inbox", ""), created_at: at(0) }]);
  await notify();
  assert.equal(copies().at(-1).subject, "Copy: Our Oak Room");
  listed = list(20);
  await notify();
  assert.equal(copies().at(-1).subject, "No more copies today");
  assert.ok(!JSON.stringify(copies().at(-1)).includes("Oak Room"));
  listed = list(21);
  assert.equal((await notify()).status, 200);
  assert.equal(copies().length, 2, "said once, then silent");
});

test("when copies cannot be counted, the email is still copied", async () => {
  for (const broken of [() => new Response("{}", { status: 500 }), () => new Response("oops"), () => Response.json({})]) {
    listed = broken;
    calls = [];
    assert.equal((await notify()).status, 200);
    assert.equal(copies().length, 1);
  }
});

test("a notice that is too big is refused before anything is read", async () => {
  assert.equal((await post("x".repeat(1000001), {})).status, 413);
  assert.equal(calls.length, 0);
});

test("the signature check agrees with the documented example", async () => {
  Date.now = () => 1614265330000;
  assert.equal((await post(EXAMPLE.body, EXAMPLE.headers)).status, 200);
  assert.equal((await post(EXAMPLE.body.replace("4", "5"), EXAMPLE.headers)).status, 401);
});

test("fake, old and unsigned notices are refused before anything is read", async () => {
  assert.equal((await notify(EVENT, { secret: "whsec_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" })).status, 401);
  assert.equal((await notify(EVENT, { age: 600 })).status, 401);
  assert.equal((await notify(EVENT, { age: -600 })).status, 401);
  assert.equal((await post(JSON.stringify(EVENT), {})).status, 401);
  assert.equal((await post("{}", { ...EXAMPLE.headers, "svix-timestamp": String(Math.floor(Date.now() / 1000)), "svix-signature": "v1,%%%" })).status, 401);
  assert.equal(calls.length, 0);
});

test("spam, other events, deleted emails and the owner's own are not copied", async () => {
  assert.equal((await notify({ ...EVENT, type: "inbox.email.sent" })).status, 200);
  assert.equal((await notify({ ...EVENT, data: { ...EVENT.data, thread: { folder: "spam" } } })).status, 200);
  for (const from of ["Me <Owner@example.net>", "owner@example.net"]) {
    email.from = from;
    assert.equal((await notify()).status, 200);
  }
  readStatus = 404;
  assert.equal((await notify()).status, 200);
  assert.equal(copies().length, 0);
});

test("an email with only a web version is copied as plain words", async () => {
  Object.assign(email, { text: null, subject: null, html: "<style>p{}</style><p>Hello &amp; thanks</p><p>The fee is <b>£60</b><img src=x></p>" });
  await notify();
  assert.ok(copies()[0].text.endsWith("----\n\nHello & thanks\nThe fee is £60"));
  assert.equal(copies()[0].subject, "Copy: (no subject)");
});

test("a failure is reported, so Resend tries again", async () => {
  readStatus = 500;
  assert.equal((await notify()).status, 500);
  readStatus = 200; sendStatus = 429;
  assert.equal((await notify()).status, 500);
  for (const name of ["RESEND_API_KEY", "WEBHOOK_SECRET", "COPY_TO"]) {
    const { [name]: value } = env;
    delete env[name];
    assert.equal((await notify()).status, 503);
    env[name] = value;
  }
});
