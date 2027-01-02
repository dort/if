"""Keys and genesis files for the rehearsal chain, made with the node's own `keygen`.

Commands (see shard/rehearsal/up.sh, which runs them in this order):

    genesis_files.py conf FOLDER             write the nodes' configuration files beside
                                             upstream's default.conf in FOLDER
    genesis_files.py prepare KEYS_DIR IMAGE  refuse if chain data exists without a genesis;
                                             if there is neither, make a password and the keys
    genesis_files.py files KEYS_DIR          write KEYS_DIR/genesis if it is absent, then check
                                             both files against the public keys (needs the
                                             f1r3fly Python package: run it in the image if-iter)
    genesis_files.py node-id -- COMMAND...   run COMMAND, which prints the bootstrap node's log,
                                             until the log names the node's identity; print it

The keys are throwaway keys for a rehearsal. Each private key is an encrypted
file that the node reads with --validator-private-key-path; its password is
in KEYS_DIR/password.env and reaches the node through its environment, where
`docker inspect` shows it. That is acceptable for a rehearsal only.
"""
import hashlib
import os
import pty
import re
import secrets
import select
import shutil
import subprocess
import sys
import termios
import time
from pathlib import Path

PROJECT = "if-rehearsal"
VALIDATORS = ("validator1", "validator2", "validator3")
KEYS = ("boot",) + VALIDATORS + ("wallet",)
STAKE = 1000
FUNDS = 50000000000000000
PUBLIC_KEY = re.compile(r"04[0-9a-f]{128}")
NODE_ID_LINE = re.compile(r"Local peer node: rnode://([0-9a-f]+)@")
KEYGEN_FILES = ("f1r3fly.key", "f1r3fly.pub.hex")
EPOCH_LENGTH = 50
# docker/conf/default.conf of f1r3node-rust at the commit shard/up.sh names.
DEFAULT_CONF_SHA256 = "92afd2f79c53781ca3dd4edd6382148f30dbeb751d18fadd9e9eaa9ad7e62e75"
# Seconds without a finalized block after which a validator proposes one. Validator 1 keeps the
# node's default (4.5 seconds) and so sets the pace while it runs; the others step in later. Tried
# on the test shard on 1 January 2027: 1.09 blocks for each height against about 3 with all three
# at the default, and a deploy finalized after 40 to 42 seconds.
IDLE_INTERVALS = {"validator2": 30, "validator3": 300}


def is_positive(value):
    return type(value) is int and value > 0


def node_conf(default_text, epoch_length, idle_interval):
    """Upstream's node configuration with the new shard's epoch length and, if `idle_interval` is
    given, the number of seconds without a finalized block after which this validator proposes one
    (casper.heartbeat.stale-recovery-min-interval; without it the node's own default applies).

    Each change must find exactly the one line it replaces, so a changed upstream file is refused
    and not silently left as it is."""
    if not is_positive(epoch_length) or not (idle_interval is None or is_positive(idle_interval)):
        raise ValueError("the epoch length and the idle interval must be whole numbers above 0")
    epoch, heartbeat = "    epoch-length = 10\n", "  heartbeat {\n    enabled = true\n  }\n"
    if default_text.splitlines(keepends=True).count(epoch) != 1 or default_text.count("epoch-length") != 1:
        raise ValueError("the configuration does not have exactly one line 'epoch-length = 10'")
    text = default_text.replace(epoch, f"    epoch-length = {epoch_length}\n")
    if idle_interval is None:
        return text
    if text.count(heartbeat) != 1 or "stale-recovery-min-interval" in text:
        raise ValueError("the configuration does not have exactly one enabled heartbeat block without an interval")
    return text.replace(heartbeat, "  heartbeat {\n    enabled = true\n"
                                   f"    stale-recovery-min-interval = {idle_interval} seconds\n  }}\n")


def write_node_confs(folder, expected_sha256=None):
    """rehearsal.conf for the nodes that keep the node's default interval, and one file for each
    validator in IDLE_INTERVALS, all made from default.conf in the same folder.

    default.conf must be, byte for byte, the file these substitutions were written for. A line
    found by its text can sit inside a comment, and a setting can be overridden further down; the
    digest of the whole file rules both out. When the pinned upstream commit changes, the new
    file is read, node_conf is checked against it, and DEFAULT_CONF_SHA256 is changed with it."""
    folder = Path(folder)
    default = (folder / "default.conf").read_bytes()
    if hashlib.sha256(default).hexdigest() != (expected_sha256 or DEFAULT_CONF_SHA256):
        raise ValueError(f"{folder / 'default.conf'} is not the file of the pinned upstream commit. Nothing was written")
    default_text = default.decode()
    texts = {"rehearsal.conf": node_conf(default_text, EPOCH_LENGTH, None)}
    for name, seconds in IDLE_INTERVALS.items():
        texts[f"rehearsal-{name}.conf"] = node_conf(default_text, EPOCH_LENGTH, seconds)
    for name, text in texts.items():
        (folder / name).write_text(text)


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


def genesis_texts(keys_dir, vault_address):
    """The bonds and wallets files that follow from the public keys in keys_dir.

    The three validators are bonded; their vaults and the wallet's are funded. The bootstrap
    key gets neither."""
    validators = [public_key(keys_dir, name) for name in VALIDATORS]
    wallet = public_key(keys_dir, "wallet")
    bonds = bonds_text(validators)
    wallets = "".join(f"{vault_address(key)},{FUNDS}\n" for key in validators + [wallet])
    return {"bonds.txt": bonds, "wallets.txt": wallets}


