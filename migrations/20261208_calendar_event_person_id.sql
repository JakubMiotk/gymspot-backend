-- MySQL/MariaDB migration. Back up the database and stop the backend and all
-- writers before running it. Run the entire script in a client that supports
-- DELIMITER. DDL commits implicitly: if any step fails, stop and inspect the
-- schema before resuming; do not blindly rerun the script.
-- If a preflight SIGNAL stops the script before the ALTERs, the procedure
-- remains installed. After resolving the reported rows and confirming that
-- person_id was not added, drop migrate_calendar_event_person_id before retrying.
-- Confirm persons.id is a signed INT and inspect existing triggers and foreign
-- keys involving calendar_events.user_id before applying this migration.
--
-- Review this result first. Link/create a Person for every listed account.
SELECT e.id AS event_id, e.user_id
FROM calendar_events e
LEFT JOIN persons p ON p.user_id = e.user_id
WHERE p.id IS NULL;

DELIMITER //
CREATE PROCEDURE migrate_calendar_event_person_id()
BEGIN
    DECLARE orphan_count INT DEFAULT 0;
    DECLARE duplicate_count INT DEFAULT 0;
    DECLARE fk_count INT DEFAULT 0;
    DECLARE old_fk VARCHAR(64);

    SELECT COUNT(*) INTO orphan_count
    FROM calendar_events e LEFT JOIN persons p ON p.user_id = e.user_id
    WHERE p.id IS NULL;
    IF orphan_count > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Calendar events have users without linked persons; reconcile before migrating';
    END IF;

    SELECT COUNT(*) INTO duplicate_count FROM (
        SELECT e.id FROM calendar_events e
        JOIN persons p ON p.user_id = e.user_id
        GROUP BY e.id HAVING COUNT(*) > 1
    ) duplicate_events;
    IF duplicate_count > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A calendar event user maps to multiple persons; reconcile before migrating';
    END IF;

    SELECT COUNT(*), MAX(CONSTRAINT_NAME) INTO fk_count, old_fk
    FROM information_schema.KEY_COLUMN_USAGE
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calendar_events'
      AND COLUMN_NAME = 'user_id' AND REFERENCED_TABLE_NAME IS NOT NULL;
    IF fk_count > 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Multiple user_id foreign keys found; inspect schema before migrating';
    END IF;

    ALTER TABLE calendar_events ADD COLUMN person_id INT NULL;
    UPDATE calendar_events e JOIN persons p ON p.user_id = e.user_id
    SET e.person_id = p.id;
    ALTER TABLE calendar_events
        MODIFY COLUMN person_id INT NOT NULL,
        ADD CONSTRAINT fk_calendar_events_person FOREIGN KEY (person_id) REFERENCES persons(id);

    IF old_fk IS NOT NULL THEN
        SET @calendar_event_drop_user = CONCAT(
            'ALTER TABLE calendar_events DROP FOREIGN KEY `',
            REPLACE(old_fk, '`', '``'), '`, DROP COLUMN user_id'
        );
    ELSE
        SET @calendar_event_drop_user = 'ALTER TABLE calendar_events DROP COLUMN user_id';
    END IF;
    PREPARE calendar_event_statement FROM @calendar_event_drop_user;
    EXECUTE calendar_event_statement;
    DEALLOCATE PREPARE calendar_event_statement;
END//
DELIMITER ;

CALL migrate_calendar_event_person_id();
DROP PROCEDURE migrate_calendar_event_person_id;

-- Confirm the new foreign key and verify the application before resuming writes.
SHOW CREATE TABLE calendar_events;
