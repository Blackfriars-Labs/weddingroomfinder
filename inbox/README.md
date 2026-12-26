# Copies of incoming email

Every email that reaches `enquiries@weddingroomfinder.co.uk`, as a reply or
written directly, stays in the site's Resend inbox and is copied to the owner.
Answer in Resend: pressing Reply on a copy writes to the site, not to the sender.
Emails in the inbox's spam folder are not copied.

The CI workflow publishes this Worker on every push to `main`. Set it up once:

1. **Key**: in Resend, API Keys, create "Inbox copies" with *Full access*
   (reading the inbox needs it). Use it nowhere else.
2. **Notice**: in Resend, Webhooks, add
   `https://weddingroomfinder.co.uk/api/inbox` for the event
   `inbox.email.received` only. Its page shows the signing secret (`whsec_...`).
3. **Secrets**: in Cloudflare, Workers & Pages > `weddingroomfinder-inbox` >
   Settings > Variables and Secrets, add three of type *Secret*:
   `RESEND_API_KEY`, `WEBHOOK_SECRET` and `COPY_TO` (the owner's address).
   Never write that address in this public repository.
4. **Test**: write to the address from an account that is not `COPY_TO`, whose
   own messages are never copied.

Each email uses two of Resend's 100 free emails a day: one in, one out. So that a
flood cannot stop the enquiry form, at most 20 are copied a day (UTC); you are told
once when that is reached, and the rest wait in the Resend inbox. To stop the
copies, disable the webhook in Resend.

**Tests**: `node --test inbox/worker.test.js` from the repository root.
