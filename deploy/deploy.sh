#!/bin/bash
# Boneyard rule runner on crypto-earn-vm, beside the Holdguard proxy, behind the same Caddy site at /boneyard/.
#
#   EARN_HOST=ubuntu@<ip> deploy/deploy.sh deploy     code, store, unit, Caddy route; then checks /boneyard/health
#   EARN_HOST=ubuntu@<ip> deploy/deploy.sh status
#
# The store (data/store.json.gz, built by serve.py build) holds prices computed from Coingecko data and stays on the box.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
ROOT="$HERE/.."
: "${EARN_HOST:?set EARN_HOST=user@ip (crypto-earn-vm, never an engine host)}"
IP="${EARN_HOST#*@}"
NAME="${IP//./-}.sslip.io"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=15 "$EARN_HOST")
case "${1:-}" in
  deploy)
    [ -f "$ROOT/data/store.json.gz" ] || { echo "no data/store.json.gz: run python3 serve.py build first" >&2; exit 1; }
    "${SSH[@]}" 'free -m | sed -n 2p; df -h / | tail -1; sudo -n mkdir -p /opt/boneyard /etc/caddy/routes'
    rsync -az --rsync-path="sudo -n rsync" "$ROOT/serve.py" "$ROOT/backtest.py" "$ROOT/rules.py" "$ROOT/data/store.json.gz" \
      "$EARN_HOST:/opt/boneyard/"
    rsync -az --rsync-path="sudo -n rsync" "$HERE/boneyard.service" "$EARN_HOST:/etc/systemd/system/"
    rsync -az --rsync-path="sudo -n rsync" "$HERE/boneyard.caddy" "$EARN_HOST:/etc/caddy/routes/"
    "${SSH[@]}" "sudo -n bash -c 'set -e; chmod -R a+rX /opt/boneyard
      T=\$(mktemp)
      printf \"%s {\n\timport /etc/caddy/routes/*.caddy\n\treverse_proxy 127.0.0.1:8787\n}\n\" $NAME > \$T
      caddy validate --config \$T --adapter caddyfile
      install -m 644 \$T /etc/caddy/Caddyfile; rm -f \$T
      systemctl daemon-reload; systemctl enable --now boneyard.service; systemctl restart boneyard.service
      systemctl reload caddy'"
    echo "waiting for https://$NAME/boneyard/health (the store takes about 15 s to load)"
    for _ in $(seq 1 24); do
      if curl -fsS -m 10 "https://$NAME/boneyard/health"; then echo; echo "RUNNER_URL=https://$NAME/boneyard"; exit 0; fi
      sleep 5
    done
    echo "no answer after 2 minutes: journalctl -u boneyard -u caddy" >&2; exit 1
    ;;
  status)
    "${SSH[@]}" 'systemctl is-active boneyard caddy holdguard-proxy; systemctl show boneyard -p MemoryCurrent'
    curl -sS -m 10 "https://$NAME/boneyard/health"; echo
    ;;
  *) sed -n 2,7p "$0"; exit 2 ;;
esac
