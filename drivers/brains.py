"""Which AI answers when the chosen one does not.

An office names its brain by a prefixed id, "lmstudio:qwen/qwen3-8b". This
module turns that id into a driver, and picks a stand-in for a brain that is
down. The page asks through GET /agent/backup and the night shift asks
directly, so a chat at noon and a mission at 3am follow the same rules.

The rule that matters: words meant for a brain on this computer never go to a
company's servers just because that brain is off. Automatic backup keeps a
local office local. It also never starts spending on a pay-as-you-go key. Both
are open to a person who picks that backup by name.
"""
import threading
import time

from . import hermes as _hermes

AUTO, OFF = 'auto', 'off'

# The page's prefix -> the driver's id, where the two differ.
_DRIVER_OF = {'claudecode': 'claude-code', 'cafresohq': 'claude-code'}
_NAMES = {'claudecode': 'Claude Code', 'cafresohq': 'Claude Code', 'codex': 'Codex',
          'gemini': 'Gemini', 'gemini-api': 'Gemini', 'google': 'Gemini', 'anthropic': 'Claude',
          'anthropic-api': 'Claude', 'openai': 'OpenAI', 'openrouter': 'OpenRouter', 'groq': 'Groq',
          'lmstudio': 'LM Studio', 'ollama': 'Ollama', 'hermes': 'Hermes', 'custom': 'your own AI'}
_LOCAL = ('lmstudio', 'ollama')


def split(model_id):
    """'ollama:qwen3:8b' -> ('ollama', 'qwen3:8b')."""
    where, _, model = str(model_id or '').partition(':')
    return (where, model) if where in _NAMES else ('', '')


def name_of(model_id):
    return _NAMES.get(split(model_id)[0], 'that AI')


def driver_for(model_id):
    """(driver, model) for a brain this server can call by itself, else
    (None, ''). Not for 'anthropic:' and 'google:', whose keys live in the
    browser, nor 'hermes:', which has its own config."""
    from . import get
    where, model = split(model_id)
    if where in ('', 'hermes', 'anthropic', 'google'):
        return None, ''
    drv = get(_DRIVER_OF.get(where, where))
    return (drv, model) if drv else (None, '')


def runs_in_cloud(model):
    """Ollama lists models that run on Ollama's servers next to real ones."""
    return str(model or '').endswith(('-cloud', ':cloud'))


def is_private(model_id):
    """True when these words stay on machines the member chose. Anything we
    cannot place counts as private: guessing wrong the other way leaks."""
    where, model = split(model_id)
    if where in _LOCAL:
        return not runs_in_cloud(model)
    if where == 'hermes':
        from night_runner import read_model_config
        cfg = read_model_config(_hermes.home())
        if not cfg['ok']:
            return False                    # nothing set up: nothing to keep in
        return bool(cfg['base_url']) and cfg['raw_provider'] not in ('openrouter', 'gemini', 'groq')
    return where in ('custom', '')


# ── What could stand in ─────────────────────────────────────────────────────
_LOOK_TTL_S = 20
_seen = {}
_seen_lock = threading.Lock()


def _look(driver_id):
    """detect() with the live probe, remembered briefly: several coworkers can
    hit the same dead brain in the same second."""
    from . import get
    now = time.time()
    with _seen_lock:
        hit = _seen.get(driver_id)
        if hit and now - hit[0] < _LOOK_TTL_S:
            return hit[1]
    drv = get(driver_id)
    try:
        found = drv.detect(probe_version=True) if drv else {}
    except Exception:
        found = {}
    with _seen_lock:
        _seen[driver_id] = (time.time(), found)
    return found


def forget():
    with _seen_lock:
        _seen.clear()


def _local_models(shared):
    """Local models that could answer now, the ones already in memory first."""
    ready, rest = [], []
    for where in _LOCAL:
        if where == 'lmstudio' and shared:
            continue                # that address is the Cafreso brain here
        found = _look(where)
        if found.get('version') != 'reachable':
            continue
        loaded = [m for m in (found.get('loaded') or []) if not runs_in_cloud(m)]
        ready += ['%s:%s' % (where, m) for m in loaded]
        if not loaded:
            # Only the first: working down a disk full of models would load
            # each in turn, some of them too big for the computer.
            rest += ['%s:%s' % (where, m) for m in (found.get('models') or []) if not runs_in_cloud(m)][:1]
    return ready + rest


def _cloud_brains(shared):
    """Connected brains that add no bill by being used."""
    out = ['hermes:hermes-agent'] if shared else []
    for driver_id, model_id in (('claude-code', 'claudecode:sonnet'), ('codex', 'codex:gpt-4.1')):
        found = _look(driver_id)
        if (found.get('installed') and found.get('authenticated') and not found.get('probeError')
                and found.get('auth') != 'api-key'):
            out.append(model_id)
    if _look('openrouter').get('authenticated'):
        out.append('openrouter:openrouter/free')
    return out


def backup_for(model_id, choice=AUTO, shared=False):
    """The brain to try when `model_id` does not answer, '' for none.
    `choice` is 'auto', 'off' or a model id. `shared` is whether this office
    comes with the Cafreso brain."""
    choice = str(choice or AUTO).strip()
    if choice == OFF:
        return ''
    if choice != AUTO:
        return choice if split(choice)[0] and choice != model_id else ''
    where = split(model_id)[0]
    private = is_private(model_id) and not (shared and where == 'hermes')
    options = _local_models(shared) if private else _cloud_brains(shared) + _local_models(shared)
    for option in options:
        # A cloud service that is down is down for all of its models. A local
        # app is not: one model failing to load says nothing about the next.
        if option != model_id and (split(option)[0] != where or where in _LOCAL):
            return option
    return ''


# ── Resting: a brain that just failed is not asked again straight away ──────
_REST_S = (60, 120, 300)
_resting = {}


def rest(model_id):
    with _seen_lock:
        n = _resting.get(model_id, (0, 0))[1]
        _resting[model_id] = (time.time() + _REST_S[min(n, len(_REST_S) - 1)], n + 1)


def is_resting(model_id):
    with _seen_lock:
        return _resting.get(model_id, (0, 0))[0] > time.time()


def recovered(model_id):
    with _seen_lock:
        _resting.pop(model_id, None)


__all__ = ['AUTO', 'OFF', 'backup_for', 'driver_for', 'forget', 'is_private',
           'is_resting', 'name_of', 'recovered', 'rest', 'runs_in_cloud', 'split']
