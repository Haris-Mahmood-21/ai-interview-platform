import json
import random
import re

from sqlalchemy.orm import Session

from app.models.attempt import Attempt
from app.models.generated_paper import GeneratedPaper
from app.models.resume_profile import ResumeProfile
from app.services.openai_client import call_openai

CODING_COUNT = 2
THEORY_COUNT = 3

DOMAIN_LABELS = {
    "dsa": "Data Structures and Algorithms",
    "oop": "Object-Oriented Programming",
    "ml": "Machine Learning",
    "react": "React and Frontend Development",
}

def get_user_difficulty(db: Session, user_id: int, category: str) -> str:
    """
    Determine appropriate difficulty based on recent performance.
    Returns: 'easy', 'medium', or 'hard'
    """
    recent = (
        db.query(Attempt)
        .filter(
            Attempt.user_id == user_id,
            Attempt.category == category,
        )
        .order_by(Attempt.date.desc())
        .limit(3)
        .all()
    )

    if not recent:
        return "easy"  # first time — start easy

    avg = sum(a.total_score for a in recent) / len(recent)

    if avg >= 78:
        return "hard"
    elif avg >= 55:
        return "medium"
    else:
        return "easy"


def get_already_seen_questions(db: Session, user_id: int) -> list[str]:
    """
    Return a list of question texts the user has already been asked.
    Used to tell OpenAI what NOT to generate.
    """
    papers = (
        db.query(GeneratedPaper)
        .filter(GeneratedPaper.user_id == user_id)
        .order_by(GeneratedPaper.created_at.desc())
        .limit(10)
        .all()
    )

    seen = []
    for paper in papers:
        try:
            data = json.loads(paper.questions_json)
            # questions_json now stores full question objects
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and "question_text" in item:
                        seen.append(item["question_text"][:80])
        except (json.JSONDecodeError, TypeError):
            pass

    return seen[:15]  # limit prompt size


def build_generation_prompt(
    domain: str,
    difficulty: str,
    skills: list[str],
    projects: list[dict],
    seen_questions: list[str],
    mode: str,
) -> str:
    domain_label = DOMAIN_LABELS.get(domain, domain)

    # Build personalization context
    if mode == "resume" and (skills or projects):
        skills_str = ", ".join(skills[:12]) if skills else "not specified"
        projects_str = "\n".join([
            f"- {p.get('title', '')}: {p.get('description', '')[:100]}"
            for p in projects[:4]
        ]) if projects else "not specified"
        personalization = f"""
CANDIDATE PROFILE:
Skills: {skills_str}
Projects:
{projects_str}

Make questions directly relevant to their background.
"""
    else:
        personalization = f"""
Generate standard {difficulty} difficulty questions for {domain_label}.
"""

    # Build avoid list
    if seen_questions:
        avoid = "\n".join([f"- {q}" for q in seen_questions[:10]])
        avoid_block = f"""
IMPORTANT — Do NOT generate questions similar to these already-asked ones:
{avoid}
"""
    else:
        avoid_block = ""

    return f"""You are a senior software engineer creating a technical interview for a junior/mid-level candidate.

DOMAIN: {domain_label}
DIFFICULTY: {difficulty}
{personalization}
{avoid_block}

Generate exactly {CODING_COUNT + THEORY_COUNT} interview questions:
- {CODING_COUNT} coding questions (type: "coding")
- {THEORY_COUNT} theory/conceptual questions (type: "theory")

Requirements for coding questions:
- Must be solvable in Python in under 20 minutes
- In question_text, clearly specify the required function name, parameters, and return type with examples
- Set "test_cases" as a list of 3 test objects with "input" and "expected" fields
- CRITICAL for test cases:
  1. Do NOT define or implement the solution function inside "input". The candidate will write the function.
  2. The "input" string must ONLY set up input variables and print the function call.
     Example: "nums = [2, 7, 11, 15]\\ntarget = 9\\nprint(twoSum(nums, target))"
  3. The "expected" field must be the exact printed string output.
     Example: "[0, 1]"

Requirements for theory questions:
- Should test conceptual understanding, not memorization
- Should be answerable in 3-5 sentences by a junior engineer
- Set "test_cases" to null

Return ONLY a valid JSON object with a "questions" key containing the array of questions. No markdown, no explanation, no code blocks:
{{
  "questions": [
    {{
      "type": "coding",
      "difficulty": "{difficulty}",
      "question_text": "full question description specifying function name and signature",
      "test_cases": [
        {{"input": "nums = [1, 2, 3]\\nprint(solutionFunc(nums))", "expected": "6"}},
        {{"input": "nums = []\\nprint(solutionFunc(nums))", "expected": "0"}},
        {{"input": "nums = [5]\\nprint(solutionFunc(nums))", "expected": "5"}}
      ]
    }},
    {{
      "type": "theory",
      "difficulty": "{difficulty}",
      "question_text": "conceptual question",
      "test_cases": null
    }}
  ]
}}"""


