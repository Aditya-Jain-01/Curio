CREATE TABLE IF NOT EXISTS curio.automation_rule (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    phrase text NOT NULL CHECK (char_length(phrase) BETWEEN 1 AND 160),
    tag text NOT NULL CHECK (char_length(tag) BETWEEN 1 AND 80),
    enabled boolean NOT NULL DEFAULT false
);
