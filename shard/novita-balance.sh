#!/bin/sh
# Shows the balance of the Novita account whose key the bridge holds.
#
# The request is made inside the bridge container, which is the only place the
# key exists, and only the balance is printed. Novita reports amounts in units
# of 1/10000 of a US dollar; they are shown here in dollars.
#
# A personal Novita account has no spending limit per key (team accounts have
# budgets per key). For a personal account the prepaid balance is the limit;
# the figure shown may include credit granted by Novita. When it is used up
# Novita refuses requests with HTTP 403. The same status can also mean a
# problem with the key or its access to a model.

set -e

bridge=$(docker inspect --format '{{.Id}}' rnode.bridge)
url=$(docker inspect --format '{{range .Config.Cmd}}{{println .}}{{end}}' "$bridge" | sed -n 's/^--provider-url=//p')
case "$url" in
    https://api.novita.ai/*) ;;
    *) echo "The running bridge calls ${url:-(could not be read)}, not Novita. Nothing was sent." >&2; exit 1 ;;
esac

docker exec -i "$bridge" python - <<'PYTHON'
import json, sys, urllib.error, urllib.request
from pathlib import Path

try:
    key = Path("/run/provider-key/key").read_text().strip()
except OSError:
    sys.exit("The bridge holds no key yet. Run shard/enter-novita-key.sh first.")
request = urllib.request.Request("https://api.novita.ai/openapi/v1/billing/balance/detail",
                                 headers={"Authorization": "Bearer " + key})
try:
    with urllib.request.urlopen(request, timeout=30) as reply:
        balance = json.load(reply)
except urllib.error.HTTPError as error:
    # Only the status: what a provider puts in an error body is not known in advance.
    sys.exit(f"Novita answered HTTP {error.code}.")
names = ("availableBalance", "cashBalance", "pendingCharges", "creditLimit", "outstandingInvoices")
if not isinstance(balance, dict) or "availableBalance" not in balance:
    sys.exit("Novita answered, but not with a balance in the documented form. Nothing can be concluded from this.")
for name in names:
    if name in balance:
        print(f"{name}: ${int(balance[name]) / 10000:.4f}")
PYTHON
