import json
import os
import re
import random
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from database import SessionLocal, WikiQuiz

# Try importing LangChain models (optional)
try:
    from langchain_google_genai import ChatGoogleGenerativeAI
except ImportError:
    ChatGoogleGenerativeAI = None
try:
    from langchain_openai import ChatOpenAI
except ImportError:
    ChatOpenAI = None

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

router = APIRouter(prefix="/wiki-quizzes", tags=["wiki-quizzes"])

# Configuration
WIKI_PROVIDER_ORDER = [
    p.strip().lower()
    for p in os.getenv("WIKI_PROVIDER_ORDER", "openai,gemini,fallback").split(",")
    if p.strip()
]


class GenerateQuizRequest(BaseModel):
    url: str
    question_count: int = Field(default=7, ge=5, le=10)
    use_cache: bool = True
    save_raw_html: bool = True


# ---------- Validation & Extraction ----------
def _validate_wikipedia_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(status_code=400, detail="URL must start with http:// or https://")
    if "wikipedia.org" not in (parsed.netloc or "").lower():
        raise HTTPException(status_code=400, detail="Only Wikipedia URLs are allowed")
    if "/wiki/" not in (parsed.path or ""):
        raise HTTPException(status_code=400, detail="Please provide a direct Wikipedia article URL")


def _extract_article_data(url: str) -> dict[str, Any]:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; WikiQuizBot/1.0)"}
    try:
        response = requests.get(url, headers=headers, timeout=20)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch URL: {exc}") from exc

    soup = BeautifulSoup(response.text, "html.parser")
    content = soup.select_one("div.mw-parser-output")
    if content is None:
        raise HTTPException(status_code=400, detail="Could not parse article content")

    # Remove unwanted elements
    for bad in content.select("table, style, script, sup.reference, div.reflist, ul.gallery"):
        bad.decompose()

    title = (soup.select_one("#firstHeading") or soup.select_one("h1"))
    title_text = title.get_text(" ", strip=True) if title else "Wikipedia Article"

    # Extract summary (first two substantial paragraphs)
    summary_parts = []
    for p in content.select("p"):
        text = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if len(text) > 80:
            summary_parts.append(text)
        if len(summary_parts) >= 2:
            break
    summary = " ".join(summary_parts)[:1000]

    # Extract section headings
    sections = []
    for heading in content.select("h2 .mw-headline"):
        section = heading.get_text(" ", strip=True)
        if section and section.lower() not in {"references", "external links", "notes"}:
            sections.append(section)

    # Extract main body text
    paragraph_text = []
    for p in content.select("p"):
        text = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if len(text) >= 60:
            paragraph_text.append(text)
    body_text = "\n".join(paragraph_text)[:16000]

    # Extract key entities (simple regex)
    key_entities = _extract_key_entities(f"{title_text}. {summary}. {body_text}")

    return {
        "url": url,
        "title": title_text,
        "summary": summary,
        "sections": sections[:20],
        "body_text": body_text,
        "raw_html": response.text,
        "key_entities": key_entities,
    }


def _extract_key_entities(text: str) -> dict[str, list[str]]:
    candidates = re.findall(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})\b", text)
    deduped = []
    seen = set()
    for c in candidates:
        key = c.lower()
        if key in seen or len(c) < 3:
            continue
        seen.add(key)
        deduped.append(c)

    people, organizations, locations = [], [], []
    org_markers = {"University", "Institute", "Company", "Inc", "Ltd", "Park", "Laboratory"}
    loc_markers = {"Kingdom", "States", "India", "Europe", "London", "Paris", "Germany", "China", "Japan"}

    for item in deduped:
        if any(marker in item for marker in org_markers):
            organizations.append(item)
        elif any(marker in item for marker in loc_markers):
            locations.append(item)
        elif len(item.split()) >= 2:
            people.append(item)

    return {
        "people": people[:10],
        "organizations": organizations[:10],
        "locations": locations[:10],
    }


