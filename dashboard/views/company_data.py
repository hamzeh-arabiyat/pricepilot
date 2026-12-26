"""Company Data: check, import and restore a company's own files."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import components as ui
from pricepilot.config import get_settings
from pricepilot.onboarding.checks import Options
from pricepilot.onboarding.readers import UnreadableFileError, read_uploads
from pricepilot.onboarding.schema import SPEC, suggest_mapping
from pricepilot.onboarding.service import (
    Company,
    ImportBlockedError,
    Preview,
    import_data,
    preview,
    restore_import,
)
from pricepilot.onboarding.templates import template_workbook
from pricepilot.services.store import get_store

STATUS = {"available": "Yes", "limited": "Partly", "unavailable": "No"}
NOT_PRESENT = "Not in this file"


def _steps() -> None:
    left, right = st.columns([3, 1], vertical_alignment="center")
    left.markdown(
        "1. Export your sales, products and costs. Stock, competitor prices and returns help too.\n"
        "2. Check the files here. Nothing is stored until you import them.\n"
        "3. Import, then train the models and review the recommended prices."
    )
    right.download_button(
        "Excel template",
        template_workbook(),
        file_name="pricepilot_import_template.xlsx",
        icon=":material/table:",
        width="stretch",
    )


def _choices(raw: dict[str, pd.DataFrame]) -> Options:
    """Let the user correct how columns and dates are read."""
    mapping: dict[str, dict[str, str]] = {}
    with st.expander("How your columns are read"):
        for name, frame in raw.items():
            spec, headings = SPEC[name], list(frame.columns)
            suggested = suggest_mapping(spec, headings)
            st.markdown(f"**{name.replace('_', ' ').capitalize()}**")
            for start in range(0, len(spec.fields), 4):
                for column, field in zip(
                    st.columns(4), spec.fields[start : start + 4], strict=False
                ):
                    options = [NOT_PRESENT, *headings]
                    guess = suggested.get(field.name)
                    chosen = column.selectbox(
                        field.name.replace("_", " ") + (" *" if field.required else ""),
                        options,
                        index=options.index(guess) if guess else 0,
                        help=f"{field.help}. Example: {field.example}",
                        key=f"map_{name}_{field.name}",
                    )
                    mapping.setdefault(name, {})[field.name] = (
                        "" if chosen == NOT_PRESENT else chosen
                    )
    order = st.radio(
        "Dates such as 03/04/2026",
        ["Decide from the data", "Day first", "Month first"],
        horizontal=True,
    )
    return Options(mapping, {"Day first": True, "Month first": False}.get(order))


def _show(result: Preview) -> None:
    for problem in result.problems:
        st.error(ui.plain(problem))
    rejected, read = result.data.rejected, sum(result.data.rows_read.values())
    columns = st.columns(3)
    ui.kpi(columns[0], "Rows read", f"{read:,}")
    ui.kpi(columns[1], "Rows rejected", f"{rejected:,}")
    if result.readiness:
        ui.kpi(
            columns[2],
            "Quality score",
            f"{result.readiness.score} of 100",
            help="The average of: "
            + ", ".join(f"{name} {share:.0%}" for name, share in result.readiness.parts.items())
            + ".",
        )
        st.subheader("What this data supports")
        st.dataframe(
            pd.DataFrame(
                [
                    {"Analysis": c.analysis, "Possible": STATUS[c.status], "Why": c.reason}
                    for c in result.readiness.capabilities
                ]
            ),
            hide_index=True,
            column_config={"Why": st.column_config.TextColumn(width="large")},
        )
    for note in result.notes:
        st.caption(ui.plain(note))
    issues = result.data.issues
    if len(issues):
        st.subheader("What was found in the files")
        summary = (
            issues.groupby(["file", "column", "message", "effect"], sort=False)
            .agg(rows=("row", "size"), first_row=("row", "first"), example=("value", "first"))
            .reset_index()
        )
        st.dataframe(summary, hide_index=True)
        ui.download(issues, "import_issues", "Download every issue")


def _upload() -> None:
    files = st.file_uploader(
        "CSV files named sales, products, costs and so on, or one Excel workbook",
        type=["csv", "txt", "tsv", "xlsx"],
        accept_multiple_files=True,
    )
    if not files:
        return
    try:
        raw = read_uploads([(file.name, file.getvalue()) for file in files])
    except UnreadableFileError as exc:
        st.error(ui.plain(str(exc)))
        return
    options = _choices(raw)
    with st.spinner("Checking every row"):
        result = preview(raw, options)
    _show(result)
    if result.problems or not result.readiness.can_price:
        return
    st.subheader("Import")
    with st.form("import"):
        first = st.columns(3)
        name = first[0].text_input("Company name")
        fee = first[1].number_input("Payment fees, % of revenue", 0.0, 19.0, 2.5, 0.1)
        rate = first[2].number_input("Returned units, %, if no returns file", 0.0, 49.0, 0.0, 0.5)
        second = st.columns(3)
        actor = second[0].text_input("Your name")
        key = second[1].text_input("Access key", type="password")
        send = st.form_submit_button("Import this data", type="primary")
    if send and ui.may_write(actor, key):
        try:
            done = import_data(
                get_store().engine,
                raw,
                get_settings().imports_dir,
                source=", ".join(file.name for file in files),
                actor=actor.strip(),
                company=Company(name.strip() or "My company", fee / 100, rate / 100),
                options=options,
            )
        except ImportBlockedError as exc:
            st.error(ui.plain(str(exc)))
            return
        st.cache_data.clear()
        st.success(f"Import {done['import_id']} is now the current data. Train the models next:")
        st.code("pricepilot train\npricepilot optimize", language="bash")


def _history() -> None:
    st.subheader("Earlier imports")
    history = ui.load("data_imports")
    if history.empty:
        st.info("Nothing has been imported yet.")
        return
    columns = ["import_id", "status", "source_name", "actor", "quality_score", "created_at"]
    st.dataframe(history[columns], hide_index=True)
    earlier = history.loc[history["status"] != "active", "import_id"].tolist()
    if not earlier or get_store().read_only or get_settings().api_key is None:
        return
    with st.form("restore"):
        columns = st.columns(3)
        chosen = columns[0].selectbox("Go back to import", earlier)
        actor = columns[1].text_input("Your name")
        key = columns[2].text_input("Access key", type="password")
        send = st.form_submit_button("Restore")
    if send and ui.may_write(actor, key):
        try:
            restore_import(get_store().engine, get_settings().imports_dir, chosen, actor.strip())
        except ImportBlockedError as exc:
            st.error(ui.plain(str(exc)))
        else:
            st.cache_data.clear()
            st.success(f"Import {chosen} is the current data again. Train the models next.")


def render() -> None:
    """Draw the page."""
    ui.header("Company Data", "Use your own sales history instead of the simulated company.")
    _steps()
    if get_store().read_only:
        st.info(
            "This public demo does not accept files. Install PricePilot on your own computer to "
            "check and import company data."
        )
        return
    if ui.is_synthetic():
        st.warning(
            "This database holds the simulated company. You can check your files here. To import "
            "them, connect PricePilot to an empty database."
        )
    _upload()
    _history()
