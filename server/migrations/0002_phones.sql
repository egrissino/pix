CREATE TABLE phones (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  udid text NOT NULL UNIQUE,
  name text NOT NULL DEFAULT '',
  model text NOT NULL DEFAULT '',
  os_version text NOT NULL DEFAULT '',
  auto_backup boolean NOT NULL DEFAULT true,
  status text NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'queued', 'running', 'failed')),
  status_message text NOT NULL DEFAULT '',
  files_total integer NOT NULL DEFAULT 0,
  files_done integer NOT NULL DEFAULT 0,
  bytes_total bigint NOT NULL DEFAULT 0,
  bytes_done bigint NOT NULL DEFAULT 0,
  last_backup_at timestamptz,
  last_backup_via text,
  last_seen_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX phones_owner_id_idx ON phones (owner_id);

CREATE TABLE phone_files (
  phone_id uuid NOT NULL REFERENCES phones (id) ON DELETE CASCADE,
  path text NOT NULL,
  size bigint NOT NULL,
  asset_id uuid REFERENCES assets (id) ON DELETE SET NULL,
  copied_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (phone_id, path)
);
