CREATE TRIGGER collection_patch_queued AFTER INSERT ON items FOR EACH ROW
BEGIN
  IF (SELECT kind FROM jobs WHERE id=NEW.job)='collection' THEN
    INSERT INTO collection_progress_events(job,item,state,patch_id) VALUES(NEW.job,NEW.item,NEW.state,NEW.patch_id);
  END IF;
END
-- next
CREATE TRIGGER collection_patch_progress AFTER UPDATE ON items FOR EACH ROW
BEGIN
  IF (OLD.state<>NEW.state OR (NEW.state='working' AND OLD.downloaded<>NEW.downloaded))
     AND (SELECT kind FROM jobs WHERE id=NEW.job)='collection' THEN
    INSERT INTO collection_progress_events(job,item,state,patch_id) VALUES(NEW.job,NEW.item,
      CASE WHEN NEW.state='working' AND NEW.downloaded=1 THEN 'downloaded' ELSE NEW.state END,NEW.patch_id);
  END IF;
END
-- next
CREATE TRIGGER collection_status_progress AFTER UPDATE ON jobs FOR EACH ROW
BEGIN
  IF NEW.kind='collection' AND OLD.status<>NEW.status THEN
    INSERT INTO collection_progress_events(job,state) VALUES(NEW.id,NEW.status);
  END IF;
END
-- next
CREATE TRIGGER patch_insert AFTER INSERT ON patches FOR EACH ROW
BEGIN
  IF NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL THEN
    INSERT INTO patch_location_keys(patch_id) VALUES(NEW.patch_id);
    INSERT INTO patch_locations SELECT id,NEW.longitude,NEW.longitude,NEW.latitude,NEW.latitude
      FROM patch_location_keys WHERE patch_id=NEW.patch_id;
  END IF;
  INSERT INTO research_contributions(patch_id,owner_id,updated_at)
    SELECT NEW.patch_id,JSON_UNQUOTE(JSON_EXTRACT(settings,'$.requested_by')),NEW.created
    FROM jobs WHERE id=NEW.job
      AND JSON_UNQUOTE(JSON_EXTRACT(settings,'$.research_contribution')) COLLATE utf8mb4_0900_bin IN ('true','1');
END
-- next
CREATE TRIGGER patch_update AFTER UPDATE ON patches FOR EACH ROW
BEGIN
  IF NOT (OLD.latitude <=> NEW.latitude) OR NOT (OLD.longitude <=> NEW.longitude) THEN
    DELETE FROM patch_locations WHERE patch_row=(SELECT id FROM patch_location_keys WHERE patch_id=OLD.patch_id);
    IF NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL THEN
      INSERT IGNORE INTO patch_location_keys(patch_id) VALUES(NEW.patch_id);
      INSERT INTO patch_locations SELECT id,NEW.longitude,NEW.longitude,NEW.latitude,NEW.latitude
        FROM patch_location_keys WHERE patch_id=NEW.patch_id;
    END IF;
  END IF;
  IF NOT (OLD.metadata <=> NEW.metadata AND OLD.footprint <=> NEW.footprint AND OLD.pixel_sha256 <=> NEW.pixel_sha256
     AND OLD.latitude <=> NEW.latitude AND OLD.longitude <=> NEW.longitude)
     AND EXISTS(SELECT 1 FROM single_label_annotations WHERE patch_id=NEW.patch_id
                AND review_status='Accepted' AND human_verified_label IS NOT NULL) THEN
    UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
  END IF;
END
-- next
CREATE TRIGGER patch_delete BEFORE DELETE ON patches FOR EACH ROW
BEGIN
  DELETE FROM patch_locations WHERE patch_row=(SELECT id FROM patch_location_keys WHERE patch_id=OLD.patch_id);
  IF EXISTS(SELECT 1 FROM single_label_annotations WHERE patch_id=OLD.patch_id
            AND review_status='Accepted' AND human_verified_label IS NOT NULL)
     AND NOT EXISTS(SELECT 1 FROM research_contributions WHERE patch_id=OLD.patch_id) THEN
    UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
  END IF;
END
-- next
CREATE TRIGGER review_index_insert AFTER INSERT ON review_events FOR EACH ROW
INSERT INTO review_members
  SELECT NEW.id,p.patch_id FROM JSON_TABLE(NEW.changes,'$[*]' COLUMNS (patch_id VARCHAR(255) PATH '$.patch_id')) p
-- next
CREATE TRIGGER single_annotations_insert AFTER INSERT ON single_label_annotations FOR EACH ROW
UPDATE dataset_revision SET revision=revision+1 WHERE id=1
  AND NEW.review_status='Accepted' AND NEW.human_verified_label IS NOT NULL
  AND NOT EXISTS(SELECT 1 FROM research_contributions WHERE patch_id=NEW.patch_id)
-- next
CREATE TRIGGER single_annotations_update AFTER UPDATE ON single_label_annotations FOR EACH ROW
UPDATE dataset_revision SET revision=revision+1 WHERE id=1
  AND ((OLD.review_status='Accepted' AND OLD.human_verified_label IS NOT NULL)
       OR (NEW.review_status='Accepted' AND NEW.human_verified_label IS NOT NULL))
  AND NOT EXISTS(SELECT 1 FROM research_contributions WHERE patch_id=NEW.patch_id)
-- next
CREATE TRIGGER single_annotations_delete AFTER DELETE ON single_label_annotations FOR EACH ROW
UPDATE dataset_revision SET revision=revision+1 WHERE id=1
  AND OLD.review_status='Accepted' AND OLD.human_verified_label IS NOT NULL
  AND NOT EXISTS(SELECT 1 FROM research_contributions WHERE patch_id=OLD.patch_id)
