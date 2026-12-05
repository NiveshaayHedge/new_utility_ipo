"""Gemini access for the agent.

Two models: PRO for judgement (analysis, composition, quality, lesson
distillation) and FAST for bulk extraction from DRHP text. Structured output
goes through LangChain; Google-Search grounding uses the native google-genai
client because that is where the tool is exposed reliably.
"""
from __future__ import annotations

import concurrent.futures
import logging
import time
from typing import Any, Callable, Type, TypeVar

from pydantic import BaseModel

from modules.ipo.agent import config as cfg

logger = logging.getLogger(__name__)
T = TypeVar('T', bound=BaseModel)

_TRANSIENT = ('429', '503', '500', 'RESOURCE_EXHAUSTED', 'UNAVAILABLE', 'DEADLINE', 'timeout', 'Timeout', 'hard deadline')

# One shared pool; a call that overruns its deadline is abandoned (its thread
# finishes or dies on its own) and the caller retries or fails cleanly.
_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix='ipo-agent-llm')


class LLMTimeout(TimeoutError):
    pass


def with_deadline(fn: Callable[[], Any], seconds: float, label: str = 'llm call') -> Any:
    """Run fn() in the pool and give up after `seconds`. The client library's own
    timeout is not reliable for stalled streams, so this is the hard guarantee."""
    fut = _POOL.submit(fn)
    try:
        return fut.result(timeout=seconds)
    except concurrent.futures.TimeoutError:
        fut.cancel()
        raise LLMTimeout(f'{label} exceeded hard deadline of {int(seconds)}s')


def _chat(model: str, temperature: float | None = None):
    from langchain_google_genai import ChatGoogleGenerativeAI
    return ChatGoogleGenerativeAI(
        model=model,
        temperature=cfg.LLM_TEMPERATURE if temperature is None else temperature,
        google_api_key=cfg.GEMINI_API_KEY,
        timeout=cfg.LLM_TIMEOUT_S,
        max_retries=1,
    )


def pro(temperature: float | None = None):
    return _chat(cfg.PRO_MODEL, temperature)


def fast(temperature: float | None = None):
    return _chat(cfg.FAST_MODEL, temperature)


def _usage(raw) -> dict[str, int]:
    u = getattr(raw, 'usage_metadata', None) or {}
    return {'input_tokens': int(u.get('input_tokens', 0) or 0),
            'output_tokens': int(u.get('output_tokens', 0) or 0),
            'total_tokens': int(u.get('total_tokens', 0) or 0)}


def _is_transient(err: Exception) -> bool:
    s = f'{type(err).__name__}: {err}'
    return any(k in s for k in _TRANSIENT)


def structured(llm, schema: Type[T], system: str, user: str, tries: int = 3) -> tuple[T, dict[str, Any]]:
    """Call `llm` and parse the answer into `schema`.

    Retries once with a repair hint on a parsing failure and with backoff on
    transient API errors. Returns (parsed, usage)."""
    from langchain_core.messages import HumanMessage, SystemMessage
    runner = llm.with_structured_output(schema, include_raw=True)
    messages = [SystemMessage(content=system), HumanMessage(content=user)]
    usage = {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0, 'calls': 0}
    last_err: Exception | None = None
    for attempt in range(1, tries + 1):
        try:
            out = with_deadline(lambda: runner.invoke(messages), cfg.LLM_TIMEOUT_S, f'structured {schema.__name__}')
            usage['calls'] += 1
            for k, v in _usage(out.get('raw')).items():
                usage[k] += v
            if out.get('parsing_error') is None and out.get('parsed') is not None:
                return out['parsed'], usage
            last_err = out.get('parsing_error') or RuntimeError('empty structured response')
            logger.warning(f"structured parse failed (attempt {attempt}): {last_err}")
            messages.append(HumanMessage(content=(
                'Your previous answer did not match the required JSON schema: '
                f'{str(last_err)[:500]}. Answer again, strictly following the schema. '
                'Use empty strings or empty lists for anything not found.')))
        except Exception as e:  # noqa: BLE001
            last_err = e
            if _is_transient(e) and attempt < tries:
                wait = 8 * attempt
                logger.warning(f"LLM transient error, retrying in {wait}s: {e}")
                time.sleep(wait)
                continue
            raise
    raise RuntimeError(f'structured output failed after {tries} tries: {last_err}')