def write_genesis_files(keys_dir, vault_address):
    """Write both files into keys_dir/genesis, which appears complete or not at all.

    They are written into another folder that is renamed once both are there, so an
    interruption between the two leaves no genesis folder."""
    keys_dir = Path(keys_dir)
    final, partial = keys_dir / "genesis", keys_dir / "genesis.partial"
    if final.exists():
        raise FileExistsError(f"{final} exists; a chain may already use it")
    texts = genesis_texts(keys_dir, vault_address)
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    try:
        for name, text in texts.items():
            (partial / name).write_text(text)
        partial.rename(final)
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def genesis_problem(keys_dir, vault_address):
    """One sentence naming what in keys_dir/genesis does not follow from the keys, or None."""
    folder = Path(keys_dir) / "genesis"
    if not folder.is_dir():
        return f"there is no genesis folder in {keys_dir}"
    for name, text in genesis_texts(keys_dir, vault_address).items():
        if not (folder / name).is_file() or (folder / name).read_text() != text:
            return f"{name} is missing or does not follow from the public keys in {keys_dir}"
    return None


def genesis_step(keys_dir, run):
    """"make" when there is neither a genesis nor any chain data, "reuse" when there is a genesis.

    Chain data without a genesis is refused: new keys must not be made beside a chain that
    was started with others. So is an inventory of the volumes that failed, whatever it
    printed, because a failed inventory does not show that no data exists."""
    listing = run(["docker", "volume", "ls", "-q", "--filter", "label=com.docker.compose.project=" + PROJECT])
    if listing.returncode != 0:
        raise RuntimeError("the inventory of the chain's volumes failed")
    if (Path(keys_dir) / "genesis").is_dir():
        return "reuse"
    volumes = listing.stdout.split()
    if volumes:
        raise RuntimeError("chain data exists without its genesis files (" + ", ".join(sorted(volumes))
                           + "). Nothing was made. To discard that chain: shard/rehearsal/up.sh reset")
    return "make"


def wait_for_node_id(run, command, deadline=120, pause=3, sleep=time.sleep):
    """The bootstrap node's identity from `command`, which prints its log.

    Output of a command that failed is not used. An identity not yet printed is waited
    for until the deadline; conflicting identities are refused at once."""
    waited = 0
    while True:
        logs = run(command)
        if logs.returncode != 0:
            raise RuntimeError("reading the bootstrap node's log failed")
        found = node_id_in(logs.stdout)
        if found:
            return found
        if waited >= deadline:
            raise RuntimeError(f"the bootstrap node did not print its identity within {deadline}s")
        sleep(pause)
        waited += pause


def keygen(directory, image, password, timeout=120):
    """Run the node's keygen, which reads its password from a terminal, and answer both prompts.

    It asks twice. A keygen that has not finished after `timeout` seconds, or that asks for the
    password a third time, is stopped: waiting for it would never end."""
    command = ["docker", "run", "--rm", "-it", "-v", f"{directory}:/k",
               "--entrypoint", "/opt/docker/bin/node", image, "keygen", "/k"]
    parent, child = pty.openpty()
    # What this function types must not come back as output: a prompt is recognised by the word
    # "password", and an echoed answer that holds that word would be counted as another prompt.
    settings = termios.tcgetattr(child)
    settings[3] &= ~termios.ECHO
    termios.tcsetattr(child, termios.TCSANOW, settings)
    process = subprocess.Popen(command, stdin=child, stdout=child, stderr=child, close_fds=True)
    os.close(child)
    output, answered, deadline, stopped = b"", 0, time.monotonic() + timeout, False
    while True:
        ready, _, _ = select.select([parent], [], [], max(0, deadline - time.monotonic()))
        if not ready or answered > 2:
            stopped = True
            process.kill()
            break
        try:
            chunk = os.read(parent, 4096)
        except OSError:
            break
        if not chunk:
            break
        output += chunk
        if output.lower().count(b"password") > answered:
            answered += 1
            if answered <= 2:
                os.write(parent, password.encode() + b"\n")
    os.close(parent)
    status = process.wait()
    if stopped:
        raise RuntimeError(f"keygen did not finish for {directory} and was stopped")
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


def run(command):
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["prepare"] and len(sys.argv) == 4:
            if genesis_step(sys.argv[2], run) == "make":
                make_keys(sys.argv[2], sys.argv[3])
        elif sys.argv[1:2] == ["conf"] and len(sys.argv) == 3:
            write_node_confs(sys.argv[2])
        elif sys.argv[1:2] == ["files"] and len(sys.argv) == 3:
            from f1r3fly.crypto import PublicKey
            address = lambda key: PublicKey.from_hex(key).get_vault_address()
            if not (Path(sys.argv[2]) / "genesis").exists():
                write_genesis_files(sys.argv[2], address)
            found = genesis_problem(sys.argv[2], address)
            if found:
                sys.exit(found + ". Not started.")
        elif sys.argv[1:3] == ["node-id", "--"] and len(sys.argv) > 3:
            print(wait_for_node_id(run, sys.argv[3:]))
        else:
            sys.exit(__doc__)
    except (RuntimeError, ValueError, OSError) as problem:
        sys.exit(str(problem))
