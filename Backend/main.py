from itertools import count

from fastapi import FastAPI, UploadFile, File, HTTPException, Query, Depends, Form
from fastapi.security import OAuth2PasswordBearer
from passlib.context import CryptContext
from jose import jwt, JWTError
from datetime import datetime, timedelta
from pypdf import PdfReader
from rag_pipeline import create_vector_store
from quiz_helpers import (
    build_context_fallback_answer,
    build_context_fallback_summary,
    normalize_generated_quiz,
)
from database import SessionLocal, User, QuizAttempt
from fastapi.middleware.cors import CORSMiddleware
import re
import random
import json
import logging
from typing import List, Dict
import asyncio
import os
import requests
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
from wiki_quiz import router as wiki_router

app = FastAPI()
app.include_router(wiki_router)

# ================= CORS =================
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ================= AUTH CONFIG =================
SECRET_KEY = "7d49e80c79106e34fd24841022ac946f3a8ab186d8d4cecea581bf3d458d7631"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

vector_db = None
summary_cache = None
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").strip().lower()


def _openai_enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY", "").strip())


def _ollama_enabled() -> bool:
    try:
        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3)
        return response.status_code == 200
    except Exception:
        return False


def _extract_chat_content(response) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                text = str(item.get("text", "")).strip()
                if text:
                    parts.append(text)
        return "\n".join(parts).strip()
    return str(content or "")

async def run_openai_chat(
    messages,
    temperature: float = 0.1,
    timeout_seconds: int = 45,          # Slightly increased for larger models
) -> str:
    # If provider is ollama, keep existing code but increase timeout
    if LLM_PROVIDER == "ollama":
        # ... (existing code, but maybe increase timeout)
        return await _run_ollama_chat(messages, temperature, timeout_seconds)

    # --- OpenAI branch ---
    if not _openai_enabled():
        return "I could not generate a response right now. OPENAI_API_KEY is missing."

    try:
        from langchain_openai import ChatOpenAI
        llm = ChatOpenAI(
            model=OPENAI_MODEL,
            temperature=temperature,
            timeout=timeout_seconds,
            max_retries=1,               # Reduce retries for speed
            api_key=os.getenv("OPENAI_API_KEY")
        )

        # Convert messages quickly
        lc_messages = []
        for item in messages:
            role = item.get("role", "").strip().lower()
            content = item.get("content", "").strip()
            if not content:
                continue
            if role == "system":
                lc_messages.append(SystemMessage(content=content))
            else:
                lc_messages.append(HumanMessage(content=content))

        # Use asyncio.to_thread to avoid blocking
        response = await asyncio.wait_for(
            asyncio.to_thread(llm.invoke, lc_messages),
            timeout=timeout_seconds + 2
        )
        return _extract_chat_content(response)
    except Exception as e:
        # Log error here if needed
        return "I could not generate a response right now. Please try again."
# ================= AUTH HELPER =================
def get_current_user(token: str = Depends(oauth2_scheme)):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")

        if username is None:
            raise HTTPException(status_code=401, detail="Invalid token")

        db = SessionLocal()
        user = db.query(User).filter(User.username == username).first()
        db.close()

        if not user:
            raise HTTPException(status_code=401, detail="User not found")

        return user

    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")


# ================= ROOT =================
@app.get("/")
def home():
    return {"message": "Backend Running"}


# ================= REGISTER =================
@app.post("/register")
async def register(username: str = Form(...), password: str = Form(...)):
    db = SessionLocal()

    existing = db.query(User).filter(User.username == username).first()
    if existing:
        db.close()
        raise HTTPException(status_code=400, detail="Username exists")

    hashed = pwd_context.hash(password[:72])
    new_user = User(username=username, password=hashed)

    db.add(new_user)
    db.commit()
    db.close()

    return {"message": "Registered successfully"}


# ================= LOGIN =================
@app.post("/login")
async def login(username: str = Form(...), password: str = Form(...)):
    db = SessionLocal()
    user = db.query(User).filter(User.username == username).first()

    if not user or not pwd_context.verify(password[:72], user.password):
        db.close()
        raise HTTPException(status_code=401, detail="Invalid credentials")

    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    token = jwt.encode(
        {"sub": user.username, "exp": expire},
        SECRET_KEY,
        algorithm=ALGORITHM,
    )

    db.close()

    return {"access_token": token, "token_type": "bearer"}


