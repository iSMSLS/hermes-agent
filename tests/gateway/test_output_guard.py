from gateway.output_guard import repetitive_degeneration_reason, replacement_notice


def test_repetitive_degeneration_detects_minimax_chinese_loop():
    text = "Riskinstrumente" + ("叠加" * 500) + "_lowEdge"

    reason = repetitive_degeneration_reason(text)

    assert reason is not None
    assert "approximately" in reason


def test_repetitive_degeneration_allows_normal_repeated_terms():
    text = "\n".join(["- Riskinstrumente: OK", "- HWM: OK", "- Direction: OK"] * 20)

    assert repetitive_degeneration_reason(text) is None


def test_replacement_notice_is_short_and_german():
    notice = replacement_notice("repeated unit '叠加' approximately 500x")

    assert "Model-Output wurde verworfen" in notice
    assert len(notice) < 500
