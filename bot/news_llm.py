"""Gemini news fallback (google-genai on Vertex). No Playwright dependency."""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING

from .gcp_env import (
    log_vertex_config_missing_once,
    resolve_credentials_path,
    resolve_gcp_project_id,
    resolve_gcp_region,
)
from .intro_parse import IntroHints

if TYPE_CHECKING:
    from google import genai

_genai_client: genai.Client | None = None
_genai_init_error: str | None = None
_config_warned = False

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_MAX_LLM_ATTEMPTS = 3
_RETRY_BACKOFF_S = (0.4, 0.9)


def ensure_genai_client(
    *,
    gcp_project_id: str | None,
    gcp_region: str,
    gcp_credentials_path: str | None,
) -> bool:
    global _genai_client, _genai_init_error, _config_warned
    if _genai_client is not None:
        return True
    if _genai_init_error:
        return False

    project = resolve_gcp_project_id(gcp_project_id)
    region = resolve_gcp_region(gcp_region)
    creds_path = resolve_credentials_path(gcp_credentials_path)

    if not project or not creds_path:
        if not _config_warned:
            log_vertex_config_missing_once()
            _config_warned = True
        _genai_init_error = "missing project or credentials"
        return False

    try:
        from google import genai
        from google.oauth2 import service_account

        credentials = service_account.Credentials.from_service_account_file(
            creds_path,
            scopes=["https://www.googleapis.com/auth/cloud-platform"],
        )
        _genai_client = genai.Client(
            vertexai=True,
            project=project,
            location=region,
            credentials=credentials,
        )
        print(
            json.dumps(
                {
                    "news_llm_provider": "google_genai_vertex",
                    "gcp_project": project,
                    "gcp_region": region,
                },
                ensure_ascii=False,
            )
        )
        return True
    except Exception as exc:
        _genai_init_error = str(exc)
        print(json.dumps({"news_llm_init_error": str(exc)}, ensure_ascii=False))
        return False


def is_retryable_llm_error(exc: BaseException) -> bool:
    try:
        from google.genai import errors

        if isinstance(exc, errors.APIError):
            return int(exc.code) in _RETRYABLE_STATUS
    except Exception:
        pass
    low = str(exc).lower()
    return any(
        token in low
        for token in ("429", "resource exhausted", "503", "502", "504", "500")
    )


def _extract_json_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def parse_action_json(raw: str) -> tuple[str, str, float]:
    """Parse Gemini JSON: action, reason, confidence in [0, 1]."""
    cleaned = re.sub(r"```(?:json)?", "", raw, flags=re.IGNORECASE).strip().strip("`")
    data: dict | None = None

    for candidate in (cleaned, _extract_json_object(cleaned)):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            data = parsed
            break

    if data is None:
        action_m = re.search(
            r'["\']?action["\']?\s*:\s*["\']?(buy|sell|hold)["\']?',
            cleaned,
            re.I,
        )
        if not action_m:
            raise ValueError("no JSON action in LLM response")
        reason_m = re.search(
            r'["\']?reason["\']?\s*:\s*["\']([^"\']*)["\']',
            cleaned,
            re.I,
        )
        conf_m = re.search(
            r'["\']?confidence["\']?\s*:\s*([\d.]+)',
            cleaned,
            re.I,
        )
        conf = float(conf_m.group(1)) if conf_m else 0.7
        return action_m.group(1).lower(), reason_m.group(1) if reason_m else "", conf

    action = str(data.get("action", "hold")).lower().strip()
    reason = str(data.get("reason", "")).strip()
    try:
        confidence = float(data.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))
    if action not in ("buy", "sell", "hold"):
        action = "hold"
    return action, reason, confidence


