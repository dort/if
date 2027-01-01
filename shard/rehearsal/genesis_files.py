"""Keys and genesis files for the rehearsal chain, made with the node's own `keygen`.

Commands (see shard/rehearsal/up.sh, which runs them in this order):

    genesis_files.py keys KEYS_DIR IMAGE   make a password and the five keys that are missing
    genesis_files.py files KEYS_DIR        write bonds.txt and wallets.txt (needs the f1r3fly
                                           Python package: run it in the image if-iter)
    genesis_files.py node-id               print the bootstrap node's identity found in the log
                                           on standard input; exit 3 if it is not there yet

The keys are throwaway keys for a rehearsal. Each private key is an encrypted
file that the node reads with --validator-private-key-path; its password is
in KEYS_DIR/password.env and reaches the node through its environment, where
`docker inspect` shows it. That is acceptable for a rehearsal only.
"""
import os
import pty
import re
import secrets
import subprocess
import sys
from pathlib import Path

VALIDATORS = ("validator1", "validator2", "validator3")
KEYS = ("boot",) + VALIDATORS + ("wallet",)
STAKE = 1000
FUNDS = 50000000000000000
PUBLIC_KEY = re.compile(r"04[0-9a-f]{128}")
NODE_ID_LINE = re.compile(r"Local peer node: rnode://([0-9a-f]+)@")
KEYGEN_FILES = ("f1r3fly.key", "f1r3fly.pub.hex")


def bonds_text(public_keys):
    """One line per validator: its public key in lower case and its stake."""
    keys = [key.strip().lower() for key in public_keys]
    if not keys:
        raise ValueError("no validator keys were given")
    for key in keys:
        if not PUBLIC_KEY.fullmatch(key):
            raise ValueError("not an uncompressed secp256k1 public key in hex: %r" % key[:16])
    if len(set(keys)) != len(keys):
        raise ValueError("the same validator key was given twice")
    return "".join(f"{key} {STAKE}\n" for key in keys)


def node_id_in(log_text):
    """The bootstrap node's identity from its own log, or None if it has not printed it yet."""
    found = {match for match in NODE_ID_LINE.findall(log_text) if len(match) == 40}
    if len(found) > 1:
        raise ValueError("the log names more than one identity: " + ", ".join(sorted(found)))
    return found.pop() if found else None


def public_key(keys_dir, name):
    return (Path(keys_dir) / name / "f1r3fly.pub.hex").read_text().strip()


def write_genesis_files(keys_dir, vault_address):
    """Bond the three validators; fund their vaults and the wallet's. The bootstrap key gets neither."""
    keys_dir = Path(keys_dir)
    for name in ("bonds.txt", "wallets.txt"):
        if (keys_dir / name).exists():
            raise FileExistsError(f"{keys_dir / name} exists; a chain may already use it")
    validators = [public_key(keys_dir, name) for name in VALIDATORS]
    wallet = public_key(keys_dir, "wallet")
    bonds = bonds_text(validators)
    wallets = "".join(f"{vault_address(key)},{FUNDS}\n" for key in validators + [wallet])
    (keys_dir / "bonds.txt").write_text(bonds)
    (keys_dir / "wallets.txt").write_text(wallets)


def keygen(directory, image, password):
    """Run the node's keygen, which reads its password from a terminal, and answer both prompts."""
    command = ["docker", "run", "--rm", "-it", "-v", f"{directory}:/k",
               "--entrypoint", "/opt/docker/bin/node", image, "keygen", "/k"]
    parent, child = pty.openpty()
    process = subprocess.Popen(command, stdin=child, stdout=child, stderr=child, close_fds=True)
    os.close(child)
    output, answered = b"", 0
    while True:
        try:
            chunk = os.read(parent, 4096)
        except OSError:
            break
        if not chunk:
            break
        output += chunk
        if output.lower().count(b"password") > answered:
            os.write(parent, password.encode() + b"\n")
            answered += 1
    os.close(parent)
    status = process.wait()
    made = all((Path(directory) / name).is_file() and (Path(directory) / name).stat().st_size
               for name in KEYGEN_FILES)
    if status != 0 or not made:
        raise RuntimeError(f"keygen did not make the key files in {directory}")


def make_keys(keys_dir, image):
    keys_dir = Path(keys_dir)
    keys_dir.mkdir(exist_ok=True)
    password_file = keys_dir / "password.env"
    if not password_file.exists() or not password_file.read_text().strip():
        password_file.touch(mode=0o600)
        password_file.write_text("F1R3NODE_VALIDATOR_PASSWORD=" + secrets.token_hex(24) + "\n")
    password = password_file.read_text().strip().split("=", 1)[1]
    for name in KEYS:
        directory = keys_dir / name
        if all((directory / made).exists() for made in KEYGEN_FILES):
            continue
        directory.mkdir(exist_ok=True)
        directory.chmod(0o777)  # the image's keygen writes as another user
        keygen(directory, image, password)
        print(f"made the key for {name}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["keys"] and len(sys.argv) == 4:
        make_keys(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["files"] and len(sys.argv) == 3:
        from f1r3fly.crypto import PublicKey
        write_genesis_files(sys.argv[2], lambda key: PublicKey.from_hex(key).get_vault_address())
    elif sys.argv[1:] == ["node-id"]:
        found = node_id_in(sys.stdin.read())
        if not found:
            sys.exit(3)
        print(found)
    else:
        sys.exit(__doc__)
