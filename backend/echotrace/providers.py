
import json
import urllib.request
import urllib.error

from . import config

SUPPORTED_LANGUAGES = {"en", "hi", "te", "ta"}


def detect_language_offline(text):
    """Return a conservative script/lexical guess; never treat all Latin as English."""
    counts = {"hi": 0, "te": 0, "ta": 0}
    for char in text:
        cp = ord(char)
        if 0x0900 <= cp <= 0x097F:
            counts["hi"] += 1
        elif 0x0C00 <= cp <= 0x0C7F:
            counts["te"] += 1
        elif 0x0B80 <= cp <= 0x0BFF:
            counts["ta"] += 1
    script, count = max(counts.items(), key=lambda pair: pair[1])
    words = {word.strip(".,!?;:'\"()[]{}") for word in text.casefold().split()}
    if count >= 2:
        if script == "hi":
            hindi_markers={"है","हैं","था","थी","नहीं","मुझे","मेरा","मेरी","आप","कृपया"}
            return ("hi","lexical_guess") if words & hindi_markers else ("unknown","ambiguous")
        return script, "script_guess"

    english_markers = {
        "the", "is", "are", "was", "were", "and", "but", "with", "for",
        "my", "your", "this", "that", "not", "because", "have", "has",
        "did", "does", "can", "could", "charged", "payment", "order",
        "delayed", "broken", "crashes", "failed", "refund",
    }
    if len(words & english_markers) >= 2:
        return "en", "lexical_guess"
    return "unknown", "ambiguous"

class Unavailable(RuntimeError):
    pass

def post(url, headers, body):
    """Send a JSON POST request and preserve useful HTTP errors."""
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            **headers,
            "Content-Type": "application/json",
            "User-Agent": "EchoTrace/0.1",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            return json.loads(res.read())

    except urllib.error.HTTPError as exc:
        # Provider bodies can contain request details; keep credentials and
        # customer content out of status fields and retry logs.
        raise Unavailable(f"Provider HTTP {exc.code}") from exc

    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
    ) as exc:
        raise Unavailable(type(exc).__name__) from exc

