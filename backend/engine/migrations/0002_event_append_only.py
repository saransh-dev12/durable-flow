"""Make the run history append-only at the database level.

The application never updates or deletes events. This trigger also stops anything else with
database access from rewriting history: any UPDATE or DELETE raises an error.
"""

from django.db import migrations

FORWARD_SQL = """
CREATE OR REPLACE FUNCTION engine_event_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'engine_event is append-only; % is not allowed', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

CREATE TRIGGER engine_event_no_update_or_delete
    BEFORE UPDATE OR DELETE ON engine_event
    FOR EACH ROW EXECUTE FUNCTION engine_event_append_only();
"""

REVERSE_SQL = """
DROP TRIGGER IF EXISTS engine_event_no_update_or_delete ON engine_event;
DROP FUNCTION IF EXISTS engine_event_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("engine", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(sql=FORWARD_SQL, reverse_sql=REVERSE_SQL),
    ]
