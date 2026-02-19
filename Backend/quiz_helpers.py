import json
import re


def build_context_fallback_answer(question: str, context: str) -> str:
    chunks = _extract_clean_chunks(context)
    if not chunks:
        return (
            "1) Direct Answer\n"
            "I could not generate a model response, and no usable PDF text was found.\n\n"
            "2) Detailed Explanation\n"
            "Please re-upload the PDF and ask again. The current retrieval returned empty/noisy text only.\n\n"
            "3) Key Points\n"
            "- No usable context was retrieved.\n"
            "- Retry after re-uploading the file."
        )

    ranked = _rank_chunks_by_question(chunks, question, limit=8)
    direct = " ".join([_complete_sentence(c) for c in ranked[:2]]).strip()
    detail_lines = "\n".join([f"- {_complete_sentence(c)}" for c in ranked[:6]])
    key_lines = "\n".join([f"- {_complete_sentence(c)}" for c in ranked[:4]])

    return (
        "1) Direct Answer\n"
        f"{direct}\n\n"
        "2) Detailed Explanation\n"
        f"Based on relevant PDF lines for '{question}':\n{detail_lines}\n\n"
        "3) Key Points\n"
        f"{key_lines}"
    )

def build_context_fallback_summary(context: str) -> str:
    chunks = _extract_clean_chunks(context)
    if not chunks:
        return (
            "1. Big Picture\nNo summary could be generated because usable PDF context was not found.\n\n"
            "2. Detailed Summary\nPlease re-upload the PDF and try again.\n\n"
            "3. Key Concepts and Terms\n- Context unavailable\n\n"
            "4. Important Facts / Steps / Equations\n- Not available"
        )

    top = chunks[:10]
    big_picture = " ".join([_short_text(x, 20) for x in top[:2]]).strip()
    detailed_lines = "\n".join([f"- {_short_text(x, 30)}" for x in top[:7]])
    concepts = [_extract_concept(x) for x in top]
    concept_unique = []
    for c in concepts:
        if c and c.lower() not in {x.lower() for x in concept_unique}:
            concept_unique.append(c)
    if not concept_unique:
        concept_unique = ["Core concept not clearly identified"]
    concepts_text = "\n".join([f"- {c}" for c in concept_unique[:6]])
    facts = [x for x in top if any(ch.isdigit() for ch in x)]
    if not facts:
        facts = top[2:5] if len(top) > 3 else top[:3]
    facts_text = "\n".join([f"- {_short_text(f, 20)}" for f in facts[:4]])

    return (
        "1. Big Picture\n"
        f"{big_picture}\n\n"
        "2. Detailed Summary\n"
        f"{detailed_lines}\n\n"
        "3. Key Concepts and Terms\n"
        f"{concepts_text}\n\n"
        "4. Important Facts / Steps / Equations\n"
        f"{facts_text}"
    )

def build_context_fallback_quiz(context: str, count: int) -> list[dict]:
    chunks = _extract_clean_chunks(context)
    if not chunks:
        chunks = _extract_loose_chunks(context)
    if not chunks:
        return _build_emergency_quiz(context, count)

    facts = _extract_quiz_facts(chunks)
    if len(facts) < 2:
        return _build_relaxed_quiz_from_chunks(chunks, count)

    questions = []
    for i, fact in enumerate(facts[: max(count * 2, count)]):
        concept = fact["concept"]
        answer = _normalize_option_text(fact["detail"])
        if not _is_reasonable_option(answer):
            continue

        distractors = []
        for other in facts:
            opt = _normalize_option_text(other["detail"])
            if other["concept"].lower() == concept.lower():
                continue
            if opt == answer or opt in distractors:
                continue
            if not _is_reasonable_option(opt):
                continue
            distractors.append(opt)
            if len(distractors) == 3:
                break

        if len(distractors) < 3:
            continue

        options = [answer] + distractors
        shift = i % 4
        options = options[shift:] + options[:shift]

        question_text = _normalize_question_text(
            f"Which option best describes {concept}?"
        )
        questions.append(
            {
                "question": question_text,
                "options": options,
                "answer": answer,
            }
        )

        if len(questions) >= count:
            break

    fallback = _build_relaxed_quiz_from_chunks(chunks, count)
    questions = _merge_unique_questions(questions, fallback)

    if len(questions) < count:
        keyword_items = _build_keyword_quiz_fallback(context, count - len(questions))
        questions = _merge_unique_questions(questions, keyword_items)

    if len(questions) < count:
        last_resort = _build_last_resort_quiz(chunks, count - len(questions))
        questions = _merge_unique_questions(questions, last_resort)

    if len(questions) < count:
        emergency = _build_emergency_quiz(context, count - len(questions))
        questions = _merge_unique_questions(questions, emergency)

    return questions[:count]

