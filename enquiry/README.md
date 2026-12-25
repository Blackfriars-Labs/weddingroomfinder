# Ask the council: setup

A couple picks a date on a room page and sends a message. This Worker emails
it to the council from the site's own address, with the couple's address as a
link to click, counts the enquiries each council receives, and alerts the owner
to each one (council, room, date and reference, nothing about the couple). It stores
nothing about the couple. Until it is set up, leave the form switched off: the
calendar then links to the council's own page.

Run these from the `enquiry/` folder (`npx wrangler@4.176.0 login` first).

1. **Resend**: create a free account, add the domain `weddingroomfinder.co.uk`,
   and let it add its DNS records in Cloudflare. Switch on *receiving* too: its
   MX record has the name `@`.
2. **The site's own address**: in Resend, open Inboxes and create `enquiries`,
   with the display name WeddingRoomFinder. Councils' replies and requests arrive
   there, and are read and answered there. Test it from another account before going on.
3. **Database**: `npx wrangler@4.176.0 d1 create weddingroomfinder-enquiries`,
   copy the `database_id` it prints into `wrangler.jsonc`, then
   `npx wrangler@4.176.0 d1 migrations apply weddingroomfinder-enquiries --remote`.
4. **Robot check**: in Cloudflare, open Turnstile and add a widget named
   "Ask the council" for the hostname `weddingroomfinder.co.uk`, mode *Managed*.
   Save its *site key* (public) as the GitHub repository variable
   `TURNSTILE_SITE_KEY`; its *secret key* is used in step 6.
5. **Publish**: `npx wrangler@4.176.0 deploy`.
6. **Secrets**, typed when asked and never saved in a file:
   - `npx wrangler@4.176.0 secret put RESEND_API_KEY`
   - `npx wrangler@4.176.0 secret put TURNSTILE_SECRET_KEY`
   - `npx wrangler@4.176.0 secret put ALERT_TO` (the owner's address, which gets
     the alerts; without it none are sent. Never write it in this public repository)
   - `npx wrangler@4.176.0 secret put ENQUIRY_TEST_TO` (your own address: while
     it is set, every message goes there and none to a council)
7. **Switch the form on**: set the GitHub repository variable `ENQUIRY_FORM`
   to `true` and run the CI workflow. Send yourself a message and check that the
   couple's address opens a new email to them, that Reply goes to the site's address,
   and that a "Test enquiry" alert arrives too.
8. **Go live**: `npx wrangler@4.176.0 secret delete ENQUIRY_TEST_TO`.

**Mail from councils**: if a council replies with an answer meant for the
couple, forward it to them and delete it. Before changing or removing a room,
check that the request comes from the council's own email domain.

To switch the form off, set `ENQUIRY_FORM` to `false` and run the CI workflow.

**Leads per council**:
`npx wrangler@4.176.0 d1 execute weddingroomfinder-enquiries --remote --file leads.sql`

**Tests**: `node --test enquiry/worker.test.js` from the repository root (Node 24).
