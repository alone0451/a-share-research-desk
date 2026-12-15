"""Handle one local window request on stdin/stdout."""
import json
import sys

from server import dashboard_view, dispatch

try:
    req = json.load(sys.stdin)
    path = req['path']
    value = dashboard_view() if path == 'dashboard' else dispatch('/api/' + path, req['body'])
    print(json.dumps(value, ensure_ascii=False, allow_nan=False))
except Exception as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(1)
