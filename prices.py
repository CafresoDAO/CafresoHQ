"""What a job costs, in US dollars, as far as the office can tell.

    free      the model runs on this computer
    plan      a subscription the person already pays for (Claude Code, Codex)
    metered   paid by the token, at a price the service told us or one listed here
    unknown   paid by the token, at a price the office does not know

An unknown price is said to be unknown. It is never counted as nothing.

Dollars per million tokens (new input, repeated input, output), read from the
services' own price pages on 2026-12-23. Longer prompts, batches and taxes can
make a bill differ, so every screen says "about". OpenRouter sends the real
cost with each answer, and that is used instead.
    https://platform.claude.com/docs/en/about-claude/pricing
    https://developers.openai.com/api/docs/pricing
    https://ai.google.dev/gemini-api/docs/pricing
"""
import re

_LISTED = {
    'anthropic-api': {
        'claude-fable-5-2': (8, .2, 40), 'claude-opus-5-6': (4, .2, 20), 'claude-sonnet-5-6': (2, .1, 10),
        # Prompts over 100,000 tokens cost five times this.
        'claude-haiku-5-5': (.1, .01, .5),
        'claude-fable-5-1': (10, .25, 50), 'claude-fable-5': (10, 1, 50), 'claude-opus-5-5': (4, .2, 20),
        'claude-opus-5': (5, .5, 25), 'claude-opus-4-8': (5, .5, 25), 'claude-opus-4-7': (5, .5, 25),
        'claude-opus-4-6': (5, .5, 25), 'claude-opus-4-5': (5, .5, 25), 'claude-sonnet-5-5': (2, .1, 10),
        'claude-sonnet-5': (2, .2, 10), 'claude-sonnet-4-6': (3, .3, 15), 'claude-sonnet-4-5': (3, .3, 15),
        'claude-haiku-4-5': (1, .1, 5),
    },
    'openai': {
        'gpt-6.3-astra': (8, .4, 40), 'gpt-6.2-astra': (8, .4, 40), 'gpt-6-astra': (10, 1, 50),
        'gpt-6.2-sol': (2, .1, 10), 'gpt-6.1-sol': (2, .1, 10), 'gpt-6-sol': (2, .2, 10),
        'gpt-6.1-terra': (1, .05, 5), 'gpt-6-luna': (.1, .01, .5),
        'gpt-5.6-sol': (5, .5, 30), 'gpt-5.6-terra': (2, .2, 12), 'gpt-5.6-luna': (.2, .02, 1.2),
        'gpt-5.5': (5, .5, 30), 'gpt-5.4': (2.5, .25, 15), 'gpt-5.4-mini': (.75, .075, 4.5),
        'gpt-5.4-nano': (.2, .02, 1.25), 'gpt-5.2': (1.75, .175, 14), 'gpt-5.1': (1.25, .125, 10),
        'gpt-4.1': (2, .5, 8), 'gpt-4.1-mini': (.4, .1, 1.6), 'gpt-4o': (2.5, 1.25, 10), 'gpt-4o-mini': (.15, .075, .6),
    },
    'gemini-api': {
        # The Flash prices are the ones from 2027-01-01; until then they are half.
        # Repeated input is counted in full: its price was not read.
        'gemini-4-argon': (4, 4, 20), 'gemini-3.8-flash': (1.5, 1.5, 7.5), 'gemini-3.6-flash': (1.5, 1.5, 7.5),
        'gemini-3.5-flash-lite': (.3, .3, 2.5), 'gemini-3.1-flash-lite': (.25, .25, 1.5),
        'gemini-3.1-pro-preview': (2, 2, 12), 'gemini-3-flash-preview': (.5, .5, 3), 'gemini-2.5-pro': (1.25, 1.25, 10),
    },
}
_TELLS_US = ('openrouter', 'custom')          # may send the cost with the answer
_DATED = re.compile(r'-(\d{8}|\d{4}-\d{2}-\d{2}|latest)$')


def _price(driver, model):
    name = str(model or '').strip().lower().rsplit('/', 1)[-1]
    listed = _LISTED.get(driver, {})
    return listed.get(name) or listed.get(_DATED.sub('', name))


def billing(manifest, model):
    hint, driver = manifest.get('costHint'), manifest.get('id')
    if hint == 'free-local':
        return 'free'
    if hint == 'subscription':
        return 'plan'
    return 'metered' if driver == 'openrouter' or _price(driver, model) else 'unknown'


def cost(manifest, model, used_in, used_out, repeated=0, told=None):
    """Dollars for one answer, or None when the office cannot tell."""
    driver = manifest.get('id')
    if manifest.get('costHint') in ('free-local', 'subscription'):
        return 0.0
    if driver in _TELLS_US and isinstance(told, (int, float)) and not isinstance(told, bool) and told >= 0:
        return float(told)
    p = _price(driver, model)
    if not p:
        return None
    repeated = max(0, min(int(repeated or 0), used_in))
    return ((used_in - repeated) * p[0] + repeated * p[1] + used_out * p[2]) / 1e6
