CREATE TABLE write_lock (id INT PRIMARY KEY);

INSERT INTO write_lock VALUES (1);

CREATE TABLE `jobs` (
  `id` VARCHAR(255) NOT NULL,
  `name` VARCHAR(255) NOT NULL,
  `kind` VARCHAR(64) NOT NULL,
  `status` VARCHAR(64) NOT NULL,
  `settings` LONGTEXT NOT NULL,
  `started` VARCHAR(40) NOT NULL,
  `updated` VARCHAR(40) NOT NULL,
  PRIMARY KEY (`id`),
  inflight_request BINARY(32) GENERATED ALWAYS AS (CASE WHEN status IN ('running','paused') THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(settings,'$.request_key')),256)) END) STORED INVISIBLE,
  KEY `collection_jobs_started` (`started` DESC, `id` DESC),
  KEY `jobs_status_kind` (`status`, `kind`, `started`),
  UNIQUE KEY jobs_inflight_request (inflight_request)
) ENGINE=InnoDB;

CREATE TABLE `blocks` (
  `job` VARCHAR(255) NOT NULL,
  `number` BIGINT NOT NULL,
  `spec` LONGTEXT NOT NULL,
  `state` VARCHAR(64) NOT NULL,
  PRIMARY KEY (`job`, `number`),
  FOREIGN KEY (`job`) REFERENCES `jobs` (`id`) ON DELETE NO ACTION,
  KEY `blocks_job_state` (`job`, `state`, `number`)
) ENGINE=InnoDB;

CREATE TABLE `items` (
  `job` VARCHAR(255) NOT NULL,
  `item` VARCHAR(255) NOT NULL,
  `block_number` BIGINT,
  `geometry` LONGTEXT,
  `state` VARCHAR(64) NOT NULL,
  `reason` LONGTEXT,
  `downloaded` BIGINT NOT NULL DEFAULT 0,
  `patch_id` VARCHAR(255),
  PRIMARY KEY (`job`, `item`),
  FOREIGN KEY (`job`) REFERENCES `jobs` (`id`) ON DELETE NO ACTION,
  KEY `items_job_block_state` (`job`, `block_number`, `state`),
  KEY `items_job_state` (`job`, `state`)
) ENGINE=InnoDB;

CREATE TABLE `patches` (
  `patch_id` VARCHAR(255) NOT NULL,
  `job` VARCHAR(255) NOT NULL,
  `filename` VARCHAR(255) NOT NULL,
  `path` LONGTEXT NOT NULL,
  `file_sha256` VARCHAR(255) NOT NULL,
  `pixel_sha256` VARCHAR(255) NOT NULL,
  `perceptual_hash` VARCHAR(255) NOT NULL,
  `byte_count` BIGINT NOT NULL,
  `latitude` DOUBLE,
  `longitude` DOUBLE,
  `geographic_bounds` LONGTEXT,
  `footprint` LONGTEXT,
  `created` VARCHAR(40) NOT NULL,
  `metadata` LONGTEXT NOT NULL,
  `candidate_label` VARCHAR(255),
  `ai` LONGTEXT,
  `human_verified_label` VARCHAR(255),
  `remapped_landcover_label` VARCHAR(255),
  `review_status` VARCHAR(64) NOT NULL DEFAULT 'Pending',
  `reviewer` VARCHAR(255),
  `human_confidence` DOUBLE,
  `review_notes` LONGTEXT,
  `review_timestamp` VARCHAR(40),
  PRIMARY KEY (`patch_id`),
  FOREIGN KEY (`job`) REFERENCES `jobs` (`id`) ON DELETE NO ACTION,
  `rowid` BIGINT NOT NULL AUTO_INCREMENT INVISIBLE,
  review_geography VARCHAR(255) GENERATED ALWAYS AS (
    COALESCE(NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata,'$.geographic_group')) COLLATE utf8mb4_0900_bin),''),
    NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata,'$.geo_group')) COLLATE utf8mb4_0900_bin),''),
    NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata,'$.geographic_component')) COLLATE utf8mb4_0900_bin),''),
    NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata,'$.seed_area')) COLLATE utf8mb4_0900_bin),''),
    NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(metadata,'$.site')) COLLATE utf8mb4_0900_bin),''),
    CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL
      THEN CONCAT('Grid ',CAST(ROUND(latitude,1) AS DECIMAL(6,1)),', ',CAST(ROUND(longitude,1) AS DECIMAL(6,1))) END)) STORED INVISIBLE,
  KEY `patches_reviewer` (`reviewer`, `created` DESC, `patch_id`),
  KEY `patches_candidate` (`candidate_label`, `created` DESC, `patch_id`),
  KEY `patches_human_label` (`human_verified_label`, `review_status`),
  KEY `patches_job_created` (`job`, `created` DESC, `patch_id`),
  KEY `patches_status_created` (`review_status`, `created` DESC, `patch_id`),
  KEY `patches_created` (`created` DESC, `patch_id`),
  KEY `patches_job_status` (`job`, `review_status`),
  KEY `patches_latitude` (`latitude`, `longitude`),
  UNIQUE KEY `unique_pixel_sha256` (`pixel_sha256`),
  UNIQUE KEY patches_rowid (`rowid`),
  KEY patches_review_geography (review_geography)
) ENGINE=InnoDB;

