import json
import re

from typing import Any

from app.services.openai_client import call_openai

# Score thresholds
NO_FOLLOWUP_THRESHOLD = 80    # excellent answer — no follow-up needed
ONE_FOLLOWUP_THRESHOLD = 55   # decent answer — one targeted follow-up
# below 60 → two follow-ups

# Per-criterion threshold — below this score, the criterion is "weak"
WEAK_CRITERION_THRESHOLD = 13


def should_ask_followup(evaluation: dict) -> tuple[bool, int]:
    """
    Decide whether to ask follow-up questions and how many.

    Returns (should_ask: bool, count: int)
    """
    total = evaluation.get("total_score", 0)

    if total >= NO_FOLLOWUP_THRESHOLD:
        return False, 0
    elif total >= ONE_FOLLOWUP_THRESHOLD:
        return True, 1
    else:
        return True, 2


def get_weak_criteria(evaluation: dict) -> list[dict[str, Any]]:
    """
    Return a list of criteria where the candidate scored below threshold.
    Ordered from weakest to strongest so we probe the worst gap first.
    """
    criteria = ["correctness", "clarity", "depth", "conceptual_understanding"]
    scores = []

    for criterion in criteria:
        data = evaluation.get(criterion, {})
        if isinstance(data, dict):
            score = data.get("score", 25)
            explanation = data.get("explanation", "")
            scores.append((criterion, score, explanation))

    # Sort by score ascending — weakest first
    scores.sort(key=lambda x: x[1])

    return [
        {
            "criterion": c,
            "score": s,
            "explanation": e,
        }
        for c, s, e in scores
        if s < WEAK_CRITERION_THRESHOLD
    ]


def build_followup_prompt(
    original_question: str,
    user_answer: str,
    weak_criteria: list[dict],
    count: int,
) -> str:
    """Build a targeted prompt based on specifically what was weak."""

    if weak_criteria:
        # Describe each weak area with its explanation so OpenAI
        # generates questions that directly target the gap
        weak_summary = "\n".join([
            f"- {w['criterion'].replace('_', ' ').title()} "
            f"(score {w['score']}/25): {w['explanation']}"
            for w in weak_criteria[:count]
        ])
        targeting_instruction = f"""The candidate was specifically weak in these areas:
{weak_summary}

Your follow-up questions MUST directly probe these weak areas."""
    else:
        # Score was moderate overall — dig deeper into the topic generally
        targeting_instruction = (
            "The answer was correct but lacked depth. "
            "Ask questions that probe deeper understanding of the topic."
        )

    return f"""You are a senior software engineer conducting a technical interview.

The candidate just answered this question:
QUESTION: {original_question}

THEIR ANSWER: {user_answer}

{targeting_instruction}

Generate exactly {count} follow-up question{"s" if count > 1 else ""} that:
1. Are specific to what the candidate said (or failed to say)
2. Feel natural — like a real interviewer following up
3. Cannot be answered with yes or no
4. Progress from their answer rather than starting over

Return ONLY a valid JSON object with a "followups" key containing an array of strings. No explanation, no markdown, no extra text:
{{"followups": ["question 1"{', "question 2"' if count > 1 else ""}]}}"""


def generate_followup_questions(
    original_question: str,
    user_answer: str,
    evaluation: dict,
) -> list[str]:
    """
    Intelligently decide whether and what follow-up questions to ask.

    Returns an empty list if the answer was strong enough.
    Returns 1-2 targeted questions otherwise.
    """

    # Step 1: Decide if follow-ups are needed at all
    should_ask, count = should_ask_followup(evaluation)

    if not should_ask:
        return []  # great answer — no follow-up

    # Step 2: Find specifically what was weak
    weak_criteria = get_weak_criteria(evaluation)

    # Step 3: Build targeted prompt
    prompt = build_followup_prompt(
        original_question=original_question,
        user_answer=user_answer,
        weak_criteria=weak_criteria,
        count=count,
    )

    # Step 4: Call OpenAI
    raw = call_openai(
        prompt,
        max_tokens=2048,
        json_mode=True,
    )

    # Step 5: Parse response
    try:
        clean = re.sub(r"```json|```", "", raw).strip()
        try:
            parsed = json.loads(clean)
        except json.JSONDecodeError:
            obj_start, obj_end = clean.find("{"), clean.rfind("}")
            arr_start, arr_end = clean.find("["), clean.rfind("]")

            has_obj = obj_start != -1 and obj_end > obj_start
            has_arr = arr_start != -1 and arr_end > arr_start

            if has_obj and (not has_arr or obj_start < arr_start):
                clean = clean[obj_start : obj_end + 1]
            elif has_arr:
                clean = clean[arr_start : arr_end + 1]

            parsed = json.loads(clean)

        if isinstance(parsed, dict):
            if isinstance(parsed.get("followups"), list):
                questions = parsed["followups"]
            else:
                questions = next(
                    (v for v in parsed.values() if isinstance(v, list)),
                    [],
                )
        else:
            questions = parsed

        if isinstance(questions, list):
            return [q for q in questions if isinstance(q, str)][:count]
    except (json.JSONDecodeError, ValueError):
        pass

    # Fallback — only if parsing fails
    return ["Can you walk me through your reasoning in more detail?"]