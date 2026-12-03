CREATE TABLE photoc_sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  asset_id uuid REFERENCES assets (id) ON DELETE SET NULL,
  file_name text NOT NULL,
  status text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'importing', 'done', 'failed', 'discarded')),
  status_message text NOT NULL DEFAULT '',
  imported_count integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_active_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX photoc_sessions_owner_id_idx ON photoc_sessions (owner_id);
CREATE INDEX photoc_sessions_running_idx ON photoc_sessions (last_active_at) WHERE status = 'running';
