"""The language model. It explains; it never supplies a number.

Facts are finished sentences. An answer is used only if each of its numbers appears in a fact
about the same department, person or plan. Otherwise the calculated sentence is shown.
"""
import json
import logging
import os
import re
import time

log = logging.getLogger("workforce.llm")
GROQ = "https://api.groq.com/openai/v1"


class Busy(RuntimeError):
    """The model cannot answer now. The message is written for the user."""


def setup() -> tuple[str, str | None, str, str] | None:
    """-> key, address, text model, photo model. OPENAI_API_KEY wins; otherwise the Groq key already set on Render."""
    if key := os.getenv("OPENAI_API_KEY", "").strip():
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        return key, None, model, os.getenv("OPENAI_VISION_MODEL", model)
    if (key := os.getenv("LLM_API_KEY", "").strip()) and os.getenv("LLM_PROVIDER", "groq").lower() == "groq":
        return key, GROQ, os.getenv("LLM_MODEL") or "openai/gpt-oss-120b", os.getenv("LLM_VISION_MODEL") or "qwen/qwen3.8-27b"
    return None


def name() -> str:
    s = setup()
    return s[2] if s else "no AI key set"


def ask(prompt: str, image: str | None = None, patient=False) -> dict:
    """One question, one JSON object back."""
    from langchain_openai import ChatOpenAI            # slow to import, so only when needed
    from openai import OpenAIError, RateLimitError
    s = setup()
    if not s:
        raise Busy("No AI key is set on the server.")
    key, base, text_model, photo_model = s
    model = photo_model if image else text_model
    extra = {"reasoning_effort": "low"} if "gpt-oss" in model else {"reasoning_effort": "none"} if "qwen3" in model else {}
    chat = ChatOpenAI(model=model, api_key=key, base_url=base, temperature=0 if image else .2, timeout=60 if image else 25, max_retries=0, max_completion_tokens=4500 if image else 1500,
                      model_kwargs={"response_format": {"type": "json_object"}}, **({"extra_body": extra} if extra else {}))
    content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image}}] if image else prompt
    for attempt in (1, 2):
        try:
            out = chat.invoke([{"role": "user", "content": content}]).content
            return json.loads(re.search(r"\{.*\}", out if isinstance(out, str) else json.dumps(out), re.S).group(0))
        except RateLimitError as e:
            wait = e.response.headers.get("retry-after", "")
            if attempt == 1 and patient and re.fullmatch(r"\d+(\.\d+)?", wait) and float(wait) <= 15:
                time.sleep(float(wait) + .3)
                continue
            raise Busy("The AI's free limit is used up for the moment.") from None
        except OpenAIError as e:
            log.warning("model call failed: %s", type(e).__name__)
            raise Busy("The AI did not answer.") from None
        except (AttributeError, ValueError):
            raise Busy("The AI's answer was not complete.") from None


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def invented(text: str, facts: list[str], names: list[str] = ()) -> bool:
    """True if a sentence holds a number that no fact about the same names holds (rounding is allowed)."""
    value = lambda t: float(t.replace(",", ""))
    about = lambda f, who: any(n.casefold() in f.casefold() for n in who)
    for part in re.split(r"(?<=[.!?;])\s+|\n+", text):
        who = [n for n in names if n.casefold() in part.casefold()]
        usable = [f for f in facts if not who or about(f, who) or not about(f, names)]
        known = [value(t) for f in usable for t in NUMBER.findall(f)]
        for t in NUMBER.findall(part):
            digits = len(t.split(".")[1]) if "." in t else 0
            if not any(abs(round(k, digits) - value(t)) < 1e-9 for k in known):
                return True
    return False
