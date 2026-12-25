"""Driver registry — one instance per backend, keyed by manifest id.

serve.py (and later night_runner) look drivers up here and speak only the
contract in base.py. Order matters only for display. DRIVER_CONTRACT.md §5's
decomposition plan is complete: Claude Code, Codex, the local-HTTP family
(ollama/lmstudio/openrouter/groq/gemini-api), Gemini CLI, and Hermes all sit
behind the same five calls now.
"""
import os
import pathlib

# Load repository .env if present
_env_path = pathlib.Path(__file__).resolve().parent.parent / '.env'
if _env_path.is_file():
    try:
        with open(_env_path, 'r', encoding='utf-8') as _env_f:
            for _line in _env_f:
                _line = _line.strip()
                if _line and not _line.startswith('#') and '=' in _line:
                    _k, _v = _line.split('=', 1)
                    _k = _k.strip()
                    _v = _v.strip().strip('\'"')
                    if _k and _k not in os.environ:
                        os.environ[_k] = _v
    except Exception:
        pass

from .base import Driver, DriverError, TaskHandle   # noqa: F401 — re-export
from .claude_code import ClaudeCodeDriver
from .codex import CodexDriver
from .gemini_cli import GeminiCliDriver
from .local_http import (AnthropicDriver, CustomDriver, GeminiDriver,
                         GroqDriver, LMStudioDriver, OllamaDriver,
                         OpenAIDriver, OpenRouterDriver)
from .hermes import HermesDriver
from . import brains   # noqa: F401 — used by serve.py and night_runner

DRIVERS = {}
for _drv in (ClaudeCodeDriver(), CodexDriver(), GeminiCliDriver(),
             LMStudioDriver(), OllamaDriver(), OpenRouterDriver(),
             GroqDriver(), GeminiDriver(), OpenAIDriver(), AnthropicDriver(),
             CustomDriver(), HermesDriver()):
    DRIVERS[_drv.MANIFEST['id']] = _drv

def get(driver_id):
    """Driver instance for id, or None."""
    return DRIVERS.get(str(driver_id or '').strip())
