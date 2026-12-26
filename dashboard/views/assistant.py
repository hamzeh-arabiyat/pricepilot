"""AI Pricing Assistant: questions, answers and the weekly report."""

from __future__ import annotations

import streamlit as st

from dashboard import components as ui
from dashboard.components import plain as _plain
from pricepilot.ai.assistant import MAX_QUESTION, Assistant, get_assistant
from pricepilot.ai.schemas import Envelope

EXAMPLES = [
    "Give me an executive summary",
    "Which prices should we raise?",
    "Which high-volume products are losing margin?",
    "What did competitors do last week?",
    "What if supplier costs rise 15%?",
    "Compare the pricing strategies",
]


def _bullets(title: str, items: list[str]) -> None:
    if items:
        st.markdown(f"**{title}**\n" + "\n".join(f"- {_plain(item)}" for item in items))


def _provenance(envelope: Envelope) -> None:
    parts = [envelope.label]
    if envelope.read_as:
        parts.append(f"Question read as: {envelope.read_as}")
    if envelope.sources:
        parts.append("Data from " + ", ".join(s.replace("_", " ") for s in envelope.sources))
    if envelope.mode == "live":
        spent = "no new cost (cached)" if envelope.cached else f"${envelope.usage.cost_usd:.4f}"
        parts.append(f"{envelope.model}, prompt {envelope.prompt_version}, {spent}")
    st.caption(". ".join(parts) + ".")
    if envelope.fallback_reason:
        st.warning(f"Claude was not used: {envelope.fallback_reason}. This is a template answer.")


def _answer(envelope: Envelope) -> None:
    answer = envelope.answer
    st.markdown(f"**{_plain(answer.headline)}**")
    st.markdown(_plain(answer.summary))
    _bullets("Key points", answer.key_points)
    _bullets("Risks", answer.risks)
    _bullets("Next steps", answer.next_steps)
    _provenance(envelope)


def _chat(assistant: Assistant) -> None:
    history: list[tuple[str, Envelope]] = st.session_state.setdefault("chat", [])
    picked = None
    for row in (EXAMPLES[:3], EXAMPLES[3:]):
        for column, example in zip(st.columns(3), row, strict=True):
            if column.button(example, width="stretch"):
                picked = example
    typed = st.chat_input("Ask about prices, margin, competitors, stock or a what-if",
                          max_chars=MAX_QUESTION)  # fmt: skip
    question = typed or picked
    if question:
        with st.spinner("Working on it"):
            previous = history[-1][1].question if history else None
            history.append((question, assistant.ask(question, previous)))
    for question, envelope in reversed(history):
        with st.chat_message("user", avatar=":material/person:"):
            st.markdown(_plain(question))
        with st.chat_message("assistant", avatar=":material/monitoring:"):
            _answer(envelope)


def _report(assistant: Assistant) -> None:
    if st.button("Write the weekly report", type="primary"):
        with st.spinner("Writing the report"):
            st.session_state["weekly"] = assistant.weekly_report()
    envelope = st.session_state.get("weekly")
    if envelope is None:
        st.caption("Covers performance, margin, competitors, recommendations and risks.")
        return
    report = envelope.answer
    st.subheader(_plain(report.headline))
    for title, body in (
        ("Performance", report.performance),
        ("Margin drivers", report.margin_drivers),
        ("Competitors", report.competitor_activity),
        ("Recommendations", report.recommendations),
    ):
        st.markdown(f"**{title}**\n\n{_plain(body)}")
    _bullets("Risks", report.risks)
    _bullets("Decisions needed", report.decisions_needed)
    _provenance(envelope)
    synthetic = " All data is synthetic." if ui.is_synthetic() else ""
    st.download_button(
        "Download report",
        f"{report.text()}\n\n{envelope.label}.{synthetic}\n",
        file_name="pricepilot_weekly_report.txt",
        icon=":material/download:",
    )


def render() -> None:
    """Draw the page."""
    assistant = get_assistant()
    note = (
        "Claude answers by calling a fixed set of read-only functions, and every figure is checked "
        "against their results."
        if assistant.live
        else "Offline mode: fixed rules read the question and fill a template with current "
        "figures. No AI model is used until an API key is set and AI is switched on."
    )
    ui.header("AI Pricing Assistant", note)
    ask, weekly = st.tabs(["Ask a question", "Weekly report"])
    with ask:
        _chat(assistant)
    with weekly:
        _report(assistant)