CREATE TABLE `patch_location_keys` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `patch_id` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE CASCADE,
  UNIQUE KEY `unique_patch_id` (`patch_id`)
) ENGINE=InnoDB;

CREATE TABLE `patch_locations` (
  `patch_row` BIGINT,
  `west` DOUBLE,
  `east` DOUBLE,
  `south` DOUBLE,
  `north` DOUBLE,
  PRIMARY KEY (patch_row),
  KEY patch_bounds (west,east,south,north)
) ENGINE=InnoDB;

CREATE TABLE `review_events` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `actor` VARCHAR(255) NOT NULL,
  `logged` VARCHAR(40) NOT NULL,
  `changes` LONGTEXT NOT NULL,
  `undone` BIGINT NOT NULL DEFAULT 0,
  `actor_id` VARCHAR(255),
  PRIMARY KEY (`id`),
  KEY `review_events_actor` (`actor_id`, `id` DESC)
) ENGINE=InnoDB;

CREATE TABLE `studio_settings` (
  `key` VARCHAR(255) NOT NULL,
  `value` LONGTEXT NOT NULL,
  PRIMARY KEY (`key`)
) ENGINE=InnoDB;

CREATE TABLE `split_runs` (
  `taxonomy` VARCHAR(64) NOT NULL,
  `fingerprint` VARCHAR(255) NOT NULL,
  `assignments` LONGTEXT NOT NULL,
  `report` LONGTEXT NOT NULL,
  PRIMARY KEY (`taxonomy`)
) ENGINE=InnoDB;

CREATE TABLE `dataset_revision` (
  `id` BIGINT NOT NULL,
  `revision` BIGINT NOT NULL,
  PRIMARY KEY (`id`),
  CHECK (id=1)
) ENGINE=InnoDB;

CREATE TABLE `split_versions` (
  `taxonomy` VARCHAR(64) NOT NULL,
  `revision` BIGINT NOT NULL,
  PRIMARY KEY (`taxonomy`)
) ENGINE=InnoDB;

