import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.config import settings
from app.services import followup_generator, openai_client
from app.services.question_generator import parse_and_validate_questions
from app.services.rag_evaluator import parse_evaluation_response


def test_call_openai_json_mode_passes_expected_params():
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
    )

    with patch.object(openai_client, "get_openai_client", return_value=mock_client):
        result = openai_client.call_openai(
            "Return JSON",
            max_tokens=1024,
            json_mode=True,
            system_prompt="You are helpful.",
        )

    assert result == '{"ok": true}'
    mock_client.chat.completions.create.assert_called_once_with(
        model=settings.OPENAI_MODEL,
        messages=[
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Return JSON"},
        ],
        max_completion_tokens=1024,
        response_format={"type": "json_object"},
    )


def test_call_openai_omits_response_format_when_json_mode_false():
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="hello"))]
    )

    with patch.object(openai_client, "get_openai_client", return_value=mock_client):
        result = openai_client.call_openai("Hi", max_tokens=256, json_mode=False)

    assert result == "hello"
    call_kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert "response_format" not in call_kwargs
    assert call_kwargs["model"] == settings.OPENAI_MODEL
    assert call_kwargs["max_completion_tokens"] == 256


def test_parse_and_validate_questions_handles_object_and_array():
    sample_items = [
        {
            "type": "coding",
            "difficulty": "easy",
            "question_text": "Write add(a, b)",
            "test_cases": [{"input": "print(add(1, 2))", "expected": "3"}],
        },
        {
            "type": "theory",
            "difficulty": "easy",
            "question_text": "What is a stack?",
            "test_cases": None,
        },
    ]

    # Top-level JSON object (OpenAI json_mode)
    obj_raw = json.dumps({"questions": sample_items})
    parsed_obj = parse_and_validate_questions(obj_raw, "easy")
    assert len(parsed_obj) == 2
    assert parsed_obj[0]["id"] == "llm_0"
    assert parsed_obj[1]["id"] == "llm_1"

    # Legacy top-level JSON array wrapped in markdown code fences
    arr_raw = f"```json\n{json.dumps(sample_items)}\n```"
    parsed_arr = parse_and_validate_questions(arr_raw, "easy")
    assert len(parsed_arr) == 2
    assert parsed_arr[0]["question_text"] == "Write add(a, b)"


def test_parse_evaluation_response_valid_and_fallback():
    valid = json.dumps(
        {
            "correctness": {"score": 20, "explanation": "Good"},
            "clarity": {"score": 20, "explanation": "Clear"},
            "depth": {"score": 18, "explanation": "Solid"},
            "conceptual_understanding": {"score": 22, "explanation": "Strong"},
            "total_score": 80,
            "overall_feedback": "Well done.",
            "improvement_suggestions": "Add edge cases.",
            "followups": [],
        }
    )
    parsed = parse_evaluation_response(valid)
    assert parsed["total_score"] == 80
    assert parsed["followups"] == []

    fallback = parse_evaluation_response("not valid json")
    assert fallback["total_score"] == 0
    assert fallback["followups"] == []


def test_generate_followup_questions_parses_object_response():
    evaluation = {
        "total_score": 60,
        "correctness": {"score": 10, "explanation": "Missing complexity analysis"},
        "clarity": {"score": 18, "explanation": "Clear"},
        "depth": {"score": 16, "explanation": "Okay"},
        "conceptual_understanding": {"score": 16, "explanation": "Okay"},
    }
    mock_raw = json.dumps(
        {"followups": ["What is the time complexity of your approach?"]}
    )

    with patch.object(followup_generator, "call_openai", return_value=mock_raw):
        questions = followup_generator.generate_followup_questions(
            original_question="Explain quicksort.",
            user_answer="It sorts by picking a pivot.",
            evaluation=evaluation,
        )

    assert questions == ["What is the time complexity of your approach?"]