def text(llm, system: str, user: str, tries: int = 3) -> tuple[str, dict[str, Any]]:
    from langchain_core.messages import HumanMessage, SystemMessage
    last_err = None
    for attempt in range(1, tries + 1):
        try:
            out = with_deadline(lambda: llm.invoke([SystemMessage(content=system), HumanMessage(content=user)]),
                                cfg.LLM_TIMEOUT_S, 'text call')
            return (out.content if isinstance(out.content, str) else str(out.content)), _usage(out)
        except Exception as e:  # noqa: BLE001
            last_err = e
            if _is_transient(e) and attempt < tries:
                time.sleep(8 * attempt)
                continue
            raise
    raise RuntimeError(f'text call failed: {last_err}')


_REDIRECT_CACHE: dict[str, str] = {}


def resolve_source(uri: str) -> str:
    """Grounding returns opaque redirect links; follow them once to the real page URL."""
    if not uri or 'grounding-api-redirect' not in uri:
        return uri
    if uri in _REDIRECT_CACHE:
        return _REDIRECT_CACHE[uri]
    final = uri
    try:
        import httpx
        with httpx.Client(follow_redirects=True, timeout=10, verify=False,
                          headers={'User-Agent': 'Mozilla/5.0'}) as c:
            r = c.head(uri)
            if r.url and 'grounding-api-redirect' not in str(r.url):
                final = str(r.url)
            elif r.status_code >= 400:
                r = c.get(uri)
                if r.url and 'grounding-api-redirect' not in str(r.url):
                    final = str(r.url)
    except Exception as e:  # noqa: BLE001
        logger.info(f'redirect resolve failed for {uri[:60]}: {e}')
    _REDIRECT_CACHE[uri] = final
    return final


def grounded_search(prompt: str, model: str | None = None, tries: int = 3) -> dict[str, Any]:
    """Ask Gemini with Google Search grounding. Returns text + resolved sources."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=cfg.GEMINI_API_KEY)
    model = model or cfg.PRO_MODEL
    last_err = None
    for attempt in range(1, tries + 1):
        try:
            t0 = time.time()
            resp = with_deadline(lambda: client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                    temperature=0.1,
                ),
            ), cfg.LLM_TIMEOUT_S, 'grounded search')
            sources = []
            try:
                gm = resp.candidates[0].grounding_metadata
                for ch in (gm.grounding_chunks or [])[:12]:
                    if ch.web:
                        sources.append({'title': ch.web.title or '', 'uri': resolve_source(ch.web.uri or '')})
            except Exception:  # noqa: BLE001
                pass
            um = getattr(resp, 'usage_metadata', None)
            usage = {'input_tokens': int(getattr(um, 'prompt_token_count', 0) or 0),
                     'output_tokens': int(getattr(um, 'candidates_token_count', 0) or 0),
                     'total_tokens': int(getattr(um, 'total_token_count', 0) or 0), 'calls': 1}
            return {'text': resp.text or '', 'sources': sources, 'usage': usage,
                    'ms': int((time.time() - t0) * 1000), 'model': model}
        except Exception as e:  # noqa: BLE001
            last_err = e
            if _is_transient(e) and attempt < tries:
                time.sleep(10 * attempt)
                continue
            raise
    raise RuntimeError(f'grounded search failed: {last_err}')


def embed(texts: list[str], task: str = 'RETRIEVAL_DOCUMENT') -> list[list[float] | None]:
    """Gemini embeddings (fixed dimensionality). Returns None per text on failure so
    callers degrade to scope-only retrieval instead of failing a run."""
    texts = [(t or '').strip()[:6000] for t in texts]
    if not any(texts):
        return [None for _ in texts]
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=cfg.GEMINI_API_KEY)
        out: list[list[float] | None] = []
        for i in range(0, len(texts), 32):
            chunk = texts[i:i + 32]
            resp = with_deadline(lambda: client.models.embed_content(
                model=cfg.EMBED_MODEL, contents=[t or ' ' for t in chunk],
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=cfg.EMBED_DIMS)),
                60, 'embed')
            out.extend([list(e.values) if e and e.values else None for e in resp.embeddings])
        return out
    except Exception as e:  # noqa: BLE001
        logger.warning(f'embedding failed: {e}')
        return [None for _ in texts]


def cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    import math
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class Usage:
    """Accumulates token usage + timings across a run, for methodology_json."""

    def __init__(self):
        self.items: list[dict[str, Any]] = []

    def add(self, step: str, usage: dict[str, Any] | None, ms: int, model: str = ''):
        u = dict(usage or {})
        u.update({'step': step, 'ms': ms, 'model': model})
        self.items.append(u)

    def totals(self) -> dict[str, int]:
        return {
            'input_tokens': sum(i.get('input_tokens', 0) for i in self.items),
            'output_tokens': sum(i.get('output_tokens', 0) for i in self.items),
            'calls': sum(i.get('calls', 1) for i in self.items),
            'ms': sum(i.get('ms', 0) for i in self.items),
        }
