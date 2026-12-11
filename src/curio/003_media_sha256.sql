ALTER TABLE curio.media_asset
ADD COLUMN IF NOT EXISTS sha256 text;

CREATE UNIQUE INDEX IF NOT EXISTS uq_media_asset_sha256
ON curio.media_asset (sha256);