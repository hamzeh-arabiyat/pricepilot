"""Support a company's own data, returns, payment fees and tracking of approved prices."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

WIDER = (
    ("categories", "category_code", 3, 8),
    ("categories", "category_name", 60, 80),
    ("products", "sku", 12, 60),
    ("products", "brand_tier", 10, 20),
    ("customers", "segment", 10, 40),
    ("customers", "discount_tier", 10, 20),
)


def upgrade() -> None:
    for table, column, old, new in WIDER:
        op.alter_column(
            table,
            column,
            existing_type=sa.String(old),
            type_=sa.String(new),
            existing_nullable=False,
        )
    op.drop_constraint(op.f("ck_products_brand_tier"), "products", type_="check")
    op.drop_constraint(op.f("ck_customers_segment"), "customers", type_="check")
    op.add_column("products", sa.Column("price_floor", sa.Numeric(12, 2), nullable=True))
    op.create_check_constraint(op.f("ck_products_price_floor"), "products", "price_floor > 0")
    op.create_check_constraint(
        op.f("ck_transaction_items_discounts"),
        "transaction_items",
        "promo_discount_pct >= 0 AND promo_discount_pct < 1 "
        "AND customer_discount_pct >= 0 AND customer_discount_pct < 1",
    )
    op.create_check_constraint(
        op.f("ck_inventory_snapshots_closing"),
        "inventory_snapshots",
        "on_hand_end <= on_hand_start",
    )
    op.create_table(
        "returns",
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_returns_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["product_id"], ["products.product_id"], name=op.f("fk_returns_product_id")
        ),
        sa.PrimaryKeyConstraint("product_id", "week_start", name=op.f("pk_returns")),
    )
    op.create_table(
        "data_imports",
        sa.Column("import_id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("source_name", sa.String(120), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("quality_score", sa.Integer(), nullable=False),
        sa.Column(
            "report", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("directory", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'superseded', 'rolled_back')",
            name=op.f("ck_data_imports_status"),
        ),
        sa.PrimaryKeyConstraint("import_id", name=op.f("pk_data_imports")),
    )
    settings = op.create_table(
        "business_settings",
        sa.Column("settings_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("company_name", sa.String(80), nullable=False),
        sa.Column("origin", sa.String(10), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("payment_fee_rate", sa.Numeric(6, 4), nullable=False),
        sa.Column("default_return_rate", sa.Numeric(6, 4), nullable=False),
        sa.CheckConstraint("settings_id = 1", name=op.f("ck_business_settings_one_row")),
        sa.CheckConstraint(
            "origin IN ('synthetic', 'business')", name=op.f("ck_business_settings_origin")
        ),
        sa.CheckConstraint(
            "payment_fee_rate >= 0 AND payment_fee_rate < 0.2 "
            "AND default_return_rate >= 0 AND default_return_rate < 0.5",
            name=op.f("ck_business_settings_rates"),
        ),
        sa.PrimaryKeyConstraint("settings_id", name=op.f("pk_business_settings")),
    )
    op.bulk_insert(
        settings,
        [
            {
                "settings_id": 1,
                "company_name": "Demo distributor",
                "origin": "synthetic",
                "currency": "USD",
                "payment_fee_rate": 0.025,
                "default_return_rate": 0.0,
            }
        ],
    )
    for column in (
        sa.Column("basis", sa.String(20), server_default="optimized", nullable=False),
        sa.Column("current_revenue", sa.Double(), server_default="0", nullable=False),
        sa.Column("current_profit", sa.Double(), server_default="0", nullable=False),
        sa.Column("breakeven_elasticity", sa.Double(), nullable=True),
        sa.Column("failure_conditions", sa.Text(), server_default="", nullable=False),
        sa.Column("approved_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column(
            "activated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ):
        op.add_column("pricing_recommendations", column)
    op.execute("UPDATE pricing_recommendations SET activated_at = created_at")
    op.create_check_constraint(
        op.f("ck_pricing_recommendations_labels"),
        "pricing_recommendations",
        "confidence IN ('high', 'medium', 'low') AND risk IN ('high', 'medium', 'low') "
        "AND probability_of_gain BETWEEN 0 AND 1",
    )
    op.create_check_constraint(
        op.f("ck_pricing_recommendations_approval"),
        "pricing_recommendations",
        "approved_price > 0 AND (status = 'approved' OR approved_price IS NULL)",
    )
    # TRUNCATE skips row triggers, so the audit trail needs a statement trigger as well.
    op.execute(
        """
        CREATE TRIGGER recommendation_history_no_truncate
        BEFORE TRUNCATE ON recommendation_history
        FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER recommendation_history_no_truncate ON recommendation_history")
    for name in ("approval", "labels"):
        op.drop_constraint(
            op.f(f"ck_pricing_recommendations_{name}"), "pricing_recommendations", type_="check"
        )
    for column in (
        "activated_at", "effective_date", "approved_price", "failure_conditions", "breakeven_elasticity",
        "current_profit", "current_revenue", "basis",
    ):  # fmt: skip
        op.drop_column("pricing_recommendations", column)
    for table in ("business_settings", "data_imports", "returns"):
        op.drop_table(table)
    op.drop_constraint(op.f("ck_inventory_snapshots_closing"), "inventory_snapshots", type_="check")
    op.drop_constraint(op.f("ck_transaction_items_discounts"), "transaction_items", type_="check")
    op.drop_constraint(op.f("ck_products_price_floor"), "products", type_="check")
    op.drop_column("products", "price_floor")
    op.create_check_constraint(
        op.f("ck_customers_segment"), "customers", "segment IN ('Retail', 'Wholesale')"
    )
    op.create_check_constraint(
        op.f("ck_products_brand_tier"),
        "products",
        "brand_tier IN ('Premium', 'Standard', 'Value')",
    )
    for table, column, old, new in WIDER:
        op.alter_column(
            table,
            column,
            existing_type=sa.String(new),
            type_=sa.String(old),
            existing_nullable=False,
        )
