#!/bin/sh
# Creates the owner's signing key. Run it once, in your own terminal.
#
# The owner's key signs the records that only the owner may store: for now,
# the supersede record that ends a hold on a model request with an unknown
# outcome (shard/supersede.sh). The private part is written to a file on this
# machine that only your user can read. It is mounted into no container that
# keeps running: not iter's, not the bridge's, not the relay's. iter's own
# shell therefore cannot sign as the owner.
#
# The files are written to ~/.config/iterfly, or to the directory named by
# IF_OWNER_KEY_DIR:
#   owner.private.key   keep it secret; nobody else needs to read it
#   owner.public.key    read by shard/up.sh and given to the bridge and to iter
#
# After this, start the bridge and iter again so that they learn the public
# key: shard/up.sh bridge, shard/enter-provider-key.sh, shard/up.sh iter.
# "up.sh bridge" also funds the key's account, which pays for its records.
set -e
directory="${IF_OWNER_KEY_DIR:-$HOME/.config/iterfly}"
if [ -e "$directory/owner.private.key" ]; then
    echo "An owner key already exists in $directory. It is left as it is." >&2
    exit 1
fi
(umask 077 && mkdir -p "$directory")
# The key is generated in a container with no network, which exits at once.
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$directory:/out" --entrypoint python if-bridge -c '
import os
from f1r3fly.crypto import PrivateKey
key = PrivateKey.generate()
private = os.open("/out/owner.private.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
os.write(private, key.to_hex().encode())
os.close(private)
with open("/out/owner.public.key", "w") as public:
    public.write(key.get_public_key().to_hex())
'
echo "Owner key created in $directory. Public key:"
cat "$directory/owner.public.key"
echo
