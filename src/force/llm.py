from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from force.models import ENDPOINTS, MODEL_KEYS

REPLY_TIMEOUT_SECONDS = 600


class ModelError(Exception):
    pass


def complete(model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Ask a chat model for its next message, over the OpenAI-style interface every provider here offers.

    The model is named provider/name. Returns the reply message: its 'content', and 'tool_calls' when it asks to use tools.
    """
    provider, _, name = model.partition("/")
    if provider not in ENDPOINTS:
        raise ModelError(f"Force cannot call models from '{provider}'. Use one of: {', '.join(ENDPOINTS)}.")
    body: dict[str, Any] = {"model": name, "messages": messages, "temperature": 0}
    if tools:
        body["tools"] = tools
    key = os.environ.get(MODEL_KEYS.get(provider, ""), "")
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key != "" else {})}
    request = urllib.request.Request(f"{ENDPOINTS[provider]}/chat/completions", data=json.dumps(body).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REPLY_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return dict(payload["choices"][0]["message"])
    except urllib.error.HTTPError as refused:
        raise ModelError(f"{provider} refused the request ({refused.code}): {refused.read(2000).decode('utf-8', errors='replace')}") from refused
    except (urllib.error.URLError, TimeoutError, OSError) as unreachable:
        raise ModelError(f"could not reach {provider}: {unreachable}") from unreachable
    except (ValueError, KeyError, IndexError, TypeError) as odd:
        raise ModelError(f"{provider} sent a reply Force could not read: {odd}") from odd
