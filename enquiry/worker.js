/*
 * "Ask the council if this date is free": the site's only server code.
 *
 *   POST /api/enquiry   a couple's message -> an email to the council,
 *                       and an alert to the owner that says nothing about the couple
 *
 * The email comes from this site's own address, so the council sees who sent
 * the couple. Reply goes to the site; the couple's address is a link in the
 * email, for the council to write to them. Nothing personal is stored: the database counts which council and room was asked about, for
 * which date, and when. Never add an email address, name or message to it.
 */

const DAY = 86400000;
// Resend's free plan allows 100 emails a day; each enquiry uses two, with the owner's alert.
const MAX_PER_DAY = 25;
const MAX_PER_COUNCIL = 5;
const MAX_BYTES = 10000;
// Web addresses, with or without "https://": many mail programs make a link of a bare "name.com/pay".
const LINK = new RegExp(
  [
    "https?:|www\\.",
    "[\\p{L}\\d-]\\.(?:com|net|org|info|biz|uk|co|eu|io|app|xyz|ru|cn|top|shop|online|site|link|click)(?![\\p{L}\\d-])",
    "[\\p{L}\\d-]\\.\\p{L}[\\p{L}\\d-]+(?::\\d+)?/\\S", // any other ending, followed by a path
    "\\b\\d{1,3}(?:\\.\\d{1,3}){3}\\b",
  ].join("|"),
  "iu"
);
const FAILED = "Sorry, your message could not be sent. Please try again in a few minutes.";

export default {
  async fetch(request, env, ctx) {
    if (new URL(request.url).pathname !== "/api/enquiry") return json(404, { error: "Not found" });
    if (request.method !== "POST") return json(405, { error: "Not allowed" });
    // Without its robot check or its limiter the form stays shut, rather than open to bots.
    if (!env.RESEND_API_KEY || !env.TURNSTILE_SECRET_KEY || !env.LIMITER) return json(503, { error: FAILED });
    try {
      return await enquire(request, env, ctx);
    } catch (error) {
      console.error(error.message);
      return json(500, { error: FAILED });
    }
  },
};

