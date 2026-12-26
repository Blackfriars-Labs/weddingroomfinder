/*
 * Sends the owner a copy of each email that reaches the site's inbox.
 *
 *   POST /api/inbox   Resend says "an email arrived" -> a copy to COPY_TO
 *
 * The original stays in the Resend inbox, which is where to answer it. Nothing
 * is stored or logged here. Kept apart from the public form (../enquiry/),
 * because its key can read the inbox.
 */

const RESEND = "https://api.resend.com";
// A signed notice older or newer than this (in seconds) may be a replay.
const TOLERANCE = 300;
const MAX_TEXT = 50000;
const MAX_BYTES = 1000000;
// Copies share Resend's 100 emails a day with the enquiry form: a flood of
// incoming email must not use them all. The emails themselves stay in the inbox.
const MAX_COPIES = 20;

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== "/api/inbox") return answer(404, "Not found");
    if (request.method !== "POST") return answer(405, "Not allowed");
    // Resend tries again later, so nothing is lost while a setting is missing.
    if (!env.RESEND_API_KEY || !env.WEBHOOK_SECRET || !env.COPY_TO) return answer(503, "Not set up");
    const body = await readUpTo(request, MAX_BYTES);
    if (body === null) return answer(413, "Too large");
    if (!(await isFromResend(request.headers, body, env.WEBHOOK_SECRET))) return answer(401, "Bad signature");
    try {
      return await copy(JSON.parse(body), env);
    } catch (error) {
      console.error(error.message);
      return answer(500, "Failed"); // Resend tries again
    }
  },
};

const answer = (status, text) => new Response(text, { status, headers: { "Cache-Control": "no-store" } });

/** The body as text, or null once it passes `max` bytes: Content-Length can be missing or wrong. */
async function readUpTo(request, max) {
  const decoder = new TextDecoder();
  let text = "", size = 0;
  for await (const chunk of request.body ?? []) {
    size += chunk.byteLength;
    if (size > max) return null;
    text += decoder.decode(chunk, { stream: true });
  }
  return text + decoder.decode();
}

/** Checks the signature Resend puts on each notice (the Svix scheme, v1). */
async function isFromResend(headers, body, secret) {
  const id = headers.get("svix-id");
  const time = headers.get("svix-timestamp");
  const signatures = headers.get("svix-signature");
  if (!id || !signatures || !/^\d+$/.test(time || "")) return false;
  if (Math.abs(Date.now() / 1000 - Number(time)) > TOLERANCE) return false;
  try {
    const key = await crypto.subtle.importKey(
      "raw", bytes(secret.trim().replace(/^whsec_/, "")), { name: "HMAC", hash: "SHA-256" }, false, ["verify"]
    );
    const signed = new TextEncoder().encode(`${id}.${time}.${body}`);
    for (const signature of signatures.split(" ")) {
      const [version, value] = signature.split(",");
      if (version === "v1" && value && (await crypto.subtle.verify("HMAC", key, bytes(value), signed))) return true;
    }
  } catch {
    // Not base64: not a signature.
  }
  return false;
}

const bytes = (base64) => Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0));

async function copy(event, env) {
  const { inbox_id, thread_id, email_id, thread } = event.data || {};
  if (event.type !== "inbox.email.received") return answer(200, "Ignored");
  if (thread?.folder === "spam") return answer(200, "Spam");

  const path = ["inboxes", inbox_id, "threads", thread_id, "emails", email_id].map(encodeURIComponent).join("/");
  const found = await fetch(`${RESEND}/${path}`, { headers: { Authorization: `Bearer ${env.RESEND_API_KEY}` } });
  if (found.status === 404) return answer(200, "Deleted");
  if (!found.ok) throw new Error(`Resend, reading: ${found.status}`);
  const email = await found.json();

  // A reply or an automatic answer to a copy: copying it again could go round for ever.
  const owner = env.COPY_TO.trim();
  if (addressOf(email.from) === owner.toLowerCase()) return answer(200, "Own message");

  const copied = await copiesToday(env);
  if (copied > MAX_COPIES) return answer(200, "Daily limit");
  if (copied === MAX_COPIES) {
    // Said once: this notice counts too, so the next email stops at the line above.
    await send(env, `inbox-limit-${today()}`, {
      to: [owner],
      subject: "No more copies today",
      text: `${MAX_COPIES} emails were copied to you today, which is the daily limit. Later ones are not copied until midnight UTC. ` +
        "Every email is still in the inbox: https://resend.com/inboxes",
    });
    return answer(200, "Daily limit");
  }

  const subject = email.subject || "(no subject)";
  const files = (email.attachments || []).map((file) => file.filename || "unnamed file");
  await send(env, `inbox-copy-${email_id}`, {
    to: [owner],
    subject: `Copy: ${subject}`,
    // Plain text only: no tracking pictures and no disguised links.
    text: [
      `From: ${email.from}\nSubject: ${subject}` + (files.length ? `\nFiles: ${files.join(", ")} (open them in Resend)` : ""),
      "To answer, open https://resend.com/inboxes. Do not press Reply here: it would not reach them.",
      "----",
      textOf(email).slice(0, MAX_TEXT) || "(no text)",
    ].join("\n\n"),
  });
  return answer(200, "Copied");
}

/** The key makes a notice delivered twice send one email. */
async function send(env, idempotencyKey, email) {
  const sent = await fetch(`${RESEND}/emails`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.RESEND_API_KEY}`,
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify({ from: sender(env), headers: { "Auto-Submitted": "auto-generated" }, ...email }),
  });
  if (!sent.ok) throw new Error(`Resend, sending: ${sent.status}`);
}

const sender = (env) => `WeddingRoomFinder inbox <enquiries@${env.MAIL_DOMAIN}>`;
// Resend's day, for its quota and its dates, is the UTC one.
const today = () => new Date(Date.now()).toISOString().slice(0, 10);

/** How many emails this Worker sent today. Unknown counts as none: one copy too many beats a missed email. */
async function copiesToday(env) {
  try {
    const listed = await fetch(`${RESEND}/emails?limit=100`, { headers: { Authorization: `Bearer ${env.RESEND_API_KEY}` } });
    if (!listed.ok) throw new Error(`Resend, counting: ${listed.status}`);
    const { data } = await listed.json();
    return data.filter((one) => one.from === sender(env) && one.created_at.startsWith(today())).length;
  } catch (error) {
    console.error(error.message);
    return 0;
  }
}

const addressOf = (from) => (/<([^<>]+)>\s*$/.exec(from || "")?.[1] ?? from ?? "").trim().toLowerCase();

/** The words of an email; made from the web-style version when it has no plain one. */
function textOf(email) {
  if (email.text?.trim()) return email.text.trim();
  const signs = { amp: "&", lt: "<", gt: ">", quot: '"', nbsp: " ", "#39": "'" };
  return (email.html || "")
    .replace(/<(style|script|head)\b[\s\S]*?<\/\1>/gi, "")
    .replace(/<br\b[^>]*>|<\/(p|div|tr|li|h[1-6])>/gi, "\n")
    .replace(/<[^>]*>/g, "")
    .replace(/&(amp|lt|gt|quot|nbsp|#39);/g, (_, name) => signs[name])
    .replace(/[ \t]+/g, " ")
    .replace(/\s*\n\s*\n\s*/g, "\n\n")
    .trim();
}
