CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL,
  name text NOT NULL DEFAULT '',
  password_hash text,
  is_admin boolean NOT NULL DEFAULT false,
  should_change_password boolean NOT NULL DEFAULT false,
  storage_label text,
  quota_size_bytes bigint,
  quota_usage_bytes bigint NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);
CREATE UNIQUE INDEX users_email_key ON users (lower(email));
CREATE UNIQUE INDEX users_storage_label_key ON users (storage_label) WHERE storage_label IS NOT NULL;

CREATE TABLE sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  token_hash bytea NOT NULL UNIQUE,
  device_type text NOT NULL DEFAULT '',
  device_os text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz
);
CREATE INDEX sessions_user_id_idx ON sessions (user_id);

CREATE TABLE api_keys (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name text NOT NULL,
  key_hash bytea NOT NULL UNIQUE,
  permissions text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX api_keys_user_id_idx ON api_keys (user_id);

CREATE TABLE system_metadata (
  key text PRIMARY KEY,
  value jsonb NOT NULL
);

CREATE TABLE libraries (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name text NOT NULL,
  import_paths text[] NOT NULL DEFAULT '{}',
  exclusion_patterns text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  refreshed_at timestamptz
);

CREATE TABLE assets (
  id uuid PRIMARY KEY,
  owner_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  type text NOT NULL CHECK (type IN ('IMAGE', 'VIDEO')),
  original_path text NOT NULL,
  original_file_name text NOT NULL,
  mime_type text NOT NULL,
  checksum bytea NOT NULL,
  file_size bigint NOT NULL,
  device_asset_id text NOT NULL DEFAULT '',
  device_id text NOT NULL DEFAULT '',
  file_created_at timestamptz NOT NULL,
  file_modified_at timestamptz NOT NULL,
  taken_at timestamptz NOT NULL,
  local_date_time timestamp NOT NULL,
  width integer,
  height integer,
  duration_ms integer,
  is_favorite boolean NOT NULL DEFAULT false,
  visibility text NOT NULL DEFAULT 'timeline' CHECK (visibility IN ('timeline', 'archive', 'hidden')),
  thumbnail_path text,
  preview_path text,
  encoded_video_path text,
  thumbhash bytea,
  metadata_extracted_at timestamptz,
  thumbnails_generated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz,
  video_processed_at timestamptz,
  library_id uuid REFERENCES libraries (id) ON DELETE CASCADE,
  is_offline boolean NOT NULL DEFAULT false,
  live_photo_video_id uuid REFERENCES assets (id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX assets_owner_checksum_key ON assets (owner_id, checksum) WHERE library_id IS NULL;
CREATE UNIQUE INDEX assets_library_path_key ON assets (library_id, original_path) WHERE library_id IS NOT NULL;
CREATE INDEX assets_timeline_idx ON assets (owner_id, visibility, local_date_time DESC) WHERE deleted_at IS NULL;
CREATE INDEX assets_trash_idx ON assets (owner_id, deleted_at) WHERE deleted_at IS NOT NULL;
CREATE INDEX assets_file_name_trgm_idx ON assets USING gin (original_file_name gin_trgm_ops);
CREATE INDEX assets_live_photo_video_id_idx ON assets (live_photo_video_id) WHERE live_photo_video_id IS NOT NULL;

CREATE TABLE asset_exif (
  asset_id uuid PRIMARY KEY REFERENCES assets (id) ON DELETE CASCADE,
  make text,
  model text,
  lens_model text,
  f_number real,
  exposure_time text,
  iso integer,
  focal_length real,
  latitude double precision,
  longitude double precision,
  orientation integer,
  description text NOT NULL DEFAULT '',
  time_zone text,
  date_time_original timestamptz,
  live_photo_cid text
);
CREATE INDEX asset_exif_description_trgm_idx ON asset_exif USING gin (description gin_trgm_ops);
CREATE INDEX asset_exif_make_model_idx ON asset_exif (make, model);
CREATE INDEX asset_exif_live_photo_cid_idx ON asset_exif (live_photo_cid) WHERE live_photo_cid IS NOT NULL;

CREATE TABLE smart_search (
  asset_id uuid PRIMARY KEY REFERENCES assets (id) ON DELETE CASCADE,
  embedding vector(512) NOT NULL
);
CREATE INDEX smart_search_embedding_idx ON smart_search USING hnsw (embedding vector_cosine_ops);

CREATE TABLE albums (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name text NOT NULL DEFAULT '',
  description text NOT NULL DEFAULT '',
  thumbnail_asset_id uuid REFERENCES assets (id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX albums_owner_id_idx ON albums (owner_id);

CREATE TABLE album_assets (
  album_id uuid NOT NULL REFERENCES albums (id) ON DELETE CASCADE,
  asset_id uuid NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  added_by uuid REFERENCES users (id) ON DELETE SET NULL,
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (album_id, asset_id)
);
CREATE INDEX album_assets_asset_id_idx ON album_assets (asset_id);

CREATE TABLE album_users (
  album_id uuid NOT NULL REFERENCES albums (id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  role text NOT NULL DEFAULT 'editor' CHECK (role IN ('editor', 'viewer')),
  PRIMARY KEY (album_id, user_id)
);
CREATE INDEX album_users_user_id_idx ON album_users (user_id);

CREATE TABLE shared_links (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  key text NOT NULL UNIQUE,
  owner_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  type text NOT NULL CHECK (type IN ('ALBUM', 'INDIVIDUAL')),
  album_id uuid REFERENCES albums (id) ON DELETE CASCADE,
  description text NOT NULL DEFAULT '',
  password_hash text,
  expires_at timestamptz,
  allow_download boolean NOT NULL DEFAULT true,
  show_metadata boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((type = 'ALBUM') = (album_id IS NOT NULL))
);
CREATE INDEX shared_links_owner_id_idx ON shared_links (owner_id);

CREATE TABLE shared_link_assets (
  link_id uuid NOT NULL REFERENCES shared_links (id) ON DELETE CASCADE,
  asset_id uuid NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  PRIMARY KEY (link_id, asset_id)
);
CREATE INDEX shared_link_assets_asset_id_idx ON shared_link_assets (asset_id);
