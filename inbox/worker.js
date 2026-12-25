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

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== "/api/inbox") return answer(404, "Not found");
    if (request.method !== "POST") return answer(405, "Not allowed");
    // Resend tries again later, so nothing is lost while a setting is missing.
    if (!env.RESEND_API_KEY || !env.WEBHOOK_SECRET || !env.COPY_TO) return answer(503, "Not set up");
    const body = await request.text();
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

  const subject = email.subject || "(no subject)";
  const files = (email.attachments || []).map((file) => file.filename || "unnamed file");
  const sent = await fetch(`${RESEND}/emails`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.RESEND_API_KEY}`,
      "Content-Type": "application/json",
      // The same notice delivered twice still sends one copy.
      "Idempotency-Key": `inbox-copy-${email_id}`,
    },
    body: JSON.stringify({
      from: `WeddingRoomFinder inbox <enquiries@${env.MAIL_DOMAIN}>`,
      to: [owner],
      subject: `Copy: ${subject}`,
      headers: { "Auto-Submitted": "auto-generated" },
      // Plain text only: no tracking pictures and no disguised links.
      text: [
        `From: ${email.from}\nSubject: ${subject}` + (files.length ? `\nFiles: ${files.join(", ")} (open them in Resend)` : ""),
        "To answer, open https://resend.com/inboxes. Do not press Reply here: it would not reach them.",
        "----",
        textOf(email).slice(0, MAX_TEXT) || "(no text)",
      ].join("\n\n"),
    }),
  });
  if (!sent.ok) throw new Error(`Resend, sending: ${sent.status}`);
  return answer(200, "Copied");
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