def generate_questions_with_llm(
    db: Session,
    user_id: int,
    domain: str,
    mode: str,
) -> tuple[list[dict], str]:
    """
    Core function: ask OpenAI to generate a full interview paper.
    Returns a validated list of question dicts.
    """
    # Determine difficulty from past performance
    difficulty = get_user_difficulty(db, user_id, domain)

    # Get questions to avoid
    seen_questions = get_already_seen_questions(db, user_id)

    # Get resume profile if resume mode
    skills, projects = [], []
    if mode == "resume":
        profile = (
            db.query(ResumeProfile)
            .filter(ResumeProfile.user_id == user_id)
            .first()
        )
        if profile:
            skills = json.loads(profile.extracted_skills or "[]")
            projects = json.loads(profile.extracted_projects or "[]")

    # Build and send prompt
    prompt = build_generation_prompt(
        domain=domain,
        difficulty=difficulty,
        skills=skills,
        projects=projects,
        seen_questions=seen_questions,
        mode=mode,
    )

    raw = call_openai(
        prompt,
        max_tokens=8192,
        json_mode=True,
    )

    # Parse and validate
    questions = parse_and_validate_questions(raw, difficulty)

    # If LLM fails, raise clearly
    if not questions:
        raise ValueError(
            "Failed to generate questions. Please try again."
        )

    return questions, difficulty


def parse_and_validate_questions(raw: str, difficulty: str) -> list[dict]:
    """
    Parse OpenAI response into validated question list.
    Handles JSON objects ({"questions": [...]}) and raw arrays ([...]),
    as well as common formatting issues and markdown wrappers.
    """
    try:
        clean = re.sub(r"```json|```", "", raw).strip()

        try:
            data = json.loads(clean)
        except json.JSONDecodeError:
            obj_start, obj_end = clean.find("{"), clean.rfind("}")
            arr_start, arr_end = clean.find("["), clean.rfind("]")

            has_obj = obj_start != -1 and obj_end > obj_start
            has_arr = arr_start != -1 and arr_end > arr_start

            if has_obj and (not has_arr or obj_start < arr_start):
                clean = clean[obj_start : obj_end + 1]
            elif has_arr:
                clean = clean[arr_start : arr_end + 1]

            data = json.loads(clean)

        if isinstance(data, dict):
            if isinstance(data.get("questions"), list):
                data = data["questions"]
            else:
                data = next(
                    (v for v in data.values() if isinstance(v, list)),
                    [],
                )

        if not isinstance(data, list):
            return []

        validated = []
        for q in data:
            if not isinstance(q, dict):
                continue
            if not q.get("question_text", "").strip():
                continue
            if q.get("type") not in ("coding", "theory"):
                continue

            validated.append({
                "type": q["type"],
                "difficulty": q.get("difficulty", difficulty),
                "question_text": q["question_text"].strip(),
                "test_cases": q.get("test_cases"),
                "source": "ai_generated",
            })

        # Ensure we have the right mix
        coding = [q for q in validated if q["type"] == "coding"]
        theory = [q for q in validated if q["type"] == "theory"]

        # Take up to the counts we need
        result = coding[:CODING_COUNT] + theory[:THEORY_COUNT]

        # Assign clean, sequential string IDs
        for idx, q in enumerate(result):
            q["id"] = f"llm_{idx}"

        return result

    except (json.JSONDecodeError, ValueError, KeyError):
        return []