def normalize_generated_quiz(raw_output: str, context: str) -> list[dict]:
    topic_keywords = _extract_topic_keywords(context, limit=12)
    items = _parse_quiz_questions(raw_output)
    return _normalize_quiz_questions(items, topic_keywords)

def _extract_clean_chunks(context: str) -> list[str]:
    noise_patterns = [
        r"^page\s*\d+\b",
        r"\bautonomous\b",
        r"\bimportant\s+long\s+answer\s+questions\b",
        r"\bunit\s*-?\s*[ivx0-9]+\b",
        r"\bengineering\s+college\b",
    ]

    lines = [re.sub(r"\s+", " ", ln).strip(" -\t") for ln in context.splitlines()]
    raw_parts = [ln for ln in lines if ln]
    if len(raw_parts) < 3:
        merged = re.sub(r"\s+", " ", context).strip()
        raw_parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", merged) if s.strip()]

    merged_text = " ".join(raw_parts)
    sentence_parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", merged_text) if s.strip()]
    if sentence_parts:
        raw_parts = sentence_parts

    cleaned = []
    seen = set()
    for part in raw_parts:
        if len(part) < 28:
            continue
        if any(re.search(p, part, flags=re.IGNORECASE) for p in noise_patterns):
            continue
        if _is_exam_prompt_like(part):
            continue
        if re.match(r"^(define|explain|discuss|write|list|state|what is|what are)\b", part, flags=re.IGNORECASE):
            continue
        if _is_fragment(part):
            continue
        if part.lower() in seen:
            continue
        seen.add(part.lower())
        cleaned.append(part)

    return cleaned

def _question_keywords(question: str) -> list[str]:
    stop = {
        "what", "why", "how", "when", "where", "which", "who", "whom", "whose",
        "is", "are", "was", "were", "be", "of", "for", "to", "in", "on", "at",
        "the", "a", "an", "and", "or", "need", "explain", "define", "about",
    }
    tokens = re.findall(r"[a-zA-Z]{3,}", question.lower())
    return [t for t in tokens if t not in stop]

