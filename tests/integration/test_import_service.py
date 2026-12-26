"""A company's own data from files to recommendations, and back to an earlier import."""

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from pricepilot import cli
from pricepilot.config import Settings
from pricepilot.database.connection import migrate
from pricepilot.database.queries import read_sql
from pricepilot.onboarding.readers import UnreadableFileError, read_database
from pricepilot.onboarding.service import (
    Company,
    ImportBlockedError,
    import_data,
    preview,
    restore_import,
)
from pricepilot.services.pipeline import ForeignDatabaseError
from pricepilot.services.recommendations import decide, generate_recommendations
from pricepilot.services.store import PostgresStore
from pricepilot.services.training import train_models
from tests.company import TODAY, company_files, raw

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def company(database_url: str):
    """An empty database next to the demo one."""
    admin = create_engine(database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS company_test WITH (FORCE)"))
        connection.execute(text("CREATE DATABASE company_test"))
    engine = create_engine(admin.url.set(database="company_test"))
    migrate(engine)
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE company_test WITH (FORCE)"))
    admin.dispose()


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return tmp_path_factory.mktemp("imports")


@pytest.fixture(scope="module")
def imported(company, folder):
    result = import_data(
        company, raw(), folder, source="test files", actor="owner",
        company=Company("Test Parts", 0.03, 0.01), today=TODAY,
    )  # fmt: skip
    return company, result


def test_imported_sales_match_the_files(imported) -> None:
    engine, result = imported
    sales = company_files()["sales"]
    price = sales["Net Price"].str.replace(r"[$,]", "", regex=True).astype(float)
    units = sales["Qty"].astype(int)
    stored = read_sql(engine, "SELECT SUM(units) AS u, SUM(revenue) AS r FROM mv_product_week")
    assert stored["u"].iloc[0] == units.sum()
    assert stored["r"].iloc[0] == pytest.approx((price * units).sum(), rel=1e-4)
    assert result["rows_rejected"] == 0
    settings = PostgresStore(engine).load("business_settings").iloc[0]
    assert (settings["origin"], settings["company_name"]) == ("business", "Test Parts")


def test_the_whole_workflow_runs_on_company_data(imported, tmp_path) -> None:
    """No competitor file, no promotions and unknown list prices must not stop anything."""
    engine, _ = imported
    train_models(engine, tmp_path, bootstrap_draws=20)
    batch = generate_recommendations(engine, actor="owner")
    frame = PostgresStore(engine).load("recommendations")
    assert len(frame) == 24
    assert set(batch["counts"]) <= {"increase", "decrease", "maintain", "manual_review"}
    assert frame["competitor_avg_price"].isna().all()
    assert not frame["rationale"].str.contains("nan", case=False).any()


def test_a_wrong_import_can_be_undone(imported, folder, tmp_path) -> None:
    engine, first = imported
    store = PostgresStore(engine)
    if store.load("recommendations").empty:
        train_models(engine, tmp_path, bootstrap_draws=20)
        generate_recommendations(engine, actor="owner")
    before = read_sql(engine, "SELECT * FROM mv_product_week ORDER BY 1, 2, 3")
    ids = read_sql(engine, "SELECT sku, product_id FROM products ORDER BY sku")
    open_item = read_sql(
        engine, "SELECT MIN(recommendation_id) AS i FROM pricing_recommendations "
        "WHERE status = 'pending'",
    )["i"].iloc[0]  # fmt: skip
    decide(engine, int(open_item), True, "owner", "Checked")

    wrong = company_files(seed=9, products=30)
    second = import_data(engine, raw(wrong), folder, source="wrong", actor="owner", today=TODAY)
    assert second["import_id"] > first["import_id"]
    assert read_sql(engine, "SELECT COUNT(*) AS n FROM products")["n"].iloc[0] == 30
    waiting = "SELECT COUNT(*) AS n FROM pricing_recommendations WHERE status = 'pending'"
    assert read_sql(engine, waiting)["n"].iloc[0] == 0  # old proposals are closed

    restore_import(engine, folder, first["import_id"], "owner")
    after = read_sql(engine, "SELECT * FROM mv_product_week ORDER BY 1, 2, 3")
    pd.testing.assert_frame_equal(before, after)
    kept = read_sql(engine, "SELECT sku, product_id FROM products ORDER BY sku")
    assert set(ids.itertuples(index=False)) <= set(kept.itertuples(index=False))
    status = store.load("data_imports").set_index("import_id")["status"]
    assert status[first["import_id"]] == "active"
    assert status[second["import_id"]] == "rolled_back"
    decided = read_sql(engine, "SELECT COUNT(*) AS n FROM recommendation_history "
                               "WHERE to_status = 'approved'")  # fmt: skip
    assert decided["n"].iloc[0] == 1  # the audit trail survives imports


def test_a_failed_import_changes_nothing(imported, folder, monkeypatch) -> None:
    from pricepilot.onboarding import service

    engine, _ = imported
    count = "SELECT (SELECT COUNT(*) FROM transactions) AS t, COUNT(*) AS i FROM data_imports"
    before = read_sql(engine, count)

    def broken(*args) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(service, "_save_company", broken)
    with pytest.raises(OSError, match="disk full"):
        import_data(engine, raw(), folder, source="x", actor="owner", today=TODAY)
    pd.testing.assert_frame_equal(before, read_sql(engine, count))
    assert {p.name for p in folder.iterdir()} <= {"import_0001", "import_0002"}


def test_blocked_data_is_refused_with_reasons(company, folder) -> None:
    files = company_files()
    with pytest.raises(ImportBlockedError, match="Provide products"):
        import_data(company, raw({"sales": files["sales"]}), folder, source="x", actor="o")
    few = {k: files[k] for k in ("sales", "products")}
    with pytest.raises(ImportBlockedError, match="cost"):
        import_data(company, raw(few), folder, source="x", actor="o", today=TODAY)
    with pytest.raises(ImportBlockedError, match="no import 99"):
        restore_import(company, folder, 99, "o")


def test_company_data_never_mixes_with_the_demo(engine, folder) -> None:
    with pytest.raises(ImportBlockedError, match="demo data"):
        import_data(engine, raw(), folder, source="x", actor="o", today=TODAY)


def test_the_command_line_checks_imports_and_restores(
    imported, folder, tmp_path, monkeypatch, capsys
) -> None:
    engine, first = imported
    settings = Settings(_env_file=None, data_dir=tmp_path, artifacts_dir=tmp_path / "artifacts")
    monkeypatch.setattr(Settings, "imports_dir", folder)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "get_engine", lambda: engine)
    monkeypatch.setattr("pricepilot.services.store.get_engine", lambda: engine)
    paths = []
    for name, table in company_files().items():
        table.to_csv(tmp_path / f"{name}.csv", index=False)
        paths.append(str(tmp_path / f"{name}.csv"))

    def history() -> pd.Series:
        return read_sql(engine, "SELECT import_id, status FROM data_imports").set_index(
            "import_id"
        )["status"]

    before = history()
    cli.main(["import", *paths, "--check-only"])
    assert "Nothing was stored" in capsys.readouterr().out
    assert history().equals(before)

    cli.main(["import", *paths, "--actor", "owner"])
    assert "is now the current data" in capsys.readouterr().out
    assert len(history()) == len(before) + 1

    cli.main(["imports", "--restore", str(first["import_id"])])
    assert history()[first["import_id"]] == "active"
    cli.main(["imports"])
    assert "rolled_back" in capsys.readouterr().out

    with pytest.raises(SystemExit, match="Not imported"):
        cli.main(["import", str(tmp_path / "missing.csv")])
    with pytest.raises(SystemExit, match=r"FILE\.COLUMN=HEADING"):
        cli.main(["import", paths[0], "--map", "quantity"])
    with pytest.raises(ForeignDatabaseError, match="imported company data"):
        cli.main(["generate", "--force"])

    cli.main(["templates"])
    assert (settings.artifacts_dir / "import_template.xlsx").stat().st_size > 5_000


def test_company_tables_in_postgresql_are_read_like_files(company, tmp_path, monkeypatch) -> None:
    files = company_files()
    with company.begin() as connection:
        connection.execute(text("CREATE SCHEMA erp"))
        for name, table in files.items():
            dates = {c: table[c] for c in table if "date" in c.lower()}
            formats = {c: "%d/%m/%Y" if "/" in v.iloc[0] else "%Y-%m-%d" for c, v in dates.items()}
            typed = table.assign(
                **{c: pd.to_datetime(v, format=formats[c]) for c, v in dates.items()}
            )
            typed.to_sql(name, connection, schema="erp", index=False)
    url = company.url.render_as_string(hide_password=False)
    found = read_database(url, "erp")
    assert found.keys() == files.keys()
    assert {k: len(v) for k, v in found.items()} == {k: len(v) for k, v in raw().items()}
    assert preview(found, today=TODAY).readiness == preview(raw(), today=TODAY).readiness

    with pytest.raises(UnreadableFileError, match="no table or view"):
        read_database(url, "information_schema")
    monkeypatch.setenv("ERP_URL", url)
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, data_dir=tmp_path))
    cli.main(["import", "--from-database", "ERP_URL", "--schema", "erp", "--check-only"])
