"""Question-type registry parity and content-node contract (Phase B).

The admin panel and the API keep two copies of the catalogue data. These tests
are the single place that proves they agree, that every declared node has a PDF
renderer, and that the semantic kinds still map onto the six API buckets.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.models.exam_management import QUESTION_TYPES
from app.modules.exam_management import pdf_renderer
from app.modules.exam_management.question_types import (
    CATALOGUE,
    EDUCATION_LEVELS,
    QUESTION_CATEGORIES,
    QUESTION_KIND_IDS,
    derive_kind_from_api,
    is_known_kind,
    normalise_kind,
    validate_content_kind,
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _admin_panel() -> Path | None:
    candidate = _repo_root() / "IntelliAttend-AdminPanel"
    return candidate if candidate.exists() else None


def _catalog_path() -> Path:
    panel = _admin_panel()
    if panel is None:
        pytest.skip("admin panel checkout is not present")
    return panel / "src/features/exam-management/design/questionTypes.catalog.ts"


def _ts_catalogue() -> list[dict]:
    text = _catalog_path().read_text(encoding="utf-8")
    match = re.search(
        r"export const QUESTION_TYPE_CATALOGUE[^=]*=\s*(\[.*?\n\])", text, re.S
    )
    assert match, "the TypeScript catalogue array could not be located"
    return json.loads(match.group(1))


def _ts_node_names() -> list[str]:
    panel = _admin_panel()
    if panel is None:
        pytest.skip("admin panel checkout is not present")
    text = (
        panel / "src/features/exam-management/design/contentNodes.ts"
    ).read_text(encoding="utf-8")
    match = re.search(r"IA_NODE_NAMES = \[(.*?)\]", text, re.S)
    assert match, "IA_NODE_NAMES could not be located"
    names = re.findall(r"'([^']+)'", match.group(1))
    assert names
    return names


def test_the_two_catalogues_are_identical():
    assert _ts_catalogue() == CATALOGUE


def test_every_kind_maps_to_a_real_api_type():
    seen: set[str] = set()
    for entry in CATALOGUE:
        kind = entry["id"]
        assert kind not in seen, f"duplicate question kind {kind}"
        seen.add(kind)
        assert entry["apiType"] in QUESTION_TYPES
        assert isinstance(entry["defaultMarks"], int) and entry["defaultMarks"] > 0
        assert entry["category"] in QUESTION_CATEGORIES
        assert set(entry["levels"]).issubset(set(EDUCATION_LEVELS))
        assert entry["levels"], f"{kind} has no education levels"
        assert isinstance(entry["keywords"], list) and entry["keywords"]


def test_registry_ids_and_legacy_mapping():
    assert QUESTION_KIND_IDS == {entry["id"] for entry in CATALOGUE}
    assert normalise_kind("mcq") == "mcq_single"
    assert normalise_kind("mcq_single") == "mcq_single"
    assert normalise_kind("not-a-thing") is None
    assert is_known_kind("mcq")
    assert is_known_kind("fill_blanks")
    assert not is_known_kind("bogus")

    assert derive_kind_from_api("mcq") == "mcq_single"
    assert derive_kind_from_api("descriptive", "practical") == "practical"
    assert derive_kind_from_api("short_answer") == "short_answer"
    assert derive_kind_from_api("long_answer") == "long_answer"
    assert derive_kind_from_api("numerical") == "numerical"
    assert derive_kind_from_api("descriptive") == "descriptive"


def test_unknown_explicit_kind_is_rejected_but_absent_is_allowed():
    assert validate_content_kind({"type": "doc", "content": []}) is None
    assert (
        validate_content_kind(
            {"type": "doc", "content": [], "_ia": {"kind": "mcq"}}
        )
        is None
    )
    assert (
        validate_content_kind(
            {"type": "doc", "content": [], "_ia": {"kind": "fill_blanks"}}
        )
        is None
    )
    assert (
        validate_content_kind(
            {"type": "doc", "content": [], "_ia": {"kind": "mystery_kind"}}
        )
        == "mystery_kind"
    )


def test_every_declared_node_has_a_pdf_renderer():
    for name in _ts_node_names():
        rendered = pdf_renderer._render_node({"type": name, "attrs": {}}, {})
        assert "Unsupported content" not in rendered, name


def test_every_declared_node_is_registered_in_the_editor():
    panel = _admin_panel()
    if panel is None:
        pytest.skip("admin panel checkout is not present")
    text = (
        panel / "src/features/exam-management/components/paper/docExtensions.ts"
    ).read_text(encoding="utf-8")
    for name in _ts_node_names():
        registered = f"iaNode('{name}'" in text or f"name: '{name}'" in text
        assert registered, f"{name} is not registered in docExtensions"


def test_blank_renders_a_visible_dotted_span():
    html = pdf_renderer._render_node(
        {
            "type": "iaBlank",
            "attrs": {"style": "dots", "width_mm": 35, "hint": "answer"},
        },
        {},
    )
    assert "ia-blank" in html
    assert "min-width" in html
    assert "answer" in html


def test_matching_renders_both_columns_and_an_answer_gap():
    html = pdf_renderer._render_node(
        {
            "type": "iaMatching",
            "attrs": {
                "left_heading": "Column A",
                "right_heading": "Column B",
                "left": [{"text": "Sun"}, {"text": "Moon"}],
                "right": [{"text": "Day"}, {"text": "Night"}],
            },
        },
        {},
    )
    assert 'class="ia-matching"' in html
    assert "Sun" in html and "Night" in html
    assert "ia-match-answer" in html
    # The middle (answer) column is kept for the three-column layout but its
    # header no longer prints the word "Answer".
    assert ">Answer<" not in html


def test_empty_parent_question_is_skipped_in_flowing_layout():
    empty = {"type": "doc", "content": [{"type": "paragraph"}]}
    html = pdf_renderer._render_question(
        {"content_json": empty, "marks": 0},
        number="5",
        depth=0,
        has_children=True,
        src_map={},
    )
    assert html == ""

    body = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Passage"}]}
        ],
    }
    rendered = pdf_renderer._render_question(
        {"content_json": body, "marks": 0},
        number="5",
        depth=0,
        has_children=True,
        src_map={},
    )
    assert "Passage" in rendered


def test_ordering_renders_boxes_and_items():
    html = pdf_renderer._render_node(
        {
            "type": "iaOrdering",
            "attrs": {"items": [{"text": "First"}, {"text": "Second"}]},
        },
        {},
    )
    assert "ia-ordering" in html
    assert html.count("ia-order-box") == 2
    assert "Second" in html


def test_picture_grid_renders_images_and_visible_placeholders():
    with_image = pdf_renderer._render_node(
        {
            "type": "iaPictureGrid",
            "attrs": {
                "columns": 2,
                "item_height_mm": 30,
                "items": [
                    {"artifact_id": "a1", "caption": "Cat"},
                    {"artifact_id": None, "caption": "Dog"},
                ],
            },
        },
        {"a1": "data:image/png;base64,AAAA"},
    )
    assert 'class="ia-picture-grid"' in with_image
    assert "data:image/png;base64,AAAA" in with_image
    assert "Cat" in with_image
    # A missing picture is a visible placeholder, never an empty cell.
    assert "[picture]" in with_image

    without_map = pdf_renderer._render_node(
        {
            "type": "iaPictureGrid",
            "attrs": {"items": [{"artifact_id": "a2", "caption": "Cow"}]},
        },
        {},
    )
    assert "[picture]" in without_map


def test_label_diagram_renders_markers_and_bank():
    html = pdf_renderer._render_node(
        {
            "type": "iaLabelDiagram",
            "attrs": {
                "artifact_id": "d1",
                "labels": [
                    {"x": 20, "y": 30, "text": "Leaf"},
                    {"x": 70, "y": 60, "text": "Stem"},
                ],
                "show_bank": True,
            },
        },
        {"d1": "data:image/png;base64,BBBB"},
    )
    assert 'class="ia-label-diagram"' in html
    assert html.count("ia-label-marker") == 2
    assert "Leaf" in html and "Stem" in html


def test_collect_image_sources_includes_grids_labels_and_options():
    questions = [
        {
            "content_json": {
                "type": "doc",
                "content": [
                    {"type": "iaPictureGrid", "attrs": {"items": [{"artifact_id": "p1"}]}},
                    {"type": "iaLabelDiagram", "attrs": {"artifact_id": "d1"}},
                    {"type": "iaStimulus", "attrs": {"artifact_id": "s1"}},
                ],
            },
            "options_json": [{"text": "A"}, {"artifact_id": "o1"}],
        }
    ]
    found = pdf_renderer.collect_image_sources(questions)
    assert {"p1", "d1", "s1", "o1"}.issubset(found)


# ── Phase C nodes ──────────────────────────────────────────────────────


def test_trace_row_repeats_its_text():
    html = pdf_renderer._render_node(
        {"type": "iaTraceRow", "attrs": {"text": "A a", "repeats": 3, "guide": "dotted"}},
        {},
    )
    assert "ia-trace-row" in html
    assert html.count("A a") == 3


def test_draw_frame_and_answer_box_render_bordered_areas():
    draw = pdf_renderer._render_node(
        {"type": "iaDrawFrame", "attrs": {"height_mm": 60, "background": "grid", "label": "Colour"}},
        {},
    )
    assert "ia-draw-frame" in draw
    assert "60mm" in draw
    assert "Colour" in draw

    box = pdf_renderer._render_node(
        {"type": "iaAnswerBox", "attrs": {"height_mm": 50, "guide": "dots", "label": "Working"}},
        {},
    )
    assert "ia-answer-box" in box
    assert "50mm" in box
    assert "Working" in box


def test_answer_lines_render_label_and_ruled_state():
    ruled = pdf_renderer._render_node(
        {"type": "iaAnswerLines", "attrs": {"lines": 4, "spacing_mm": 8, "label": "Answer"}},
        {},
    )
    assert ruled.count('class="answer-line"') == 4
    assert "Answer" in ruled

    unruled = pdf_renderer._render_node(
        {"type": "iaAnswerLines", "attrs": {"lines": 2, "ruled": False}},
        {},
    )
    assert "ia-answer-lines-unruled" in unruled


def test_stimulus_renders_title_image_and_children():
    html = pdf_renderer._render_node(
        {
            "type": "iaStimulus",
            "attrs": {"title": "Read the passage", "artifact_id": "stim-1", "columns": 2},
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Once upon a time."}]}
            ],
        },
        {"stim-1": "data:image/png;base64,AAAA"},
    )
    assert "ia-stimulus" in html
    assert "Read the passage" in html
    assert "data:image/png;base64,AAAA" in html
    assert "Once upon a time." in html
    assert "column-count:2" in html


def test_page_break_emits_a_break_rule():
    html = pdf_renderer._render_node({"type": "iaPageBreak", "attrs": {}}, {})
    assert "ia-page-break" in html
