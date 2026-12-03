CREATE TABLE icloud_accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL UNIQUE REFERENCES users (id) ON DELETE CASCADE,
  apple_id text NOT NULL,
  auth_state text NOT NULL DEFAULT 'signed-out' CHECK (auth_state IN ('signed-out', 'needs-code', 'signed-in')),
  status text NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'queued', 'running', 'failed')),
  status_message text NOT NULL DEFAULT '',
  run_mode text,
  files_total integer NOT NULL DEFAULT 0,
  files_done integer NOT NULL DEFAULT 0,
  full_download_done boolean NOT NULL DEFAULT false,
  full_download_resume_before timestamptz,
  synced_through timestamptz,
  last_sync_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE phones
  ADD COLUMN newest_file_path text,
  ADD COLUMN newest_file_at timestamptz,
  ADD COLUMN gap_since timestamptz;
