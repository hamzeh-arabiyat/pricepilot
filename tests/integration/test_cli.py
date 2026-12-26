"""The command line, end to end, in its own database."""

import json

import pytest
from sqlalchemy import create_engine, text

from pricepilot import cli
from pricepilot.config import Settings
from pricepilot.services import pipeline
from pricepilot.services.store import PostgresStore, SnapshotStore, get_store, latest_run
from pricepilot.simulation.parameters import SimulationConfig

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def fresh_engine(database_url):
    admin = create_engine(database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS pricepilot_cli WITH (FORCE)"))
        connection.execute(text("CREATE DATABASE pricepilot_cli"))
    engine = create_engine(admin.url.set(database="pricepilot_cli"))
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE pricepilot_cli WITH (FORCE)"))
    admin.dispose()


def test_pipeline_from_nothing_to_snapshot(
    fresh_engine, tmp_path, monkeypatch, capsys, request
) -> None:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        artifacts_dir=tmp_path / "artifacts",
        snapshot_dir=tmp_path / "snapshot",
    )
    tiny = SimulationConfig(30, 150, 20, seed=3)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "get_engine", lambda: fresh_engine)
    monkeypatch.setattr(pipeline.SimulationConfig, "for_scale", lambda *_: tiny)
    # Replace the engine and settings, not the classes: modules first imported during this test
    # would keep a replaced class after it ends.
    monkeypatch.setattr("pricepilot.services.store.get_engine", lambda: fresh_engine)
    monkeypatch.setattr("pricepilot.services.store.get_settings", lambda: settings)
    get_store.cache_clear()
    request.addfinalizer(get_store.cache_clear)
    store = PostgresStore(fresh_engine)

    cli.main(["demo", "--quick"])
    assert "Demo ready" in capsys.readouterr().out
    cli.main(["demo"])
    assert "already present" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="--force"):
        cli.main(["generate"])

    metrics = latest_run(store, "simulation")["metrics"]
    strategies = {row["strategy"] for row in metrics["strategy_summary"]}
    assert "PricePilot" in strategies
    assert metrics["elasticity_scores"]["rmse_shrunk"] > 0
    assert 0 < metrics["forecast_noise_floor"]["four_week_product_wape"] < 1
    report = settings.artifacts_dir / "executive_report.pdf"
    assert report.read_bytes().startswith(b"%PDF")

    cli.main(["query"])
    assert "price_volume_mix" in capsys.readouterr().out
    cli.main(["query", "price_volume_mix"])
    assert "volume_effect" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="Unknown query"):
        cli.main(["query", "DROP TABLE products"])

    cli.main(["snapshot"])
    assert json.loads(capsys.readouterr().out)["megabytes"] > 0
    assert len(SnapshotStore(settings.snapshot_dir).load("product_snapshot")) == 30
