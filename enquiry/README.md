# Ask the council: setup

A couple picks a date on a room page and sends a message. This Worker emails
it to the council from the site's own address, with the couple's address as the
reply address, and counts the enquiries each council receives. It stores
nothing about the couple. Until it is set up, leave the form switched off: the
calendar then links to the council's own page.

Run these from the `enquiry/` folder (`npx wrangler@4.176.0 login` first).

1. **Resend**: create a free account, add the domain `weddingroomfinder.co.uk`,
   and add the DNS records it shows for *sending* in Cloudflare. Receiving stays off.
2. **Database**: `npx wrangler@4.176.0 d1 create weddingroomfinder-enquiries`,
   copy the `database_id` it prints into `wrangler.jsonc`, then
   `npx wrangler@4.176.0 d1 migrations apply weddingroomfinder-enquiries --remote`.
3. **Robot check**: in Cloudflare, open Turnstile and add a widget named
   "Ask the council" for the hostname `weddingroomfinder.co.uk`, mode *Managed*.
   Save its *site key* (public) as the GitHub repository variable
   `TURNSTILE_SITE_KEY`; its *secret key* is used in step 5.
4. **Publish**: `npx wrangler@4.176.0 deploy`.
5. **Secrets**, typed when asked and never saved in a file:
   - `npx wrangler@4.176.0 secret put RESEND_API_KEY`
   - `npx wrangler@4.176.0 secret put TURNSTILE_SECRET_KEY`
   - `npx wrangler@4.176.0 secret put ENQUIRY_TEST_TO` (your own address: while
     it is set, every message goes there and none to a council)
6. **Switch the form on**: set the GitHub repository variable `ENQUIRY_FORM`
   to `true` and run the CI workflow. Send yourself a message and check that Reply goes to the address you typed in the form.
7. **Go live**: `npx wrangler@4.176.0 secret delete ENQUIRY_TEST_TO`.

To switch the form off, set `ENQUIRY_FORM` to `false` and run the CI workflow.

**Leads per council**:
`npx wrangler@4.176.0 d1 execute weddingroomfinder-enquiries --remote --file leads.sql`

**Tests**: `node --test enquiry/worker.test.js` from the repository root (Node 24).
