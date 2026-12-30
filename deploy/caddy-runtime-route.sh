#!/bin/sh
# Add (or replace) a /studio route on a Caddy site through the local admin API (no root needed).
# Usage: caddy-runtime-route.sh <site-host> [upstream-port] [prefix]
#   e.g. caddy-runtime-route.sh v1nay.duckdns.org 8110 studio
#
# The route is runtime only: it is lost whenever Caddy reloads from /etc/caddy/Caddyfile.
# For a permanent route add this inside the site block of the Caddyfile (needs root), then reload:
#
#     handle_path /studio/* {
#         reverse_proxy 127.0.0.1:8110
#     }
#
# Remove the runtime route: curl -X DELETE http://127.0.0.1:2019/id/image-studio
set -eu

HOST="${1:?usage: caddy-runtime-route.sh <site-host> [port] [prefix]}"
PORT="${2:-8110}"
PREFIX="${3:-studio}"
API="${CADDY_ADMIN:-http://127.0.0.1:2019}"

python3 - "$API" "$HOST" "$PORT" "$PREFIX" <<'PY'
import json
import sys
import urllib.request

api, host, port, prefix = sys.argv[1:5]


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(api + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


call("DELETE", "/id/image-studio")  # idempotent: drop an earlier copy
status, raw = call("GET", "/config/apps/http/servers")
servers = json.loads(raw)
for name, srv in servers.items():
    for i, route in enumerate(srv.get("routes", [])):
        hosts = [h for m in route.get("match", []) for h in m.get("host", [])]
        first = (route.get("handle") or [{}])[0]
        if host in hosts and first.get("handler") == "subroute":
            new = {
                "@id": "image-studio",
                "match": [{"path": [f"/{prefix}", f"/{prefix}/*"]}],
                "handle": [{"handler": "subroute", "routes": [{"handle": [
                    {"handler": "rewrite", "strip_path_prefix": f"/{prefix}"},
                    {"handler": "reverse_proxy", "upstreams": [{"dial": f"127.0.0.1:{port}"}]},
                ]}]}],
            }
            status, raw = call("PUT", f"/config/apps/http/servers/{name}/routes/{i}/handle/0/routes/0", new)
            print(f"added route on {name} routes[{i}] for {host}: HTTP {status}")
            sys.exit(0 if status == 200 else 1)
print(f"no site with host {host} found", file=sys.stderr)
sys.exit(1)
PY