function json(status, body) {
  return Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

async function enquire(request, env, ctx) {
  if (request.headers.get("Origin") !== env.SITE_URL) return json(403, { error: FAILED });
  const { success } = await env.LIMITER.limit({ key: request.headers.get("CF-Connecting-IP") || "" });
  if (!success) return json(429, { error: "Please wait a minute before sending another message." });
  const body = await readUpTo(request, MAX_BYTES);
  if (body === null) return json(413, { error: FAILED });
  const input = parseJson(body);
  if (!input || typeof input !== "object") return json(400, { error: FAILED });
  // The spam trap: a person never fills this field. Say all is well, send nothing.
  if (input.website) return json(200, { ok: true });

  const email = String(input.email || "").trim();
  const message = String(input.message || "").replace(/\r\n?/g, "\n").trim();
  const date = parseDate(input.date);
  if (email.length > 200 || !/^[^\s@<>",;:]+@[^\s@<>",;:]+\.[^\s@<>",;:.]{2,}$/.test(email)) {
    return json(400, { error: "Please check your email address." });
  }
  const now = Date.now();
  if (!date || date.getTime() < now - DAY || date.getTime() > now + 2 * 366 * DAY) {
    return json(400, { error: "Please pick a date in the next two years." });
  }
  if (message.length < 10 || message.length > 2000) {
    return json(400, { error: "Please write a message of up to 2,000 characters." });
  }
  if (hasLink(message)) return json(400, { error: "Please remove any web addresses from your message." });

  const rooms = await directory(env);
  const room = typeof input.room === "string" && Object.hasOwn(rooms, input.room) ? rooms[input.room] : null;
  if (!room) return json(400, { error: "Sorry, this room cannot be asked about here. Please contact the council." });

  if (!(await isPerson(env, input.check))) {
    return json(403, { error: "We could not check that you are not a robot. Please try again." });
  }

  // Checked and counted in one statement, before sending: messages that arrive
  // together cannot all see the same free place.
  const ref = reference();
  const counted = await env.DB.prepare(
    `INSERT INTO enquiries (ref, council_id, room_id, wedding_date, sent_at)
     SELECT ?1, ?2, ?3, ?4, ?5
     WHERE (SELECT COUNT(*) FROM enquiries WHERE sent_at > ?6) < ?7
       AND (SELECT COUNT(*) FROM enquiries WHERE sent_at > ?6 AND council_id = ?2) < ?8
     RETURNING ref`
  ).bind(ref, room.council_id, input.room, input.date, now, now - DAY, MAX_PER_DAY, MAX_PER_COUNCIL).first();
  if (!counted) {
    return json(429, { error: "Too many messages have been sent today. Please try again tomorrow, or contact the council directly." });
  }

  const day = date.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
  const ours = `enquiries@${env.MAIL_DOMAIN}`;
  const subject = `WeddingRoomFinder enquiry: ${room.place}, ${day} (ref ${ref})`;
  const paragraphs = [
    `A couple found this room on WeddingRoomFinder (${env.SITE_URL}) and is asking about a date.`,
    `To answer the couple, click their email address: ${email}\nPlease do not press Reply: that would write to WeddingRoomFinder, not to the couple.`,
    `Room: ${room.place}\nDate: ${day}\nReference: ${ref}`,
    "Their message, written by a member of the public (WeddingRoomFinder has not checked who they are or what they say):",
    message,
    "----",
    `WeddingRoomFinder is a free, independent site that compares council ceremony rooms.\nThis room's page: ${env.SITE_URL}/rooms/${input.room}/`,
    `Would you like this room's information corrected, its pictures changed, or the room taken off the website? Write to us at ${ours}, or press Reply.`,
  ];
  try {
    await sendEmail(env, {
      // No reply_to: Reply goes to this address, the site's own inbox.
      from: `WeddingRoomFinder <${ours}>`,
      // While testing, ENQUIRY_TEST_TO receives every message instead of the council.
      to: [env.ENQUIRY_TEST_TO || room.email],
      subject,
      text: paragraphs.join("\n\n"),
      html: asHtml(paragraphs, email, `Re: ${subject}`),
    }, `enquiry-${ref}`);
  } catch (error) {
    // Not sent, so not a lead: the couple can try again.
    await env.DB.prepare(`DELETE FROM enquiries WHERE ref = ?`).bind(ref).run();
    throw error;
  }
  // After the answer to the couple: a slow or failed alert must not affect them.
  if (env.ALERT_TO) ctx.waitUntil(alertOwner(env, room, day, ref));
  return json(200, { ok: true, ref });
}

/** Tells the owner that an enquiry was sent. Never add the couple's address or words. */
async function alertOwner(env, room, day, ref) {
  const testing = Boolean(env.ENQUIRY_TEST_TO);
  try {
    await sendEmail(env, {
      from: `WeddingRoomFinder alerts <enquiries@${env.MAIL_DOMAIN}>`,
      to: [env.ALERT_TO.trim()],
      subject: `${testing ? "Test" : "New"} enquiry: ${room.place}, ${day}`,
      headers: { "Auto-Submitted": "auto-generated" },
      text: [
        `Council: ${room.council}\nRoom: ${room.place}\nWedding date: ${day}\nReference: ${ref}`,
        testing ? "Test mode is on: the council did not receive this enquiry." : "The enquiry was sent to the council.",
        "To see it, open https://resend.com/emails and look for the reference in the subject.",
      ].join("\n\n"),
    }, `enquiry-alert-${ref}`);
  } catch (error) {
    console.error(`Alert: ${error.message}`);
  }
}

/** Asks Cloudflare Turnstile whether the page's one-time pass is real and was made on this form. */
async function isPerson(env, pass) {
  if (typeof pass !== "string" || !pass || pass.length > 2048) return false;
  const response = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secret: env.TURNSTILE_SECRET_KEY, response: pass }),
  });
  // Cloudflare answers 400 for some bad passes, with the same JSON body.
  if (response.status >= 500) throw new Error(`Turnstile: ${response.status}`);
  const result = await response.json();
  return result.success === true && result.action === "enquiry" && result.hostname === new URL(env.SITE_URL).hostname;
}

/** The same email with the couple's address as a link, which some mail programs do not make themselves. */
function asHtml(paragraphs, email, subject) {
  const safe = (text) => text.replace(/[&<>"']/g, (sign) => `&#${sign.charCodeAt(0)};`);
  const link = `<a href="mailto:${safe(encodeURIComponent(email).replace("%40", "@"))}?subject=${safe(encodeURIComponent(subject))}">${safe(email)}</a>`;
  return paragraphs
    .map((text) => `<p>${safe(text).split(safe(email)).join(link).replace(/\n/g, "<br>")}</p>`)
    .join("\n");
}

async function directory(env) {
  const response = await env.SITE.fetch(`${env.SITE_URL}/enquiry-rooms.json`);
  if (!response.ok) throw new Error(`room directory: ${response.status}`);
  return response.json();
}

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

function parseJson(text) {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

/** Email addresses are allowed; look-alike full stops and letters are not a way round. */
function hasLink(message) {
  const plain = message.normalize("NFKC").replaceAll("\u3002", ".");
  return LINK.test(plain.replace(/[\w.+'-]+@[\w.-]+/g, ""));
}

function parseDate(text) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(text))) return null;
  const date = new Date(`${text}T00:00:00Z`);
  // 2027-02-30 is not a date: JavaScript refuses it or rolls it over.
  return !isNaN(date) && date.toISOString().startsWith(text) ? date : null;
}

function reference() {
  // 32 letters and digits, without the look-alikes I, L, O and U.
  const letters = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
  return Array.from(crypto.getRandomValues(new Uint8Array(8)), (byte) => letters[byte % 32]).join("");
}

async function sendEmail(env, email, idempotencyKey) {
  const response = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.RESEND_API_KEY}`,
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(email),
  });
  // Only the status is reported: the answer could repeat a couple's address.
  if (!response.ok) throw new Error(`Resend: ${response.status}`);
}
