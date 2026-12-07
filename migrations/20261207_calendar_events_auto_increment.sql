-- Back up the database before applying this migration.
-- Confirm from the full error log that the failed INSERT targets calendar_events,
-- and check SHOW TRIGGERS LIKE 'calendar_events' for other tables that insert IDs.
-- Run SHOW CREATE TABLE first and review the definition of id. The ALTER below
-- assumes id is a signed INT NOT NULL primary key without a column comment or
-- other attributes. If it differs, preserve its actual definition when adding
-- AUTO_INCREMENT. Do not change the type of an existing referenced key.
SHOW CREATE TABLE calendar_events;
SHOW TRIGGERS LIKE 'calendar_events';

ALTER TABLE calendar_events MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT;

SHOW CREATE TABLE calendar_events;