"""Optional AI second opinion for rows a person has to look at.

For REVIEW and UNMATCHED rows, an LLM (any OpenAI-compatible chat API; Groq by default) is shown
the farmer item and the top catalogue candidates with their pack-size variants, and asked which
candidate, if any, is the same product. The answer is written to the report as a suggestion.

It is deliberately **advisory**: it never changes a row's status and never writes to the
catalogue, so the update itself stays deterministic, explainable and runnable without an API key.
Off by default; enable with `ai.enabled: true` in settings or `--ai` on the command line.
The API key is read from an environment variable (default GROQ_API_KEY) or a git-ignored `.env`
file in the project folder; it is never logged or written to any output.
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .models import MatchResult, Status

log = logging.getLogger("product_sync")

SYSTEM_PROMPT = """You help a grocery e-commerce team match farmer delivery items to their catalogue.
Decide whether the farmer item is the SAME product as one of the numbered catalogue candidates.
Rules:
- Same product means the same fresh item and variety. A drink, pickle, powder, sweet or other
  product that only uses the item as an ingredient or flavour is NOT the same product.
- Different varieties are different products (raw banana vs nendran banana; red vs yellow capsicum),
  but local or Hindi names of the same item are the same product (palak = spinach, gobhi = cauliflower).
- If it is the same product, also pick the variant whose pack size equals the farmer's pack size;
  use null for the variant if none of them fits.
- If no candidate is the same product, answer match null.
Reply with JSON only: {"match": <candidate number or null>, "variant": <variant number or null>,
"confidence": <0.0-1.0>, "reason": "<one short sentence>"}"""


class AiError(RuntimeError):
    pass


@dataclass
class AiSuggestion:
    product: str | None
    variant: str | None
    confidence: float
    reason: str

    def text(self) -> str:
        if not self.product:
            return f"No match ({self.confidence:.0%}): {self.reason}"
        variant = f", variant {self.variant}" if self.variant else ", no fitting variant"
        return f"{self.product}{variant} ({self.confidence:.0%}): {self.reason}"


def load_api_key(env_name: str, project_dir: Path) -> str | None:
    key = os.environ.get(env_name)
    if key:
        return key.strip()
    env_file = project_dir / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == env_name:
                return value.strip().strip('"').strip("'") or None
    return None


class AiAdvisor:
    def __init__(self, cfg: dict, project_dir: Path, matcher):
        self.cfg = cfg
        self.matcher = matcher
        self.model = cfg.get("model", "openai/gpt-oss-120b")
        self.url = cfg.get("base_url", "https://api.groq.com/openai/v1").rstrip("/") + "/chat/completions"
        self.timeout = float(cfg.get("timeout_seconds", 45))
        self.max_rows = int(cfg.get("max_rows", 25))
        self.max_candidates = int(cfg.get("max_candidates", 5))
        env_name = cfg.get("api_key_env", "GROQ_API_KEY")
        self.key = load_api_key(env_name, project_dir)
        if not self.key:
            raise AiError(f"AI suggestions are enabled but no API key was found: set the {env_name} "
                          f"environment variable or put {env_name}=... in a .env file")

    # -- prompt -------------------------------------------------------------------------
    def _prompt(self, result: MatchResult) -> tuple[str, list]:
        f = result.farmer
        lines = [f"Farmer item: {f.name!r} (category: {f.category or 'unknown'}; "
                 f"pack size: {f.size or 'unknown'}; unit: {f.unit_raw or 'unknown'})", "", "Catalogue candidates:"]
        options = []
        for i, cand in enumerate(result.candidates[:self.max_candidates], start=1):
            product = self.matcher.products[cand.product_key]
            variants = [r for r in product.rows if r.index in set(cand.row_indices)]
            options.append((cand, variants))
            var_text = "; ".join(f"v{j}: {v.label}" for j, v in enumerate(variants, start=1))
            lines.append(f"{i}. {cand.product_name} [category: {variants[0].category if variants else '?'}; "
                         f"similarity {cand.score:.0f}/100] variants: {var_text}")
        return "\n".join(lines), options

    def _call(self, prompt: str) -> dict:
        body = {"model": self.model, "temperature": 0,
                "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"}}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Authorization": f"Bearer {self.key}",
                                              "Content-Type": "application/json", "User-Agent": "product-sync"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.load(resp)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise AiError(f"AI API returned HTTP {exc.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AiError(f"AI API not reachable: {exc}") from None
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise AiError("AI API returned an unexpected response") from None
        match = re.search(r"\{.*\}", content or "", re.DOTALL)
        if not match:
            raise AiError("AI answer was not JSON")
        try:
            return json.loads(match.group(0))
        except ValueError:
            raise AiError("AI answer was not valid JSON") from None

    def suggest(self, result: MatchResult) -> AiSuggestion | None:
        if not result.candidates:
            return None
        prompt, options = self._prompt(result)
        answer = self._call(prompt)
        try:
            confidence = max(0.0, min(1.0, float(answer.get("confidence") or 0)))
        except (TypeError, ValueError):
            confidence = 0.0
        reason = str(answer.get("reason") or "").strip()[:300]
        choice = answer.get("match")
        if not isinstance(choice, int) or not 1 <= choice <= len(options):
            return AiSuggestion(None, None, confidence, reason)
        cand, variants = options[choice - 1]
        v = answer.get("variant")
        variant = variants[v - 1].label if isinstance(v, int) and 1 <= v <= len(variants) else None
        return AiSuggestion(cand.product_name, variant, confidence, reason)

    def advise(self, results: list[MatchResult]) -> int:
        """Attach suggestions to REVIEW/UNMATCHED results. Returns how many were made."""
        todo = [r for r in results if r.status in (Status.REVIEW, Status.UNMATCHED) and r.candidates]
        if len(todo) > self.max_rows:
            log.warning("AI: %d rows need advice; only the first %d are sent (ai.max_rows)", len(todo), self.max_rows)
            todo = todo[:self.max_rows]
        done = 0
        for r in todo:
            try:
                r.ai = self.suggest(r)
            except AiError as exc:
                log.warning("AI suggestion for '%s' failed: %s", r.farmer.name, exc)
                if "HTTP 401" in str(exc) or "not reachable" in str(exc):
                    log.warning("AI: stopping after this error; the run continues without suggestions")
                    break
                continue
            if r.ai:
                done += 1
                log.info("  AI  %-24s -> %s", r.farmer.name[:24], r.ai.text())
        return done
