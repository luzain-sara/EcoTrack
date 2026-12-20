-- =====================================================================
-- Member 3 - dispatch error handling (M3-R1) and cancellation sync (M3-R3)
--
-- ADDITIVE ONLY. Adds five columns to public.complaints and nothing else.
-- It does not edit migration 001, does not touch any other module's tables, and can be run
-- more than once. Apply AFTER 001 (it needs public.complaints). It is independent of Member 2's
-- 002-004, which is why it is numbered 005: no filename collision when the branches merge.
--
-- NOT YET APPLIED to the shared Supabase project: that needs the team's agreement (see
-- docs/INTEGRATION_GUIDE.md). Until it is applied, the new dispatch code paths that write these
-- columns will answer 5xx on that project; everything else is unaffected.
--
-- Why each column exists (every one is something a retry or a late callback needs to read back
-- after a restart; none can be rebuilt from the audit log reliably):
--   dispatch_meta            what we know about the recommendation we are holding:
--                            {"outcome": "RECOMMENDED"|"NO_TRUCK_AVAILABLE"|"UNAVAILABLE",
--                             "recommendation_version": int|null, "recommended_at": iso,
--                             "message": text, "rejected": [{"truck_id", "reasons": [{"code","message"}]}]}
--   dispatch_cancel_status   NULL = no cancellation under way
--                            PENDING   = we told Member 2 to cancel and have not yet seen a 2xx
--                            CONFIRMED = Member 2 acknowledged the cancel (replays included)
--   dispatch_cancel_attempts how many times we tried
--   dispatch_cancel_error    last failure CODE only (never upstream text, never a secret)
--   dispatch_cancelled_at    when Member 2 confirmed
-- =====================================================================

alter table public.complaints
  add column if not exists dispatch_meta            jsonb,
  add column if not exists dispatch_cancel_status   text,
  add column if not exists dispatch_cancel_attempts integer not null default 0,
  add column if not exists dispatch_cancel_error    text,
  add column if not exists dispatch_cancelled_at    timestamptz;

alter table public.complaints drop constraint if exists complaints_dispatch_cancel_status_check;
alter table public.complaints add constraint complaints_dispatch_cancel_status_check
  check (dispatch_cancel_status is null or dispatch_cancel_status in ('PENDING', 'CONFIRMED'));

alter table public.complaints drop constraint if exists complaints_dispatch_cancel_needs_request_check;
alter table public.complaints add constraint complaints_dispatch_cancel_needs_request_check
  check (dispatch_cancel_status is null or dispatch_request_id is not null);

alter table public.complaints drop constraint if exists complaints_dispatch_cancel_confirmed_check;
alter table public.complaints add constraint complaints_dispatch_cancel_confirmed_check
  check (dispatch_cancel_status is distinct from 'CONFIRMED' or dispatch_cancelled_at is not null);

alter table public.complaints drop constraint if exists complaints_dispatch_cancel_attempts_check;
alter table public.complaints add constraint complaints_dispatch_cancel_attempts_check
  check (dispatch_cancel_attempts >= 0);

alter table public.complaints drop constraint if exists complaints_dispatch_cancel_error_check;
alter table public.complaints add constraint complaints_dispatch_cancel_error_check
  check (dispatch_cancel_error is null or dispatch_cancel_error ~ '^[A-Z][A-Z0-9_]{1,59}$');

-- the reconciliation work-list: cancellations we started and could not confirm
create index if not exists complaints_dispatch_cancel_pending_idx
  on public.complaints (updated_at) where dispatch_cancel_status = 'PENDING';

-- Same access model as the rest of the table (001): only the backend's service-role key reads or
-- writes complaints; browsers have no grant, and RLS stays enabled as the second lock. Column
-- additions inherit the table's grants, so nothing is granted here on purpose.

notify pgrst, 'reload schema';
