-- One row per message sent to a council. Nothing here says who sent it.
CREATE TABLE enquiries (
  ref          TEXT PRIMARY KEY,  -- the reference the council and couple see
  council_id   TEXT NOT NULL,
  room_id      TEXT NOT NULL,
  wedding_date TEXT NOT NULL,
  sent_at      INTEGER NOT NULL   -- milliseconds since 1970
);
CREATE INDEX enquiries_sent ON enquiries (sent_at);