CREATE TABLE `split_members` (
  `taxonomy` VARCHAR(64) NOT NULL,
  `patch_id` VARCHAR(255) NOT NULL,
  `split` VARCHAR(64) NOT NULL,
  PRIMARY KEY (`taxonomy`, `patch_id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE CASCADE,
  KEY `split_members_lookup` (`taxonomy`, `split`, `patch_id`)
) ENGINE=InnoDB;

CREATE TABLE `review_members` (
  `event` BIGINT NOT NULL,
  `patch_id` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`patch_id`, `event`),
  FOREIGN KEY (`event`) REFERENCES `review_events` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `review_abandoned` (
  `event` BIGINT NOT NULL,
  PRIMARY KEY (`event`),
  FOREIGN KEY (`event`) REFERENCES `review_events` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `job_results` (
  `job` VARCHAR(255) NOT NULL,
  `payload` LONGTEXT NOT NULL,
  PRIMARY KEY (`job`),
  FOREIGN KEY (`job`) REFERENCES `jobs` (`id`) ON DELETE NO ACTION
) ENGINE=InnoDB;

CREATE TABLE `single_label_annotations` (
  `patch_id` VARCHAR(255) NOT NULL,
  `human_verified_label` VARCHAR(255),
  `remapped_landcover_label` VARCHAR(255),
  `review_status` VARCHAR(64) NOT NULL,
  `reviewer` VARCHAR(255),
  `human_confidence` DOUBLE,
  `review_notes` LONGTEXT,
  `review_timestamp` VARCHAR(40),
  PRIMARY KEY (`patch_id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE CASCADE,
  KEY `single_annotations_reviewer` (`reviewer`, `patch_id`),
  KEY `single_annotations_class` (`human_verified_label`, `review_status`),
  KEY `single_annotations_status` (`review_status`, `patch_id`)
) ENGINE=InnoDB;

CREATE TABLE `single_label_test_patches` (
  `patch_id` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`patch_id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE NO ACTION
) ENGINE=InnoDB;

CREATE TABLE `offline_review_exports` (
  `id` VARCHAR(255) NOT NULL,
  `reviewer` VARCHAR(255) NOT NULL,
  `filename` VARCHAR(255) NOT NULL,
  `created` VARCHAR(40) NOT NULL,
  `assigned` BIGINT NOT NULL,
  `patch_count` BIGINT NOT NULL,
  PRIMARY KEY (`id`),
  FOREIGN KEY (`id`) REFERENCES `jobs` (`id`) ON DELETE NO ACTION
) ENGINE=InnoDB;

CREATE TABLE `offline_review_patches` (
  `batch` VARCHAR(255) NOT NULL,
  `patch_id` VARCHAR(255) NOT NULL,
  `version` VARCHAR(255) NOT NULL,
  `released` BIGINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`batch`, `patch_id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE NO ACTION,
  FOREIGN KEY (`batch`) REFERENCES `offline_review_exports` (`id`) ON DELETE NO ACTION,
  KEY `offline_patch_assignments` (`patch_id`, `batch`)
) ENGINE=InnoDB;

CREATE TABLE `offline_review_imports` (
  `id` VARCHAR(255) NOT NULL,
  `filename` VARCHAR(255) NOT NULL,
  `reviewer` VARCHAR(255) NOT NULL,
  `created` VARCHAR(40) NOT NULL,
  `state` VARCHAR(64) NOT NULL,
  `rows` LONGTEXT NOT NULL,
  `counts` LONGTEXT NOT NULL,
  `owner_id` VARCHAR(255),
  PRIMARY KEY (`id`),
  KEY `offline_import_owner` (`owner_id`, `created` DESC)
) ENGINE=InnoDB;

CREATE TABLE `review_followups` (
  `patch_id` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`patch_id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `word_review_events` (
  `batch` VARCHAR(255) NOT NULL,
  `patch_id` VARCHAR(255) NOT NULL,
  `event` BIGINT NOT NULL,
  PRIMARY KEY (`batch`, `patch_id`),
  FOREIGN KEY (`event`) REFERENCES `review_events` (`id`) ON DELETE NO ACTION,
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE NO ACTION,
  FOREIGN KEY (`batch`) REFERENCES `offline_review_imports` (`id`) ON DELETE NO ACTION,
  UNIQUE KEY `unique_event` (`event`)
) ENGINE=InnoDB;

CREATE TABLE `collection_job_archive` (
  `job` VARCHAR(255) NOT NULL,
  `archived_at` VARCHAR(40) NOT NULL,
  PRIMARY KEY (`job`),
  FOREIGN KEY (`job`) REFERENCES `jobs` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `collection_progress_events` (
  `sequence` BIGINT NOT NULL AUTO_INCREMENT,
  `job` VARCHAR(255) NOT NULL,
  `item` VARCHAR(255),
  `state` VARCHAR(64) NOT NULL,
  `patch_id` VARCHAR(255),
  PRIMARY KEY (`sequence`),
  FOREIGN KEY (`job`) REFERENCES `jobs` (`id`) ON DELETE CASCADE,
  KEY `collection_progress_events_job` (`job`, `sequence`)
) ENGINE=InnoDB;

CREATE TABLE `frozen_release_patches` (
  `pixel_sha256` VARCHAR(255) NOT NULL,
  `split` VARCHAR(64) NOT NULL,
  PRIMARY KEY (`pixel_sha256`),
  CHECK (split IN ('train','validation','test'))
) ENGINE=InnoDB;

CREATE TABLE `research_contributions` (
  `patch_id` VARCHAR(255) NOT NULL,
  `owner_id` VARCHAR(255) NOT NULL,
  `status` VARCHAR(64) NOT NULL DEFAULT 'staged',
  `updated_at` VARCHAR(40) NOT NULL,
  `decided_by` VARCHAR(255),
  `decision_note` LONGTEXT,
  PRIMARY KEY (`patch_id`),
  FOREIGN KEY (`patch_id`) REFERENCES `patches` (`patch_id`) ON DELETE NO ACTION,
  CHECK (status IN ('staged','submitted','approved','rejected','further_review')),
  KEY `research_contribution_pending` (`status`, `updated_at`, `patch_id`),
  KEY `research_contribution_owner` (`owner_id`, `status`, `updated_at` DESC)
) ENGINE=InnoDB;

CREATE TABLE `contribution_outbox` (
  `id` VARCHAR(255) NOT NULL,
  `created_at` VARCHAR(40) NOT NULL,
  `payload` LONGTEXT NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB;

CREATE VIEW `single_review_patches` AS
SELECT `p`.`patch_id`, `p`.`job`, `p`.`filename`, `p`.`path`, `p`.`file_sha256`, `p`.`pixel_sha256`, `p`.`perceptual_hash`, `p`.`byte_count`, `p`.`latitude`, `p`.`longitude`, `p`.`geographic_bounds`, `p`.`footprint`, `p`.`created`, `p`.`metadata`, `p`.`candidate_label`, `p`.`ai`, `a`.`human_verified_label`, `a`.`remapped_landcover_label`, `a`.`reviewer`, `a`.`human_confidence`, `a`.`review_notes`, `a`.`review_timestamp`, COALESCE(`a`.`review_status`, 'Pending') AS `review_status`, p.review_geography
FROM `patches` AS `p` LEFT JOIN `single_label_annotations` AS `a` USING (`patch_id`);