def build_llm_prompt(
    line: str,
    *,
    last: float,
    titles_qty: int,
    cash_eur: float,
    sim_context: str = "",
    intro_hints: IntroHints | None = None,
    rel_perf_eur: float | None = None,
) -> str:
    hints = intro_hints or IntroHints()
    ctx_block = f"\nContexte simulation:\n{sim_context.strip()}\n" if sim_context else ""
    hints_block = ""
    if hints.summary_for_llm:
        hints_block = f"\nRepères intro: {hints.summary_for_llm}\n"
    rel_max = hints.expected_rel_max_eur
    if rel_max is None and sim_context:
        # Fallback when hints omit range but session block includes Notation line.
        m = re.search(
            r"performance relative attendue\s+([0-9][0-9\s]*)\s*€\s*et\s*([0-9][0-9\s]*)\s*€",
            sim_context.replace("\u202f", " "),
            re.I,
        )
        if m:
            from .parse import parse_euro_number

            rel_max = parse_euro_number(m.group(2))
    grade_block = ""
    if rel_max is not None:
        lo = hints.expected_rel_min_eur if hints.expected_rel_min_eur is not None else 0.0
        grade_block = (
            f"\nNotation SimTrade (70 pts performance) — plafond propre à CETTE simulation: "
            f"gain RELATIF attendu entre {lo:.0f} € et {rel_max:.0f} € vs ne rien faire "
            f"(cash+titres du premier instant, sans vos ordres). "
            f"Viser ~{rel_max:.0f} € pour ce scénario (pas un plafond fixe global).\n"
        )
        if rel_perf_eur is not None:
            grade_block += f"Performance relative actuelle: {rel_perf_eur:.0f} €.\n"

    return (
        "Tu es un trader quantitatif dans SimTrade (simulation pédagogique, fil d'actualités en français).\n"
        "Objectif: maximiser la performance RELATIVE vs ne rien faire (garder la position initiale).\n"
        f"{ctx_block}{grade_block}{hints_block}"
        f"État marché: cours {last:.2f} € | position {titles_qty} titres | "
        f"trésorerie {cash_eur:.2f} €\n\n"
        f'Fil d\'actualités: "{line}"\n\n'
        "Vocabulaire fréquent: récolte (Mt), consensus, résultats/CLTB, AG, subventions, météo/sécheresse, "
        "stocks mondiaux, rumeur, recommandation d'analyste, OPA/offre publique, tender (SunCar).\n"
        "Ne pas trader sur information privée/non divulguée (actualité bleue BioCellTech).\n"
        "Décision:\n"
        "- buy: signal haussier clair (surprise positive vs attentes du marché)\n"
        "- sell: signal baissier clair (mauvaise nouvelle, déception vs consensus)\n"
        "- hold: neutre, rappel, ouverture/fermeture, conforme aux attentes, faible impact, ambigu\n\n"
        'Réponds UNIQUEMENT par un objet JSON valide (pas de markdown):\n'
        '{"action":"buy"|"sell"|"hold","reason":"une phrase en français","confidence":0.0-1.0}'
    )


def _gemini_classify_sync(client: genai.Client, prompt: str, model: str) -> str:
    from google.genai import types

    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.1,
            max_output_tokens=512,
            response_mime_type="application/json",
        ),
    )
    text = (getattr(response, "text", None) or "").strip()
    if text:
        return text
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        parts = candidates[0].content.parts
        return "".join(getattr(p, "text", "") for p in parts).strip()
    return ""


async def gemini_classify(
    prompt: str,
    model: str,
    timeout_s: float,
    *,
    gcp_project_id: str | None,
    gcp_region: str,
    gcp_credentials_path: str | None,
) -> str:
    if not ensure_genai_client(
        gcp_project_id=gcp_project_id,
        gcp_region=gcp_region,
        gcp_credentials_path=gcp_credentials_path,
    ):
        raise RuntimeError("genai client not configured")

    assert _genai_client is not None
    last_error: BaseException | None = None

    for attempt in range(1, _MAX_LLM_ATTEMPTS + 1):
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_gemini_classify_sync, _genai_client, prompt, model),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            raise
        except Exception as exc:
            last_error = exc
            if attempt >= _MAX_LLM_ATTEMPTS or not is_retryable_llm_error(exc):
                raise
            code = getattr(exc, "code", None)
            print(
                json.dumps(
                    {
                        "news_llm_retry": attempt,
                        "status": code,
                        "error": str(exc)[:200],
                        "model": model,
                    },
                    ensure_ascii=False,
                )
            )
            await asyncio.sleep(_RETRY_BACKOFF_S[min(attempt - 1, len(_RETRY_BACKOFF_S) - 1)])

    if last_error:
        raise last_error
    raise RuntimeError("gemini classify failed without error")
