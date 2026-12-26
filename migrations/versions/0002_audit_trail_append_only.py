"""Block updates and deletes on the recommendation audit trail."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION reject_audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'recommendation_history is append-only';
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER recommendation_history_append_only
        BEFORE UPDATE OR DELETE ON recommendation_history
        FOR EACH ROW EXECUTE FUNCTION reject_audit_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER recommendation_history_append_only ON recommendation_history")
    op.execute("DROP FUNCTION reject_audit_change()")