def canonicalize(text, language_hint="en"):
    """Ask Groq for an English retrieval key while detecting source language."""
    key = config.value("GROQ_API_KEY")
    if not key:
        return None

    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "original_language": {
                "type": "string",
                "enum": ["en", "hi", "te", "ta", "unknown"],
            },
            "language_confidence": {"type": "string", "enum": ["high", "low", "ambiguous"]},
            "canonical_issue": {"type": "string"},
        },
        "required": ["original_language", "language_confidence", "canonical_issue"],
    }
    prompt = (
        "Identify the language of the original customer feedback and create "
        "a concise English canonical issue summary for semantic retrieval. "
        "The summary must preserve the complaint's meaning and important "
        "entities, without adding facts. Supported languages are English "
        "(en), Hindi (hi), Telugu (te), and Tamil (ta). Return unknown and "
        "ambiguous confidence if the source is too short, transliterated, or "
        "cannot be distinguished reliably. Never force a supported language. "
        "The language hint "
        f"is {language_hint}; the original text is authoritative. Feedback:\n{text}"
    )
    res = post(
        "https://api.groq.com/openai/v1/chat/completions",
        {"Authorization": "Bearer " + key},
        {
            "model": config.value("GROQ_MODEL", "openai/gpt-oss-20b"),
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "canonical_feedback_issue",
                    "strict": True,
                    "schema": schema,
                },
            },
        },
    )
    try:
        result = json.loads(res["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise Unavailable("Invalid Groq canonicalization response") from exc

    if not isinstance(result, dict) or (
        result.get("original_language") not in SUPPORTED_LANGUAGES | {"unknown"}
        or result.get("language_confidence") not in {"high", "low", "ambiguous"}
        or not isinstance(result.get("canonical_issue"), str)
        or not result["canonical_issue"].strip()
    ):
        raise Unavailable("Invalid Groq canonicalization fields")
    result["canonical_issue"] = result["canonical_issue"].strip()
    if result["language_confidence"] == "ambiguous":
        result["original_language"] = "unknown"
    return result


def analyze(text, language, memories, canonical_issue=None):
    """Analyze customer feedback using Groq, or an explicit offline fallback."""

    key = config.value("GROQ_API_KEY")

    if not key:
        words = text.lower()

        pay = any(
            x in words
            for x in [
                "payment", "paid", "charged",
                "\u0baa\u0ba3\u0bae\u0bcd", "\u092a\u0948\u0938\u0947"
            ]
        )

        order = any(
            x in words
            for x in [
                "order", "confirm",
                "\u0b86\u0b9f\u0bb0\u0bcd",
                "\u0c06\u0c30\u0c4d\u0c21\u0c30\u0ccd",
                "\u0911\u0930\u094d\u0921\u0930"
            ]
        )

        issue = "Payment without order confirmation" if pay and order else " ".join(text.split())[:90]

        detected, detection_method = detect_language_offline(text)

        return {
            "detected_language": detected,
            "language_detection_method": detection_method,
            "sentiment": "negative",
            "topics": (
                ["payment", "order confirmation"]
                if pay and order else ["feedback"]
            ),
            "keywords": [],
            "issues": [{
                "title": issue,
                "severity": "medium",
                "evidence": text,
            }],
            "insight": (
                "OFFLINE DEMO ONLY; configure GROQ_API_KEY for live "
                "analysis. Language detection is script-based, not "
                "language-quality validation."
            ),
            "memory_influence": [],
            "historical_assessment": {
                "classification": "insufficient_history",
                "memory_ids": [],
                "explanation": "Offline analysis does not evaluate historical memories.",
            },
            "memory_used": False,
            "canonical_issue": canonical_issue,
        }

    context = "\n".join(
        "- " + m.get("text", "") + " [memory " + str(m.get("id", "")) + "]"
        for m in memories
    )

    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "detected_language": {"type": "string", "enum": ["en", "hi", "te", "ta", "unknown"]},
            "sentiment": {
                "type": "string",
                "enum": ["positive", "neutral", "negative", "mixed"],
            },
            "topics": {
                "type": "array",
                "items": {"type": "string"},
            },
            "keywords": {
                "type": "array",
                "items": {"type": "string"},
            },
            "issues": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "title": {"type": "string"},
                        "canonical_issue": {"type": "string"},
                        "severity": {
                            "type": "string",
                            "enum": ["low", "medium", "high"],
                        },
                        "evidence": {"type": "string"},
                        "historical_classification": {
                            "type": "string",
                            "enum": [
                                "new_issue",
                                "related_historical_issue",
                                "recurring_issue",
                                "similar_but_distinct",
                                "insufficient_history",
                            ],
                        },
                        "historical_memory_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "historical_explanation": {"type": "string"},
                    },
                    "required": [
                        "title", "canonical_issue", "severity", "evidence",
                        "historical_classification", "historical_memory_ids",
                        "historical_explanation",
                    ],
                },
            },
            "insight": {"type": "string"},
            "memory_influence": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "memory_id": {"type": "string"},
                        "explanation": {"type": "string"},
                    },
                    "required": ["memory_id", "explanation"],
                },
            },
        "historical_assessment": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "classification": {
                    "type": "string",
                    "enum": ["new_issue", "related_historical_issue", "recurring_issue", "similar_but_distinct", "insufficient_history"],
                },
                "memory_ids": {"type": "array", "items": {"type": "string"}},
                "explanation": {"type": "string"},
            },
            "required": ["classification", "memory_ids", "explanation"],
        },
        },
        "required": [
            "detected_language",
            "sentiment",
            "topics",
            "keywords",
            "issues",
            "insight",
            "memory_influence",
            "historical_assessment",
        ],
    }

    prompt = (
        f"Analyze original customer feedback. Preserve evidence text. "
        f"Reply insight in {language}. The language-independent canonical "
        f"issue summary is: {canonical_issue or 'unavailable'}. Use only "
        f"supplied memory IDs and explain any actual influence only in "
        f"memory_influence. Keep insight focused on the current feedback; "
        f"do not mention historical memory there. For each issue, classify "
        f"it as new_issue, related_historical_issue, recurring_issue, or "
        f"similar_but_distinct, and cite only supplied IDs in the issue and "
        f"historical_assessment fields. Use recurring_issue only when at "
        f"least two distinct supplied feedback memories support recurrence. "
        f"Any memory used to decide a classification must also be listed in "
        f"memory_influence with a concrete explanation. "
        f"For every distinct problem in the feedback, return a separate issue. "
        f"Give each issue a short canonical_issue in English that describes "
        f"only that problem and can be compared across languages. Do not merge "
        f"two different problems into one issue. If no memories are supplied, use insufficient_history, empty IDs, "
        f"and an empty memory_influence list. A new_issue means no match was "
        f"found in this retrieved sample, not that the issue has never occurred. Memories:\n"
        f"{context or 'none'}\nFeedback:\n{text}"
    )

    res = post(
        "https://api.groq.com/openai/v1/chat/completions",
        {"Authorization": "Bearer " + key},
        {
            "model": config.value("GROQ_MODEL", "openai/gpt-oss-20b"),
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "feedback",
                    "strict": True,
                    "schema": schema,
                },
            },
        },
    )

    try:
        result = json.loads(res["choices"][0]["message"]["content"])
        if not isinstance(result, dict):
            raise TypeError("analysis response must be an object")
        issues=result.get("issues")
        if not isinstance(issues,list) or not issues:
            raise TypeError("analysis issues must be a non-empty array")
        if (result.get("sentiment") not in {"positive","neutral","negative","mixed"}
                or not isinstance(result.get("topics"),list)
                or not all(isinstance(x,str) for x in result["topics"])
                or not isinstance(result.get("keywords"),list)
                or not all(isinstance(x,str) for x in result["keywords"])
                or not isinstance(result.get("insight"),str)):
            raise TypeError("analysis response has invalid summary fields")
        for issue in issues:
            if (not isinstance(issue,dict)
                    or not isinstance(issue.get("title"),str)
                    or not isinstance(issue.get("canonical_issue"),str)
                    or not isinstance(issue.get("evidence"),str)
                    or issue.get("severity") not in {"low","medium","high"}
                    or not isinstance(issue.get("historical_memory_ids"),list)):
                raise TypeError("analysis issue has invalid fields")
        if result.get("detected_language") not in SUPPORTED_LANGUAGES | {"unknown"}:
            result["detected_language"] = "unknown"
        result["canonical_issue"] = canonical_issue
        for issue in issues:
            issue["canonical_issue"] = issue["canonical_issue"].strip() or issue["title"].strip()
        valid_ids = {str(m.get("id", "")) for m in memories}
        if not isinstance(result.get("memory_influence"),list):
            result["memory_influence"]=[]
        result["memory_influence"] = [
            item for item in result.get("memory_influence", [])
            if isinstance(item, dict)
            and str(item.get("memory_id", "")) in valid_ids
            and isinstance(item.get("explanation"),str)
            and item["explanation"].strip()
        ] if valid_ids else []
        assessment=result.get("historical_assessment")
        allowed={"new_issue","related_historical_issue","recurring_issue","similar_but_distinct","insufficient_history"}
        if (not isinstance(assessment,dict)
                or assessment.get("classification") not in allowed
                or not isinstance(assessment.get("explanation"),str)
                or not assessment.get("explanation","").strip()):
            assessment={"classification":"insufficient_history","memory_ids":[],"explanation":"Groq did not return a valid historical assessment."}
        cited=[]
        if isinstance(assessment.get("memory_ids"),list):
            cited=list(dict.fromkeys(str(mid) for mid in assessment["memory_ids"] if str(mid) in valid_ids))
        classification=assessment["classification"]
        if not valid_ids:
            assessment={"classification":"insufficient_history","memory_ids":[],"explanation":"No Hindsight memories were returned for comparison."}
        elif classification=="insufficient_history":
            assessment={"classification":"insufficient_history","memory_ids":[],"explanation":"Retrieved Hindsight memories did not provide enough evidence for a historical classification."}
        elif not cited and classification!="insufficient_history":
            assessment={"classification":"insufficient_history","memory_ids":[],"explanation":"No supplied Hindsight memory IDs support a historical classification."}
        elif classification=="recurring_issue" and len(cited)<2:
            assessment={"classification":"related_historical_issue" if cited else "insufficient_history","memory_ids":cited,"explanation":"Fewer than two distinct retrieved feedback memories support a recurrence claim."}
        else:
            assessment["memory_ids"]=cited
        result["historical_assessment"]=assessment
        for issue in result.get("issues",[]):
            if not isinstance(issue,dict): continue
            ids=issue.get("historical_memory_ids",[])
            issue["historical_memory_ids"]=[str(mid) for mid in ids if str(mid) in valid_ids] if isinstance(ids,list) else []
            if issue.get("historical_classification") not in allowed:
                issue["historical_classification"]="insufficient_history"
                issue["historical_explanation"]="Groq did not return a valid historical classification."
            elif not isinstance(issue.get("historical_explanation"),str) or not issue.get("historical_explanation","").strip():
                issue["historical_classification"]="insufficient_history"
                issue["historical_memory_ids"]=[]
                issue["historical_explanation"]="Groq did not return a historical explanation."
            elif not valid_ids:
                issue["historical_classification"]="insufficient_history"
                issue["historical_memory_ids"]=[]
                issue["historical_explanation"]="No Hindsight memories were returned for comparison."
            elif issue.get("historical_classification")=="insufficient_history":
                issue["historical_memory_ids"]=[]
            elif issue.get("historical_classification")=="recurring_issue" and len(set(issue["historical_memory_ids"]))<2:
                issue["historical_classification"]="related_historical_issue" if issue["historical_memory_ids"] else "insufficient_history"
                issue["historical_explanation"]="Fewer than two distinct retrieved feedback memories support a recurrence claim."
            elif issue.get("historical_classification")!="insufficient_history" and not issue["historical_memory_ids"]:
                issue["historical_classification"]="insufficient_history"
                issue["historical_explanation"]="No supplied Hindsight IDs support this classification."
        used_ids=set(result["memory_influence"][i]["memory_id"] for i in range(len(result["memory_influence"])))
        if isinstance(result.get("historical_assessment"),dict):
            used_ids.update(result["historical_assessment"].get("memory_ids",[]))
        for issue in result.get("issues",[]):
            if isinstance(issue,dict): used_ids.update(issue.get("historical_memory_ids",[]))
        result["memory_used"] = bool(valid_ids & {str(mid) for mid in used_ids})
        return result
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise Unavailable("Invalid Groq response format") from exc