def save_paper(
    db: Session,
    user_id: int,
    questions: list[dict],
    mode: str,
    difficulty: str,
) -> GeneratedPaper:
    """Save the generated paper to DB for history and repeat-avoidance."""
    paper = GeneratedPaper(
        user_id=user_id,
        source=mode,
        # Store full question objects so we can show history
        # and avoid repeats in future sessions
        questions_json=json.dumps(questions),
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)
    return paper


def get_general_paper(db: Session, user_id: int, category: str) -> dict:
    questions, difficulty = generate_questions_with_llm(
        db=db,
        user_id=user_id,
        domain=category,
        mode="general",
    )

    paper = save_paper(db, user_id, questions, "general", difficulty)

    return {
        "paper_id": paper.id,
        "source": "general",
        "category": category,
        "difficulty": difficulty,
        "questions": questions,
    }


def get_resume_paper(
    db: Session,
    user_id: int,
    category: str | None = None,
) -> dict:
    profile = (
        db.query(ResumeProfile)
        .filter(ResumeProfile.user_id == user_id)
        .first()
    )
    if not profile:
        raise ValueError(
            "No resume found. Please upload your resume first."
        )

    skills = json.loads(profile.extracted_skills or "[]")
    projects = json.loads(profile.extracted_projects or "[]")

    if not skills and not projects:
        raise ValueError(
            "Could not extract enough information from your resume."
        )

    # If no category provided, infer domain from profile
    if not category:
        category = infer_domain_from_profile(skills, projects)

    questions, difficulty = generate_questions_with_llm(
        db=db,
        user_id=user_id,
        domain=category,
        mode="resume",
    )

    paper = save_paper(db, user_id, questions, "resume", difficulty)

    return {
        "paper_id": paper.id,
        "source": "resume",
        "category": category,
        "difficulty": difficulty,
        "questions": questions,
        "domain_inferred": True,
    }

DOMAIN_KEYWORDS = {
    "react": [
        "react", "next.js", "nextjs", "frontend", "front-end", "vue",
        "angular", "javascript", "typescript", "html", "css", "tailwind",
        "redux", "node.js", "nodejs",
    ],
    "ml": [
        "machine learning", "ml", "deep learning", "ai", "data science",
        "tensorflow", "pytorch", "scikit", "nlp", "computer vision",
        "pandas", "numpy", "neural network",
    ],
    "oop": [
        "java", "c++", "c#", "oop", "object-oriented", "object oriented",
        "design patterns", "spring", ".net", "dotnet",
    ],
}


def _build_domain_keyword_pattern(kw: str) -> re.Pattern:
    escaped = re.escape(kw)
    if kw.replace(" ", "").isalnum():
        return re.compile(rf"\b{escaped}\b", re.IGNORECASE)
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)


DOMAIN_KEYWORD_PATTERNS = {
    domain: [_build_domain_keyword_pattern(kw) for kw in keywords]
    for domain, keywords in DOMAIN_KEYWORDS.items()
}


def infer_domain_from_profile(
    skills: list[str],
    projects: list[dict],
) -> str:
    """
    Pick the most relevant domain based on resume keywords.

    This used to make an extra LLM call just to choose one of 4 fixed
    categories — replaced with simple keyword matching so paper generation
    doesn't pay for a second round-trip to the LLM.
    """
    text = " ".join(skills)
    text += " " + " ".join(
        f"{p.get('title', '')} {p.get('description', '')}" for p in projects
    )

    scores = {domain: 0 for domain in DOMAIN_KEYWORDS}
    for domain, patterns in DOMAIN_KEYWORD_PATTERNS.items():
        for pat in patterns:
            if pat.search(text):
                scores[domain] += 1

    best_domain = max(scores, key=lambda d: scores[d])
    if scores[best_domain] > 0:
        return best_domain

    return "dsa"  # default — most common for general software engineers