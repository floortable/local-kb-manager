ALTER TABLE import_files ADD COLUMN article_number TEXT;

-- Refresh failed files once so their KB numbers come from the current JSON.
UPDATE import_files SET file_hash='' WHERE error IS NOT NULL;
PRAGMA user_version = 5;