class Hindsight:

    def __init__(self):
        self.base = config.value(
            "HINDSIGHT_BASE_URL",
            "https://api.hindsight.ai",
        ).rstrip("/")

        self.key = config.value("HINDSIGHT_API_KEY")
        self.bank = config.value("HINDSIGHT_BANK_ID")

    @property
    def ready(self):
        return bool(self.key and self.bank)

    def call(self, path, body):
        if not self.ready:
            raise Unavailable("Hindsight is not configured")

        return post(
            self.base + path,
            {"Authorization": "Bearer " + self.key},
            body,
        )

    def recall(self, query):
        result = self.call(
            f"/v1/default/banks/{self.bank}/memories/recall",
            {"query": query, "limit": 5},
        )
        if not isinstance(result, dict) or "results" not in result or not isinstance(result.get("results"), list):
            raise Unavailable("Invalid Hindsight recall response")
        normalized = []
        for item in result.get("results") or []:
            if not isinstance(item, dict):
                raise Unavailable("Invalid Hindsight memory result")
            memory = item.get("memory") if isinstance(item.get("memory"), dict) else item
            memory_id = memory.get("id") or memory.get("memory_id") or item.get("id") or item.get("memory_id")
            if not memory_id or not str(memory_id).strip():
                raise Unavailable("Hindsight memory result has no ID")
            content = memory.get("text") or memory.get("content") or item.get("text") or item.get("content") or ""
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)
            if not content.strip():
                raise Unavailable("Hindsight memory result has no content")
            normalized.append({
                "id": str(memory_id).strip(),
                "text": content,
                "type": memory.get("type") or item.get("type"),
                "context": memory.get("context") or item.get("context") or "",
            })
        return normalized

    def retain(self, fid, text, analysis, canonical_issue=None, language="en"):
        content = (
            f"Feedback {fid} (original language: {language}): {text}\n"
            f"Canonical issue summary (English retrieval key): "
            f"{canonical_issue or 'unavailable'}\n"
            f"Issues: {', '.join(x['title'] for x in analysis.get('issues', []))}\n"
            f"Topics: {', '.join(analysis.get('topics', []))}"
        )

        return self.call(
            f"/v1/default/banks/{self.bank}/memories",
            {
                "items": [{
                    "content": content,
                    "document_id": fid,
                }]
            },
        )
