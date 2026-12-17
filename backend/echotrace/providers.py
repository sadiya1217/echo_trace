
import json
import urllib.request
import urllib.error

from . import config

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
        details = exc.read().decode("utf-8", errors="replace")
        raise Unavailable(
            f"HTTP {exc.code}: {details[:1000]}"
        ) from exc

    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
    ) as exc:
        raise Unavailable(type(exc).__name__) from exc

def analyze(text, language, memories):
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

        issue = (
            "Payment without order confirmation"
            if pay and order
            else "Customer feedback requires review"
        )

        cps = [ord(ch) for ch in text]

        detected = (
            "hi" if any(0x0900 <= cp <= 0x097F for cp in cps)
            else "te" if any(0x0C00 <= cp <= 0x0C7F for cp in cps)
            else "ta" if any(0x0B80 <= cp <= 0x0BFF for cp in cps)
            else "en"
        )

        return {
            "detected_language": detected,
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
        }

    context = "\n".join(
        "- " + m.get("text", "") + " [memory " + str(m.get("id", "")) + "]"
        for m in memories
    )

    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "detected_language": {"type": "string"},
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
                        "severity": {
                            "type": "string",
                            "enum": ["low", "medium", "high"],
                        },
                        "evidence": {"type": "string"},
                    },
                    "required": ["title", "severity", "evidence"],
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
        },
        "required": [
            "detected_language",
            "sentiment",
            "topics",
            "keywords",
            "issues",
            "insight",
            "memory_influence",
        ],
    }

    prompt = (
        f"Analyze original customer feedback. Preserve evidence text. "
        f"Reply insight in {language}. Use only supplied memory IDs; "
        f"explain what influenced analysis. Memories:\n"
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
        return json.loads(res["choices"][0]["message"]["content"])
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

    def recall(self, text):
        result = self.call(
            f"/v1/default/banks/{self.bank}/memories/recall",
            {"query": text, "limit": 5},
        )

        return result.get("results", [])

    def retain(self, fid, text, analysis):
        content = (
            f"Feedback {fid}: {text}\n"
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