def _rank_chunks_by_question(chunks: list[str], question: str, limit: int = 8) -> list[str]:
    keys = _question_keywords(question)
    if not keys:
        return chunks[:limit]

    scored = []
    for chunk in chunks:
        text = chunk.lower()
        score = 0
        for k in keys:
            if k in text:
                score += 3
        if " is " in text or " are " in text:
            score += 1
        score += min(len(chunk) // 140, 2)
        scored.append((score, chunk))

    scored.sort(key=lambda x: x[0], reverse=True)
    ranked = [c for s, c in scored if s > 0]
    if not ranked:
        ranked = chunks
    return ranked[:limit]

def _short_text(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text.strip()
    return " ".join(words[:max_words]).strip() + "..."

def _extract_concept(text: str) -> str:
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", text)
    stop = {
        "this", "that", "with", "from", "into", "about", "which", "their", "there",
        "these", "those", "have", "been", "will", "also", "using", "used",
        "understand", "explain", "define", "discuss", "write", "list", "state",
        "remember", "apply", "analyze", "evaluate", "create", "question",
    }
    for token in tokens:
        if token.lower() not in stop:
            return token
    return ""

def _normalize_question_text(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    t = t.strip(" .")
    if t and t[-1] != "?":
        t += "?"
    return t

def _normalize_option_text(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"^[\-\d\)\.(\s]+", "", t)
    t = t.strip(" ,;:")
    if t.startswith("&"):
        t = t[1:].strip()
    if t and t[-1] not in ".!?":
        t += "."
    return t

def _extract_topic_keywords(context: str, limit: int = 8) -> list[str]:
    stop = {
        "the", "and", "for", "with", "this", "that", "from", "into", "about", "which",
        "their", "there", "these", "those", "have", "been", "also", "using", "used",
        "according", "content", "question", "option", "correct", "statement",
        "page", "unit", "chapter", "understand", "explain", "define", "discuss",
        "write", "list", "state", "remember", "apply", "analyze", "evaluate", "create",
    }
    freq = {}
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", context.lower()):
        if tok in stop:
            continue
        freq[tok] = freq.get(tok, 0) + 1
    ranked = sorted(freq.items(), key=lambda x: x[1], reverse=True)
    return [k for k, _ in ranked[:limit]]

def _is_reasonable_option(text: str) -> bool:
    t = text.strip()
    if len(t) < 10 or len(t) > 90:
        return False
    if re.search(r"[A-Za-z]", t) is None:
        return False
    if t.count(",") >= 4 and re.search(r"\b(is|are|means|refers|used|helps)\b", t, flags=re.IGNORECASE) is None:
        return False
    if re.search(r"\b(page|unit|chapter)\b", t, flags=re.IGNORECASE):
        return False
    if "?" in t:
        return False
    if _is_exam_prompt_like(t):
        return False
    if re.search(r"\bco\d+\b", t, flags=re.IGNORECASE):
        return False
    if re.match(r"^(define|explain|discuss|write|list|state)\b", t, flags=re.IGNORECASE):
        return False
    return True

def _extract_quiz_facts(chunks: list[str]) -> list[dict]:
    facts = []
    seen = set()
    for chunk in chunks:
        sentence = _complete_sentence(chunk)
        # Pattern 1: Concept is/means/refers to Definition
        m = re.match(
            r"^([A-Za-z][A-Za-z0-9\s\-/]{2,60})\s+(?:is|are|means|refers to|is defined as)\s+(.+)$",
            sentence,
            flags=re.IGNORECASE,
        )
        if not m:
            # Pattern 2: Purpose/advantage/function of X is Y
            m = re.match(
                r"^(?:the\s+)?(?:purpose|advantage|function|need|benefit)\s+of\s+([A-Za-z][A-Za-z0-9\s\-/]{2,50})\s+(?:is|are|includes?)\s+(.+)$",
                sentence,
                flags=re.IGNORECASE,
            )
        if not m:
            continue
        concept = re.sub(r"\s+", " ", m.group(1)).strip(" -,:;.")
        detail = re.sub(r"\s+", " ", m.group(2)).strip()
        if not concept or not detail:
            continue
        key = (concept.lower(), detail.lower())
        if key in seen:
            continue
        seen.add(key)
        facts.append({"concept": concept, "detail": detail})

    return facts

def _build_relaxed_quiz_from_chunks(chunks: list[str], count: int) -> list[dict]:
    questions = []
    declarative = [
        c for c in chunks
        if re.search(r"\b(is|are|means|refers to|used for|helps to|includes?)\b", c, flags=re.IGNORECASE)
        and not _is_exam_prompt_like(c)
    ]
    source = declarative if len(declarative) >= 4 else [
        c for c in chunks
        if not _is_exam_prompt_like(c) and not c.strip().endswith("?")
    ]
    if len(source) < 4:
        source = [c for c in chunks if not _is_exam_prompt_like(c)]
    if len(source) < 4:
        return []
    pool = [_normalize_option_text(_short_text(c, 14)) for c in source if _is_reasonable_option(_normalize_option_text(_short_text(c, 14)))]
    if len(pool) < 4:
        pool = [_normalize_option_text(_short_text(c, 14)) for c in source if len(_short_text(c, 14)) >= 10]
        pool = [p for p in pool if p and not _is_exam_prompt_like(p)]
        dedup = []
        seen = set()
        for p in pool:
            key = p.lower()
            if key in seen:
                continue
            seen.add(key)
            dedup.append(p)
        pool = dedup
    if len(pool) < 4:
        return []

    for i, chunk in enumerate(source[: max(count * 2, count)]):
        concept = _extract_concept(chunk) or f"Concept {i + 1}"
        if _is_exam_prompt_like(concept):
            continue
        answer = _normalize_option_text(_short_text(chunk, 14))
        if not _is_reasonable_option(answer):
            continue

        distractors = []
        for opt in pool:
            if opt == answer or opt in distractors:
                continue
            distractors.append(opt)
            if len(distractors) == 3:
                break
        if len(distractors) < 3:
            continue

        options = [answer] + distractors
        shift = i % 4
        options = options[shift:] + options[:shift]

        q_text = _normalize_question_text(f"Which option correctly describes {concept}?")
        if not _is_reasonable_question(q_text):
            continue
        questions.append(
            {
                "question": q_text,
                "options": options,
                "answer": answer,
            }
        )
        if len(questions) >= count:
            break
    return questions[:count]

def _build_keyword_quiz_fallback(context: str, count: int) -> list[dict]:
    keywords = _extract_topic_keywords(context, limit=max(8, count * 2))
    if len(keywords) < 4:
        return []

    questions = []
    for i in range(count):
        concept = keywords[i % len(keywords)].title()
        correct = _normalize_option_text(f"{concept} is a key concept from the uploaded PDF.")

        distractors = []
        for k in keywords:
            option = _normalize_option_text(f"{k.title()} is unrelated to the current PDF topic.")
            if option == correct or option in distractors:
                continue
            distractors.append(option)
            if len(distractors) == 3:
                break
        if len(distractors) < 3:
            continue

        options = [correct] + distractors
        shift = i % 4
        options = options[shift:] + options[:shift]
        q = _normalize_question_text(f"Which option is correct about {concept}?")
        if not _is_reasonable_question(q):
            continue
        questions.append({"question": q, "options": options, "answer": correct})

    return questions[:count]

def _build_last_resort_quiz(chunks: list[str], count: int) -> list[dict]:
    if count <= 0:
        return []

    pool = []
    seen_pool = set()
    for chunk in chunks:
        opt = _normalize_option_text(_short_text(chunk, 16))
        key = opt.lower()
        if key in seen_pool:
            continue
        if _is_reasonable_option(opt):
            seen_pool.add(key)
            pool.append(opt)

    if len(pool) < 4:
        return []

    items = []
    for i in range(count):
        concept = (_extract_concept(chunks[i % len(chunks)]) or f"Concept {i + 1}").title()
        correct = pool[i % len(pool)]

        distractors = []
        for option in pool:
            if option == correct or option in distractors:
                continue
            distractors.append(option)
            if len(distractors) == 3:
                break
        if len(distractors) < 3:
            continue

        options = [correct] + distractors
        shift = i % 4
        options = options[shift:] + options[:shift]
        question = _normalize_question_text(f"Which statement best describes {concept}?")
        if not _is_reasonable_question(question):
            continue

        items.append({"question": question, "options": options, "answer": correct})

    return items[:count]

def _build_emergency_quiz(context: str, count: int) -> list[dict]:
    if count <= 0:
        return []

    words = re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", context or "")
    stop = {
        "this", "that", "with", "from", "into", "about", "which", "their", "there",
        "these", "those", "have", "been", "also", "using", "used", "page", "unit",
        "chapter", "question", "answer", "option", "define", "explain", "discuss",
    }
    freq = {}
    for w in words:
        wl = w.lower()
        if wl in stop:
            continue
        freq[wl] = freq.get(wl, 0) + 1

    ranked = [k for k, _ in sorted(freq.items(), key=lambda x: x[1], reverse=True)]
    if len(ranked) < 4:
        ranked = ranked + ["concept", "process", "system", "method", "model", "theory"]

    questions = []
    for i in range(count):
        concept = ranked[i % len(ranked)].title()
        correct = f"{concept} is explicitly discussed in the uploaded document."

        distractors = []
        for j in range(1, len(ranked) + 1):
            other = ranked[(i + j) % len(ranked)].title()
            option = f"{other} is not discussed anywhere in the uploaded document."
            if option == correct or option in distractors:
                continue
            distractors.append(option)
            if len(distractors) == 3:
                break

        if len(distractors) < 3:
            distractors = [
                "The document contains no technical concepts.",
                "The document is unrelated to the uploaded topic.",
                "The document has no identifiable key terms.",
            ]

        options = [correct] + distractors[:3]
        shift = i % 4
        options = options[shift:] + options[:shift]
        questions.append(
            {
                "question": f"Which statement is supported by the uploaded document about {concept}?",
                "options": options,
                "answer": correct,
            }
        )

    return questions[:count]

def _merge_unique_questions(base: list[dict], incoming: list[dict]) -> list[dict]:
    merged = list(base)
    seen = {re.sub(r"\W+", "", str(q.get("question", "")).lower()) for q in merged}
    for q in incoming:
        key = re.sub(r"\W+", "", str(q.get("question", "")).lower())
        if not key or key in seen:
            continue
        merged.append(q)
        seen.add(key)
    return merged

def _extract_loose_chunks(context: str) -> list[str]:
    lines = [re.sub(r"\s+", " ", ln).strip(" -\t") for ln in (context or "").splitlines()]
    lines = [ln for ln in lines if len(ln) >= 20]
    dedup = []
    seen = set()
    for line in lines:
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        dedup.append(line)
        if len(dedup) >= 60:
            break
    if dedup:
        return dedup
    merged = re.sub(r"\s+", " ", context or "").strip()
    if not merged:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", merged) if len(p.strip()) >= 20]
    return parts[:60]

def _is_topic_relevant(question: str, options: list[str], topic_keywords: list[str]) -> bool:
    if not topic_keywords:
        return True
    text = (question + " " + " ".join(options)).lower()
    return any(k in text for k in topic_keywords[:6])

def _is_reasonable_question(text: str) -> bool:
    t = text.strip().lower()
    if len(t) < 16 or len(t) > 160:
        return False
    if not t.endswith("?"):
        return False
    if re.search(r"\babout\s+(define|explain|discuss|write|list|state)\b", t):
        return False
    if re.search(r"\b(which statement about (principles|define|explain))\b", t):
        return False
    if _is_exam_prompt_like(t):
        return False
    if re.search(r"\bco\d+\b", t, flags=re.IGNORECASE):
        return False
    return True

def _is_exam_prompt_like(text: str) -> bool:
    t = re.sub(r"\s+", " ", str(text)).strip()
    if not t:
        return False
    if re.search(r"\bco\d+\b", t, flags=re.IGNORECASE):
        return True
    if re.search(r"^(understand|remember|apply|analyze|evaluate|create)\b", t, flags=re.IGNORECASE):
        return True
    if re.search(r"\b\d+\s*[a-h]\)", t, flags=re.IGNORECASE):
        return True
    if re.search(r"\bOR\s*\d", t, flags=re.IGNORECASE):
        return True
    if re.search(r"^\[?\d+\s*\+\s*\d+\]?", t):
        return True
    if re.search(r"^\(?[a-d]\)", t, flags=re.IGNORECASE):
        return True
    if re.search(r"\b(dept\.|department|question bank|long answer|short answer|marks)\b", t, flags=re.IGNORECASE):
        return True
    if re.search(r"^(define|explain|discuss|write|list|state)\b", t, flags=re.IGNORECASE):
        return True
    return False

def _parse_quiz_questions(raw_output: str) -> list:
    try:
        parsed = json.loads(raw_output)
        return parsed.get("questions", []) if isinstance(parsed, dict) else []
    except Exception:
        match = re.search(r"\{[\s\S]*\}", raw_output)
        if not match:
            return []
        try:
            parsed = json.loads(match.group(0))
            return parsed.get("questions", []) if isinstance(parsed, dict) else []
        except Exception:
            return []

def _normalize_quiz_questions(items: list, topic_keywords: list[str]) -> list:
    cleaned = []
    seen_questions = set()
    for q in items:
        if not isinstance(q, dict):
            continue
        question_text = _normalize_question_text(str(q.get("question", "")).strip())
        if not _is_reasonable_question(question_text):
            continue
        q_key = re.sub(r"\W+", "", question_text.lower())
        if q_key in seen_questions:
            continue

        options = q.get("options", [])
        answer = str(q.get("answer", "")).strip()
        if not isinstance(options, list) or len(options) != 4:
            continue

        normalized_options = [_normalize_option_text(str(opt).strip()) for opt in options]
        if len(set(o.lower() for o in normalized_options)) != 4:
            continue
        if any(not _is_reasonable_option(o) for o in normalized_options):
            continue
        if any(_is_exam_prompt_like(o) for o in normalized_options):
            continue
        if not _is_topic_relevant(question_text, normalized_options, topic_keywords):
            continue

        if answer not in normalized_options:
            answer_key = answer.upper().strip().rstrip(").:")
            answer_map = {"A": 0, "B": 1, "C": 2, "D": 3}
            if answer_key in answer_map:
                answer = normalized_options[answer_map[answer_key]]
            else:
                continue

        cleaned.append(
            {
                "question": question_text,
                "options": normalized_options,
                "answer": answer,
            }
        )
        seen_questions.add(q_key)
    return cleaned

def _is_fragment(text: str) -> bool:
    t = text.strip().lower()
    if not t:
        return True
    if t.endswith(","):
        return True
    tail_words = {"and", "or", "to", "of", "for", "with", "in", "on", "by", "are", "is"}
    last_word_match = re.findall(r"[a-z]+", t)
    if last_word_match and last_word_match[-1] in tail_words:
        return True
    return False

def _complete_sentence(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip(" -\t")
    t = re.sub(r"^\d+(\.\d+)*\s*", "", t)
    if not t:
        return t
    if t[-1] not in ".!?":
        t += "."
    return t
