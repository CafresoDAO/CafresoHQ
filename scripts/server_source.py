"""The office server's own source, for suites that read or lift pieces of it.

The server is serve.py plus the modules split out of it. A suite asks for
"the server" here, so moving a function between them does not break it.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = ('serve.py', 'library.py', 'web_tools.py')


def server_source():
    return '\n\n'.join((ROOT / f).read_text(encoding='utf-8') for f in FILES)
