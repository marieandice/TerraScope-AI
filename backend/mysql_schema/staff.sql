CREATE TABLE write_lock (id INT PRIMARY KEY);

INSERT INTO write_lock VALUES (1);

CREATE TABLE `users` (
  `id` VARCHAR(255) NOT NULL,
  `username` VARCHAR(255) COLLATE utf8mb4_0900_as_ci NOT NULL,
  `email` VARCHAR(255) COLLATE utf8mb4_0900_as_ci NOT NULL,
  `full_name` VARCHAR(255) NOT NULL,
  `role` VARCHAR(64) NOT NULL,
  `is_active` BIGINT NOT NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `created_at` VARCHAR(40) NOT NULL,
  `updated_at` VARCHAR(40) NOT NULL,
  `last_login` VARCHAR(40),
  `account_status` VARCHAR(64) NOT NULL DEFAULT 'APPROVED',
  PRIMARY KEY (`id`),
  CHECK (role IN ('administrator','reviewer')),
  CHECK (is_active IN (0,1)),
  CHECK (account_status IN ('PENDING','APPROVED','REJECTED','SUSPENDED')),
  UNIQUE KEY `unique_email` (`email`),
  UNIQUE KEY `unique_username` (`username`)
) ENGINE=InnoDB;

CREATE TABLE `sessions` (
  `token_hash` VARCHAR(255) NOT NULL,
  `user_id` VARCHAR(255) NOT NULL,
  `csrf` VARCHAR(255) NOT NULL,
  `expires_at` BIGINT NOT NULL,
  `access` VARCHAR(64) NOT NULL DEFAULT 'staff',
  PRIMARY KEY (`token_hash`),
  FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CHECK (access IN ('staff','application')),
  KEY `staff_session_user` (`user_id`)
) ENGINE=InnoDB;

CREATE TABLE `resets` (
  `code_hash` VARCHAR(255) NOT NULL,
  `user_id` VARCHAR(255) NOT NULL,
  `expires_at` BIGINT NOT NULL,
  PRIMARY KEY (`code_hash`),
  FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  UNIQUE KEY `unique_user_id` (`user_id`)
) ENGINE=InnoDB;

CREATE TABLE `activity` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `user_id` VARCHAR(255),
  `username` VARCHAR(255),
  `action` VARCHAR(64) NOT NULL,
  `resource` LONGTEXT,
  `patch_id` VARCHAR(255),
  `status` VARCHAR(64) NOT NULL,
  `timestamp` VARCHAR(40) NOT NULL,
  `details` LONGTEXT,
  PRIMARY KEY (`id`),
  resource_dedupe BINARY(32) GENERATED ALWAYS AS (CASE WHEN action IN ('analysis_completed','analysis_report_exported','analysis_json_exported','analysis_geojson_exported') THEN UNHEX(SHA2(resource,256)) END) STORED INVISIBLE,
  KEY `staff_activity_user` (`user_id`, `id` DESC),
  UNIQUE KEY once_per_analysis_event (user_id,action,resource_dedupe),
  KEY resource_lookup (resource(100),action,id)
) ENGINE=InnoDB;

CREATE TABLE `attempts` (
  `bucket` VARCHAR(255) NOT NULL,
  `attempted_at` BIGINT NOT NULL,
  KEY `staff_attempt_time` (`attempted_at`),
  KEY `staff_attempt_bucket` (`bucket`, `attempted_at`)
) ENGINE=InnoDB;

CREATE TABLE `reviewer_applications` (
  `id` VARCHAR(255) NOT NULL,
  `user_id` VARCHAR(255) NOT NULL,
  `organization` VARCHAR(255) NOT NULL,
  `reason` LONGTEXT NOT NULL,
  `experience` LONGTEXT NOT NULL,
  `submitted_at` VARCHAR(40) NOT NULL,
  `agreement_version` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`id`),
  FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE NO ACTION,
  KEY `reviewer_application_submitted` (`submitted_at` DESC, `id` DESC),
  UNIQUE KEY `unique_user_id` (`user_id`)
) ENGINE=InnoDB;