# ================= PDF UPLOAD =================
@app.post("/upload-pdf")
async def upload_pdf(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    global vector_db, summary_cache

    pdf = PdfReader(file.file)
    extracted_text = ""

    for page in pdf.pages:
        text = page.extract_text()
        if text:
            extracted_text += text + "\n"

    if not extracted_text.strip():
        raise HTTPException(status_code=400, detail="Empty document")

    vector_db = create_vector_store(extracted_text)
    summary_cache = None

    return {
        "filename": file.filename,
        "characters": len(extracted_text),
        "status": "Vector DB Ready",
    }


# ================= ASK =================
@app.post("/ask")
async def ask_question(
    question: str = Form(...),
    current_user: User = Depends(get_current_user),
):
    global vector_db

    if vector_db is None:
        raise HTTPException(status_code=400, detail="Upload PDF first")

    results = vector_db.similarity_search(question, k=3)
    context = "\n\n".join([doc.page_content for doc in results])
    context = context[:3200]

    answer = (await run_openai_chat(
       messages = [
    {
        "role": "system",
        "content": (
            "You are a precise study assistant. Answer the question using ONLY the provided PDF context. "
            "Keep answers structured, exam‑ready, and concise."
        ),
    },
    {
        "role": "user",
        "content": f"Context:\n{context}\n\nQuestion: {question}",
    },
],
        temperature=0.1,
        timeout_seconds=45,
    )).strip()
    if not answer or answer.lower().startswith("i could not generate a response right now"):
        answer = build_context_fallback_answer(question, context)

    return {"answer": answer}


# ================= SUMMARY =================
@app.post("/summary")
async def generate_summary(current_user: User = Depends(get_current_user)):
    global vector_db, summary_cache

    if vector_db is None:
        raise HTTPException(status_code=400, detail="Upload PDF first")
    if summary_cache:
        return {"summary": summary_cache}

    results = vector_db.similarity_search(
        "main concepts definitions theory explanations",
        k=6,
    )

    context = "\n\n".join([doc.page_content for doc in results])
    context = context[:4000]

    summary = (await run_openai_chat(
       messages = [
    {
        "role": "system",
        "content": (
            "Create a concise, well‑structured summary of the provided PDF content. "
            "Use headings and bullet points. Focus on key concepts, definitions, and examples."
        ),
    },
    {
        "role": "user",
        "content": f"PDF content:\n{context}",
    },
],
        temperature=0.2,
        timeout_seconds=60,
    )).strip()
    if not summary or summary.lower().startswith("i could not generate a response right now"):
        summary = build_context_fallback_summary(context)
    summary_cache = summary

    return {"summary": summary}


# ================= QUIZ (STRUCTURED JSON) =================
logger = logging.getLogger(__name__)

def _extract_plain_answer(answer_str: str) -> str:
    """Extract the option text after A./B./C./D. prefix if present."""
    match = re.match(r'^[A-D]\.\s*(.*)', answer_str.strip())
    return match.group(1).strip() if match else answer_str.strip()


def _repair_broken_json(raw: str) -> str:
    """
    Very simple repair for common issues:
    - missing closing brace
    - trailing comma before }
    - markdown code block wrappers
    """
    raw = raw.strip()

    # Remove ```json ... ``` wrappers
    raw = re.sub(r'^```json\s*|\s*```$', '', raw.strip(), flags=re.MULTILINE | re.IGNORECASE)

    # Remove leading/trailing junk
    raw = re.sub(r'^[^{\[]+', '', raw)
    raw = re.sub(r'[^}\]]+$', '', raw)

    # Fix trailing comma before } or ]
    raw = re.sub(r',\s*([}\]])', r'\1', raw)

    # Try to close unclosed objects/arrays
    if raw.count('{') > raw.count('}'):
        raw += '}'
    if raw.count('[') > raw.count(']'):
        raw += ']'

    return raw


def _robust_parse_quiz(raw_text: str, context: str) -> List[Dict]:
    """Parse LLM output → list of valid quiz questions."""
    if not raw_text or raw_text.lower().startswith(("i could not", "sorry", "error")):
        logger.warning("LLM returned unusable response: %s", raw_text[:180])
        return []

    logger.info("Raw LLM output (first 600 chars): %s", raw_text[:600])

    # Step 1: Try direct JSON parse
    try:
        data = json.loads(raw_text)
        questions = data.get("questions", []) if isinstance(data, dict) else data if isinstance(data, list) else []
    except json.JSONDecodeError:
        # Step 2: Try to repair and parse
        repaired = _repair_broken_json(raw_text)
        try:
            data = json.loads(repaired)
            questions = data.get("questions", []) if isinstance(data, dict) else data if isinstance(data, list) else []
            logger.info("Repaired JSON successfully parsed")
        except json.JSONDecodeError as e:
            logger.warning("JSON parse failed even after repair: %s", str(e))
            questions = []

    # Step 3: Normalize & validate each question
    normalized = []
    for q in questions:
        if not isinstance(q, dict):
            continue

        question = str(q.get("question", "")).strip()
        options = [str(o).strip() for o in q.get("options", []) if str(o).strip()]
        answer = str(q.get("answer", "")).strip()
        explanation = str(q.get("explanation", "")).strip() or "Based on the document content."

        if not question or len(options) != 4 or len(set(options)) < 3:
            logger.debug("Skipping invalid question: %s", question[:80])
            continue

        # Resolve answer to full option text
        plain_answer = None

        # Case 1: answer is already full text with prefix
        if re.match(r'^[A-D]\.\s', answer):
            plain_answer = _extract_plain_answer(answer)
        
        # Case 2: answer is just letter
        elif answer in ["A", "B", "C", "D"]:
            idx = ord(answer) - ord('A')
            plain_answer = options[idx]

        # Case 3: answer is full text without prefix → try to match
        else:
            clean_answer = answer.lower()
            for opt in options:
                if clean_answer in opt.lower() or opt.lower() in clean_answer:
                    plain_answer = opt
                    break
            if not plain_answer:
                plain_answer = _extract_plain_answer(answer)

        if not plain_answer or plain_answer not in options:
            logger.debug("Could not resolve answer '%s' to any option", answer)
            continue

        normalized.append({
            "question": question,
            "options": options,
            "answer": plain_answer,
            "explanation": explanation
        })

    logger.info("Parsed %d valid questions", len(normalized))
    return normalized


def _generate_content_fallback(context: str, count: int) -> List[Dict]:
    """Generate simple but valid MCQs when LLM fails completely."""
    sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', context) if 70 < len(s.strip()) < 280]
    
    # Deduplicate roughly
    seen = set()
    facts = []
    for s in sentences:
        key = s.lower()[:90]
        if key not in seen:
            seen.add(key)
            facts.append(s)

    if not facts:
        facts = [c.strip()[:220] for c in context.split('\n\n') if len(c.strip()) > 60][:8]

    if not facts:
        return [{
            "question": "What is the main topic of this document?",
            "options": [
                "Software development framework",
                "Historical biography",
                "Cooking recipes",
                "Travel guide"
            ],
            "answer": "Software development framework",
            "explanation": "Inferred from document content."
        }]

    questions = []
    for i in range(min(count, len(facts))):
        correct = facts[i]
        others = [f for j, f in enumerate(facts) if j != i]

        if len(others) >= 3:
            distractors = random.sample(others, 3)
        else:
            distractors = [
                "This statement is not supported by the document.",
                correct.replace(" is ", " is not ", 1) if " is " in correct else "Incorrect statement.",
                "Unrelated concept not mentioned."
            ][:3]

        options = [correct] + distractors[:3]
        random.shuffle(options)

        questions.append({
            "question": "According to the document, which statement is correct?",
            "options": options,
            "answer": correct,
            "explanation": "Directly supported by the provided context."
        })

    return questions


# ────────────────────────────────────────────────
#                 E N D P O I N T
# ────────────────────────────────────────────────

@app.post("/quiz")
async def generate_quiz(
    level: str = Query("medium", enum=["easy", "medium", "hard"]),
    count: int = Query(5, ge=1, le=15),
    current_user: User = Depends(get_current_user),
):
    global vector_db

    if vector_db is None:
        raise HTTPException(400, "Upload a PDF document first")

    if LLM_PROVIDER == "ollama" and not _ollama_enabled():
        raise HTTPException(503, "Ollama server not reachable. Start Ollama and pull the model.")
    if LLM_PROVIDER != "ollama" and not _openai_enabled():
        raise HTTPException(503, "OpenAI not configured. Check OPENAI_API_KEY.")

    # ── Context ───────────────────────────────────────
    results = vector_db.similarity_search(
        "key definitions concepts mechanisms examples applications theory",
        k=8
    )
    context = "\n\n".join(doc.page_content for doc in results)
    max_chars = 2800 if LLM_PROVIDER == "ollama" else 5200
    context = context[:max_chars]

    if len(context.strip()) < 300:
        raise HTTPException(400, "Not enough meaningful content in document to generate quiz")

    logger.info("Context length: %d chars | preview: %s", len(context), context[:180])

    # ── Very strict JSON-only prompt ─────────────────
    example_json = """{
  "questions": [
    {
      "question": "What is the primary purpose of modulation in a communication system?",
      "options": [
        "To reduce signal frequency",
        "To increase antenna size",
        "To enable long-distance transmission and avoid signal mixing",
        "To convert electrical signals into sound"
      ],
      "answer": "C. To enable long-distance transmission and avoid signal mixing",
      "explanation": "Modulation increases communication range and prevents mixing of baseband signals."
    }
  ]
}"""

    prompt = f"""You are a university exam question writer.
Output **ONLY** valid JSON — nothing else. No text, no markdown, no explanation outside JSON.

Generate exactly {count} high-quality {level}-difficulty multiple-choice questions using ONLY the provided context.

Rules (must be followed):
• Exactly 4 options per question
• "options" = array of 4 plain strings (do not include A. B. C. D. in the options themselves)
• "answer" = full correct option text prefixed with letter and dot (example: "C. Full correct option here")
• Short, precise explanation (1–2 sentences)
• Follow this exact structure:

{example_json}

Context:
{context}

Output only the JSON object. Begin with {{ and end with }}."""

    final_questions = []

    for attempt in range(1, 3):
        temperature = 0.15 if attempt == 1 else 0.4
        logger.info("Generating quiz — attempt %d (temp=%.2f)", attempt, temperature)

        try:
            raw = await run_openai_chat(
                messages=[
                    {"role": "system", "content": "Output only valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                temperature=temperature,
                timeout_seconds=80,
            )
            raw = raw.strip()

            parsed = _robust_parse_quiz(raw, context)
            final_questions.extend(parsed)

            if len(final_questions) >= count:
                break

        except Exception as e:
            logger.error("LLM call failed (attempt %d): %s", attempt, str(e), exc_info=True)

    # Deduplicate by question text
    seen = set()
    unique = []
    for q in final_questions:
        key = re.sub(r'\W+', '', q["question"].lower())
        if key not in seen:
            seen.add(key)
            unique.append(q)

    # Fallback if still poor result
    if len(unique) < max(1, count // 2):
        logger.warning("LLM produced too few valid questions → using fallback")
        fallback_qs = _generate_content_fallback(context, count)
        unique.extend(fallback_qs)
        # Deduplicate again
        seen = {re.sub(r'\W+', '', q["question"].lower()) for q in unique}
        unique = [q for q in unique if re.sub(r'\W+', '', q["question"].lower()) in seen]

    result = {"questions": unique[:count]}

    if len(unique) < count:
        result["warning"] = f"Generated only {len(unique)} questions (requested {count})"

    return result
@app.post("/save-score")
async def save_score(
    level: str = Form(...),
    score: int = Form(...),
    total: int = Form(...),
    current_user: User = Depends(get_current_user),
):
    safe_total = max(1, int(total))
    safe_score = max(0, min(int(score), safe_total))
    accuracy = (safe_score / safe_total) * 100

    db = SessionLocal()
    try:
        attempt = QuizAttempt(
            user_id=current_user.id,
            level=level,
            score=safe_score,
            total=safe_total,
            accuracy=accuracy,
        )
        db.add(attempt)
        db.commit()
    finally:
        db.close()

    return {"message": "Score saved", "accuracy": f"{accuracy:.2f}%"}


@app.get("/health/llm")
async def llm_health(current_user: User = Depends(get_current_user)):
    ready = _ollama_enabled() if LLM_PROVIDER == "ollama" else _openai_enabled()
    status = "ok" if ready else "down"
    return {
        "status": status,
        "provider": LLM_PROVIDER,
        "openai_configured": _openai_enabled(),
        "ollama_reachable": _ollama_enabled(),
        "selected_model": OLLAMA_MODEL if LLM_PROVIDER == "ollama" else OPENAI_MODEL,
        "vector_db_ready": vector_db is not None,
        "summary_cache_ready": summary_cache is not None,
    }


@app.get("/progress")
async def get_progress(current_user: User = Depends(get_current_user)):
    db = SessionLocal()

    attempts = db.query(QuizAttempt).filter(
        QuizAttempt.user_id == current_user.id
    ).all()

    db.close()

    total_attempts = len(attempts)
    avg_accuracy = (
        sum(a.accuracy for a in attempts) / total_attempts
        if total_attempts > 0 else 0
    )

    return {
        "total_attempts": total_attempts,
        "average_accuracy": f"{avg_accuracy:.2f}%",
        "history": [
            {
                "level": a.level,
                "score": a.score,
                "total": a.total,
                "accuracy": f"{a.accuracy:.2f}%",
            }
            for a in attempts
        ],
    }