# ---------- Prompt ----------
WIKI_QUIZ_PROMPT = """
You are a senior university examiner. Based ONLY on the provided Wikipedia article, generate {question_count} high-quality multiple-choice questions.

Follow the exact format of the examples below. Each question must have four options (A, B, C, D), one correct answer, and a short explanation. The correct answer must be written as "Letter. Full option text".

Examples:
Question: What is the primary purpose of modulation in a communication system?
Options:
A. To reduce signal frequency
B. To increase antenna size
C. To enable long-distance transmission and avoid signal mixing
D. To convert electrical signals into sound
Answer: C. To enable long-distance transmission and avoid signal mixing
Explanation: Modulation increases communication range and prevents mixing of baseband signals.

Question: Which component of a communication system converts non-electrical signals into electrical signals?
Options:
A. Receiver
B. Input transducer
C. Communication channel
D. Destination
Answer: B. Input transducer
Explanation: The input transducer converts sound or light signals into electrical signals for transmission.

Now, using the Wikipedia article below, generate {question_count} new questions. Output valid JSON only with this structure:

{{
  "quiz": [
    {{
      "question": "string",
      "options": ["string", "string", "string", "string"],
      "answer": "string (exact option text with letter prefix)",
      "difficulty": "easy|medium|hard",
      "explanation": "string"
    }}
  ],
  "related_topics": ["string", ...]
}}

Article details:
Title: {title}
Summary: {summary}
Sections: {sections}

Article content:
{content}
"""


# ---------- JSON Extraction ----------
def _extract_json_from_text(text: str) -> dict[str, Any] | None:
    text = text.strip()
    if not text:
        return None
    # Try full parse
    try:
        return json.loads(text)
    except Exception:
        pass

    # Try to extract JSON object
    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            return json.loads(match.group(0))
        except Exception:
            pass
    return None


def _extract_plain_answer(answer_str: str) -> str:
    """Convert 'A. text' to 'text'."""
    match = re.match(r'^[A-D]\.\s*(.*)', answer_str)
    if match:
        return match.group(1).strip()
    return answer_str


# ---------- LLM Calls ----------
def _generate_with_openai(article: dict[str, Any], question_count: int) -> dict[str, Any] | None:
    if ChatOpenAI is None:
        return None
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None

    model = os.getenv("OPENAI_MODEL", "gpt-3.5-turbo").strip()
    prompt = WIKI_QUIZ_PROMPT.format(
        question_count=question_count,
        title=article["title"],
        summary=article["summary"],
        sections=", ".join(article["sections"]),
        content=article["body_text"][:14000]
    )

    try:
        llm = ChatOpenAI(
            model=model,
            temperature=0.2,
            timeout=90,
            api_key=api_key,
        )
        response = llm.invoke(prompt)
    except Exception as e:
        print(f"OpenAI error: {e}")
        return None

    content = getattr(response, "content", "") if response else ""
    return _extract_json_from_text(str(content))


def _generate_with_gemini(article: dict[str, Any], question_count: int) -> dict[str, Any] | None:
    if ChatGoogleGenerativeAI is None:
        return None
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        return None

    prompt = WIKI_QUIZ_PROMPT.format(
        question_count=question_count,
        title=article["title"],
        summary=article["summary"],
        sections=", ".join(article["sections"]),
        content=article["body_text"][:14000]
    )

    try:
        llm = ChatGoogleGenerativeAI(
            model="gemini-1.5-flash",
            temperature=0.2,
            google_api_key=api_key,
        )
        response = llm.invoke(prompt)
    except Exception as e:
        print(f"Gemini error: {e}")
        return None

    content = getattr(response, "content", "") if response else ""
    return _extract_json_from_text(str(content))