CREATE TABLE `reviewer_status_history` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `user_id` VARCHAR(255) NOT NULL,
  `actor_id` VARCHAR(255) NOT NULL,
  `actor_name` VARCHAR(255) NOT NULL,
  `action` VARCHAR(64) NOT NULL,
  `previous_status` VARCHAR(64),
  `status` VARCHAR(64) NOT NULL,
  `recorded_at` VARCHAR(40) NOT NULL,
  `note` LONGTEXT NOT NULL DEFAULT (''),
  `reason` LONGTEXT NOT NULL DEFAULT (''),
  PRIMARY KEY (`id`),
  FOREIGN KEY (`actor_id`) REFERENCES `users` (`id`) ON DELETE NO ACTION,
  FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE NO ACTION,
  KEY `reviewer_status_by_user` (`user_id`, `id` DESC)
) ENGINE=InnoDB;

CREATE TABLE `staff_notifications` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `recipient_user_id` VARCHAR(255) NOT NULL,
  `type` VARCHAR(64) NOT NULL,
  `title` VARCHAR(255) NOT NULL,
  `message` LONGTEXT NOT NULL,
  `application_id` VARCHAR(255),
  `created_at` VARCHAR(40) NOT NULL,
  `read_at` VARCHAR(40),
  PRIMARY KEY (`id`),
  FOREIGN KEY (`application_id`) REFERENCES `reviewer_applications` (`id`) ON DELETE NO ACTION,
  FOREIGN KEY (`recipient_user_id`) REFERENCES `users` (`id`) ON DELETE NO ACTION,
  application_dedupe VARCHAR(255) GENERATED ALWAYS AS (CASE WHEN type='application_received' THEN application_id END) STORED INVISIBLE,
  KEY `staff_notifications_unread` (`recipient_user_id`),
  KEY `staff_notifications_recipient` (`recipient_user_id`, `id` DESC),
  UNIQUE KEY once_per_application (recipient_user_id,application_dedupe)
) ENGINE=InnoDB;

CREATE TABLE `staff_profile_photos` (
  `user_id` VARCHAR(255) NOT NULL,
  `image` LONGBLOB NOT NULL,
  `version` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`user_id`),
  FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `workspace_analyses` (
  `owner_id` VARCHAR(255) NOT NULL,
  `id` VARCHAR(255) NOT NULL,
  `saved_at` VARCHAR(40) NOT NULL,
  `summary` LONGTEXT NOT NULL,
  `details` LONGTEXT NOT NULL,
  `assets` LONGTEXT NOT NULL,
  PRIMARY KEY (`owner_id`, `id`),
  FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  KEY `workspace_analyses_latest` (`owner_id`, `saved_at` DESC, `id`)
) ENGINE=InnoDB;

CREATE TABLE `workspace_legacy_receipts` (
  `owner_id` VARCHAR(255) NOT NULL,
  `analysis_id` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`owner_id`, `analysis_id`),
  FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `workspace_uploads` (
  `owner_id` VARCHAR(255) NOT NULL,
  `analysis_id` VARCHAR(255) NOT NULL,
  `filename` VARCHAR(255) NOT NULL,
  `image` LONGBLOB NOT NULL,
  PRIMARY KEY (`owner_id`, `analysis_id`),
  FOREIGN KEY (`owner_id`,`analysis_id`) REFERENCES `workspace_analyses` (`owner_id`,`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `workspace_places` (
  `owner_id` VARCHAR(255) NOT NULL,
  `id` VARCHAR(255) NOT NULL,
  `label` VARCHAR(255) NOT NULL,
  `notes` LONGTEXT NOT NULL,
  `latitude` DOUBLE NOT NULL,
  `longitude` DOUBLE NOT NULL,
  `bounds` LONGTEXT,
  `updated_at` VARCHAR(40) NOT NULL,
  PRIMARY KEY (`owner_id`, `id`),
  FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  KEY `workspace_places_latest` (`owner_id`, `updated_at` DESC, `id`)
) ENGINE=InnoDB;

CREATE TABLE `workspace_inference` (
  `owner_id` VARCHAR(255) NOT NULL,
  `id` VARCHAR(255) NOT NULL,
  `source_sha256` VARCHAR(255),
  PRIMARY KEY (`owner_id`, `id`),
  FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE `delivered_contribution_events` (
  `id` VARCHAR(255) NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB;
