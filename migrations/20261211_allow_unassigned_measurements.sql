-- Allow measurements to remain unassigned until a trainer links them to a person.
-- Back up the database before applying this migration.
ALTER TABLE measurements
    MODIFY COLUMN person_id INT NULL;