def _smart_fallback(article: dict[str, Any], question_count: int) -> dict[str, Any]:
    """Generate reasonable MCQs from article content when LLM fails, using distinct facts."""
    sentences = re.split(r'(?<=[.!?])\s+', article["body_text"])
    facts = []
    for s in sentences:
        s = s.strip()
        if 80 < len(s) < 300:
            facts.append(s)
    # Remove duplicates
    seen = set()
    unique_facts = []
    for f in facts:
        key = f.lower()[:100]
        if key not in seen:
            seen.add(key)
            unique_facts.append(f)

    if not unique_facts:
        unique_facts = [f"{article['title']} is a notable topic discussed in this article."]

    sections = article["sections"] or ["Overview", "History", "Impact", "Legacy"]
    quiz = []

    for i in range(min(question_count, len(unique_facts))):
        fact = unique_facts[i]
        section = sections[i % len(sections)]

        # Create distractors
        # Negation
        negated = re.sub(r'\b(is|are|was|were|has|have|had)\b', 'is not', fact, count=1)
        if negated == fact:
            negated = "The opposite of: " + fact
        # Change a key term
        words = fact.split()
        if len(words) > 5:
            changed = words.copy()
            changed[len(changed)//2] = "different"
            changed = " ".join(changed)
        else:
            changed = "This is not mentioned in the article."
        # Generic distractor
        generic = f"The article does not discuss {section} in relation to this."

        options = [fact, negated[:200], changed[:200], generic]
        random.shuffle(options)
        answer_text = fact

        quiz.append({
            "question": f"According to the article section '{section}', which statement is correct?",
            "options": options,
            "answer": answer_text,
            "difficulty": ["easy", "medium", "hard"][i % 3],
            "explanation": f"This is directly supported by the article: {fact}"
        })

    # If we need more questions than facts, repeat with variations
    while len(quiz) < question_count:
        i = len(quiz) % len(unique_facts)
        fact = unique_facts[i] + " (repeated)"
        section = sections[len(quiz) % len(sections)]
        negated = "The opposite of: " + fact
        changed = "A modified version of this statement."
        generic = "This is not supported."
        options = [fact, negated, changed, generic]
        random.shuffle(options)
        quiz.append({
            "question": f"Regarding the article section '{section}', which is accurate?",
            "options": options,
            "answer": fact,
            "difficulty": ["easy", "medium", "hard"][len(quiz) % 3],
            "explanation": f"This is based on article content."
        })

    related = sections[:5] + [article['title'], "Key concepts", "Historical context"]
    related = list(dict.fromkeys(related))[:8]
    return {"quiz": quiz[:question_count], "related_topics": related}


def _normalize_quiz_payload(payload: dict[str, Any], question_count: int) -> dict[str, Any]:
    """Convert various response formats into a consistent structure."""
    items = payload.get("quiz", []) if isinstance(payload, dict) else []
    related = payload.get("related_topics", []) if isinstance(payload, dict) else []

    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question", "")).strip()
        options = item.get("options", [])
        answer = _extract_plain_answer(str(item.get("answer", "")).strip())
        difficulty = str(item.get("difficulty", "medium")).lower().strip()
        explanation = str(item.get("explanation", "")).strip()

        # Basic validation
        if not question or not isinstance(options, list) or len(options) != 4:
            continue
        opt_clean = [str(x).strip() for x in options]
        if len(set(opt_clean)) < 2:
            continue

        # Ensure answer is in options
        if answer not in opt_clean:
            continue

        if difficulty not in {"easy", "medium", "hard"}:
            difficulty = "medium"
        if not explanation:
            explanation = "Based on the article content."

        normalized.append({
            "question": question,
            "options": opt_clean,
            "answer": answer,
            "difficulty": difficulty,
            "explanation": explanation,
        })
        if len(normalized) >= question_count:
            break

    # If still need more, supplement with smart fallback
    if len(normalized) < question_count:
        # Create a dummy article with the same title/sections for fallback
        dummy_article = {
            "title": "Wikipedia Article",
            "sections": ["Overview", "History", "Impact", "Legacy"],
            "body_text": " ".join([o.get("explanation", "") for o in normalized]) or "Article content."
        }
        fallback = _smart_fallback(dummy_article, question_count - len(normalized))
        normalized.extend(fallback["quiz"])

    # Clean related topics
    related_topics = [str(x).strip() for x in related if str(x).strip()]
    if not related_topics:
        related_topics = ["Key concepts", "Historical context", "Applications"]

    return {
        "quiz": normalized[:question_count],
        "related_topics": related_topics[:8]
    }


def _response_from_row(row: WikiQuiz) -> dict[str, Any]:
    quiz = json.loads(row.quiz_json)
    return {
        "id": row.id,
        "url": row.url,
        "title": row.title,
        "summary": row.summary,
        "key_entities": json.loads(row.key_entities_json),
        "sections": json.loads(row.sections_json),
        "quiz": quiz,
        "related_topics": json.loads(row.related_topics_json),
        "created_at": row.created_at.isoformat(),
        "question_count": len(quiz),
    }


# ---------- Endpoints ----------
@router.post("/generate")
def generate_wiki_quiz(payload: GenerateQuizRequest):
    _validate_wikipedia_url(payload.url)
    db = SessionLocal()
    try:
        # Check cache
        existing = db.query(WikiQuiz).filter(WikiQuiz.url == payload.url).first()
        if payload.use_cache and existing:
            cached = _response_from_row(existing)
            cached["provider_used"] = "cache"
            return cached

        # Extract article
        article = _extract_article_data(payload.url)

        # Try providers in order
        llm_payload = None
        provider_used = "none"
        for provider in WIKI_PROVIDER_ORDER:
            if provider == "openai":
                llm_payload = _generate_with_openai(article, payload.question_count)
                if llm_payload:
                    provider_used = "openai"
                    break
            elif provider == "gemini":
                llm_payload = _generate_with_gemini(article, payload.question_count)
                if llm_payload:
                    provider_used = "gemini"
                    break
            elif provider == "fallback":
                llm_payload = _smart_fallback(article, payload.question_count)
                provider_used = "fallback"
                break

        if not llm_payload:
            llm_payload = _smart_fallback(article, payload.question_count)
            provider_used = "fallback"

        normalized = _normalize_quiz_payload(llm_payload, payload.question_count)

        # Save to DB
        if existing:
            row = existing
        else:
            row = WikiQuiz(url=payload.url, created_at=datetime.utcnow())

        row.title = article["title"]
        row.summary = article["summary"]
        row.key_entities_json = json.dumps(article["key_entities"])
        row.sections_json = json.dumps(article["sections"])
        row.quiz_json = json.dumps(normalized["quiz"])
        row.related_topics_json = json.dumps(normalized["related_topics"])
        row.raw_html = article["raw_html"] if payload.save_raw_html else None

        db.add(row)
        db.commit()
        db.refresh(row)

        response = _response_from_row(row)
        response["provider_used"] = provider_used
        return response
    finally:
        db.close()


@router.get("/history")
def get_quiz_history():
    db = SessionLocal()
    try:
        rows = db.query(WikiQuiz).order_by(WikiQuiz.created_at.desc()).all()
        result = []
        for row in rows:
            quiz = json.loads(row.quiz_json)
            result.append({
                "id": row.id,
                "url": row.url,
                "title": row.title,
                "created_at": row.created_at.isoformat(),
                "question_count": len(quiz),
            })
        return {"items": result}
    finally:
        db.close()


@router.get("/runtime")
def get_runtime_config():
    openai_ready = bool(os.getenv("OPENAI_API_KEY", "").strip()) and (ChatOpenAI is not None)
    gemini_ready = bool(os.getenv("GOOGLE_API_KEY", "").strip()) and (ChatGoogleGenerativeAI is not None)
    selected_model = os.getenv("OPENAI_MODEL", "gpt-3.5-turbo") if openai_ready else "gemini-1.5-flash" if gemini_ready else "fallback"
    selected_provider = "openai" if openai_ready else ("gemini" if gemini_ready else "fallback")
    return {
        "selected_provider": selected_provider,
        "selected_model": selected_model,
        "provider_order": WIKI_PROVIDER_ORDER,
        "openai_ready": openai_ready,
        "gemini_ready": gemini_ready,
    }


@router.get("/{quiz_id}")
def get_quiz_details(quiz_id: int):
    db = SessionLocal()
    try:
        row = db.query(WikiQuiz).filter(WikiQuiz.id == quiz_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Quiz not found")
        return _response_from_row(row)
    finally:
        db.close()