"""posted journal entries are fully immutable: no edits, no new lines, no deletes

Before this, only deleting a posted entry (and changing/deleting its lines) was blocked;
an entry's description and date could still be edited and extra lines could be added.
After it, the only change a posted entry accepts is POSTED -> REVERSED.
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TRIGGER trg_je_immutable ON journal_entries")
    op.execute("DROP TRIGGER trg_jl_immutable ON journal_lines")

    op.execute(
        """
        CREATE FUNCTION guard_journal_entries() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF OLD.status <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Posted journal entries cannot be deleted';
                END IF;
                RETURN OLD;
            END IF;

            IF OLD.status = 'DRAFT' THEN
                RETURN NEW;                       -- drafts are free to change (including posting)
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status
               AND NOT (OLD.status = 'POSTED' AND NEW.status = 'REVERSED') THEN
                RAISE EXCEPTION 'A % journal entry cannot become %', OLD.status, NEW.status;
            END IF;

            -- Every other column (compared as JSON, so future columns are covered too) is frozen.
            IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status') THEN
                RAISE EXCEPTION 'Posted journal entries cannot be modified';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_journal_lines() RETURNS trigger AS $$
        DECLARE
            entry_status journal_status;
        BEGIN
            IF TG_OP IN ('UPDATE', 'DELETE') THEN
                SELECT status INTO entry_status FROM journal_entries WHERE id = OLD.entry_id;
                -- NOT FOUND happens when a DRAFT entry is being deleted and its lines cascade.
                IF FOUND AND entry_status <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Lines of a posted journal entry are immutable';
                END IF;
            END IF;
            IF TG_OP IN ('INSERT', 'UPDATE') THEN
                SELECT status INTO entry_status FROM journal_entries WHERE id = NEW.entry_id;
                IF FOUND AND entry_status <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Lines of a posted journal entry are immutable';
                END IF;
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_je_guard BEFORE UPDATE OR DELETE ON journal_entries "
        "FOR EACH ROW EXECUTE FUNCTION guard_journal_entries()"
    )
    op.execute(
        "CREATE TRIGGER trg_jl_guard BEFORE INSERT OR UPDATE OR DELETE ON journal_lines "
        "FOR EACH ROW EXECUTE FUNCTION guard_journal_lines()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_jl_guard ON journal_lines")
    op.execute("DROP TRIGGER trg_je_guard ON journal_entries")
    op.execute("DROP FUNCTION guard_journal_lines()")
    op.execute("DROP FUNCTION guard_journal_entries()")
    # Restore the original, weaker triggers from db/schema.sql (that function was never dropped).
    op.execute(
        "CREATE TRIGGER trg_je_immutable BEFORE UPDATE OR DELETE ON journal_entries "
        "FOR EACH ROW EXECUTE FUNCTION block_posted_changes()"
    )
    op.execute(
        "CREATE TRIGGER trg_jl_immutable BEFORE UPDATE OR DELETE ON journal_lines "
        "FOR EACH ROW EXECUTE FUNCTION block_posted_changes()"
    )
