from app.services.work_phases import append_phases_by_label, compute_progress_percent


def test_append_phases_by_label_adds_in_order_and_skips_existing():
    existing = [{"id": "a", "key": "permits", "label": "Permits", "done": True, "sort": 0}]
    phases, added = append_phases_by_label(existing, ["Order materials", "permits ", "Demo", ""])
    assert added == 2
    assert [p["label"] for p in phases] == ["Permits", "Order materials", "Demo"]
    assert [p["sort"] for p in phases] == [0, 1, 2]
    # Existing phase keeps its state; new ones start undone.
    assert phases[0]["done"] is True
    assert phases[1]["done"] is False and phases[2]["done"] is False
    assert compute_progress_percent(phases) == 33


def test_append_phases_by_label_dedupes_within_selection():
    phases, added = append_phases_by_label(None, ["Demo", "demo", "Demo "])
    assert added == 1
    assert [p["label"] for p in phases] == ["Demo"]


def test_append_phases_by_label_nothing_new():
    existing = [{"id": "a", "key": "demo", "label": "Demo", "done": False, "sort": 0}]
    phases, added = append_phases_by_label(existing, ["Demo"])
    assert added == 0
    assert len(phases) == 1
