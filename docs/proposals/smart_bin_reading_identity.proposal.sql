-- PROPOSAL, NOT A MIGRATION.  It has no number, it is not in supabase/migrations, and nothing applies it automatically.
-- Whoever integrates it picks the next free migration number at that time (010 is reserved for the fleet branch's dispatch contract; 011 is the
-- bin follow-up hold). It is purely ADDITIVE: one nullable column and one partial unique index; no existing column, row, policy or index changes.
--
-- Why: a reading whose device clock was never set (or was far off) has measured_at = NULL, so the (bin_id, measured_at) index of migration 008
-- cannot recognise a retry, and a lost response stores the same reading twice. The firmware now sends `reading_id` ("<boot nonce>-<number>"),
-- identical on every retry of one reading. With this column the database itself refuses the second copy, whichever backend worker it reaches.
--
-- Order of use:   1. apply this file   2. THEN set BIN_READING_ID_STORAGE=true on the backend.
-- (With the flag off, which is the default, the backend accepts and ignores reading_id, so nothing depends on this being applied.)
-- Rollback: drop index public.smart_bin_readings_dedupe_device_id; alter table public.smart_bin_readings drop column device_reading_id;
--
-- Note for a large production table: `create unique index concurrently` avoids a write lock but cannot run inside a transaction block; the plain
-- statement below is fine for this project's table sizes and can be wrapped in a migration transaction.

alter table public.smart_bin_readings
  add column if not exists device_reading_id text
  check (device_reading_id is null or device_reading_id ~ '^[A-Za-z0-9._-]{1,40}$');

-- Scoped by bin, so two bins that both print "9f3a51c2-1" never collide, and rows without an id (every older client) are not constrained at all.
create unique index if not exists smart_bin_readings_dedupe_device_id
  on public.smart_bin_readings (bin_id, device_reading_id)
  where device_reading_id is not null;
