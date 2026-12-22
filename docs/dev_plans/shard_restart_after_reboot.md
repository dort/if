# Recover the local F1R3FLY shard after a reboot

For this machine and the [milestone 1 setup](../status/claude.md) at `3d9c159`, 22 December 2026.

**If the machine has already rebooted, start at step 1. Leave Iter and any bridge stopped.** Give Docker a chance to restart the shard. Use `./shard/up.sh` only if recovery needs it and you have found all eight existing volumes.

**Never use `reset`, `down -v` or volume pruning for recovery.** The current [startup script](../../shard/up.sh) keeps volumes on `down` and deletes them on `reset`. An older entry in the status log describes the previous behavior.

## 1. Find the existing shard

Use Bash as `ni` on the host. Compose is installed for this user. Run the following blocks from the `if` repository.

```bash
cd /home/ni/repos/iter-on-firefly/if
docker context show
systemctl is-active docker.service
docker info --format '{{.ServerVersion}}'
docker compose version
docker ps --all --filter label=com.docker.compose.project=docker \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
docker volume inspect --format '{{.Name}}' \
  docker_{boot,validator1,validator2,validator3,readonly,deploy-queue1,deploy-queue2,deploy-queue3}-data
```

The local context was `default`. The [Compose project name](https://docs.docker.com/compose/how-tos/project-name/) resolves to `docker` because the first Compose file is in `shard/upstream/docker/`. Expect eight volume names and no errors. Five hold node data and three hold the deploy queues.

- If Docker is inactive, start the local daemon with `sudo systemctl start docker.service` and repeat the checks. For a permission error, verify the login account and Docker access first.
- **If any volume is missing, stop here.** Check `docker context ls`, `docker compose ls --all`, `docker volume ls` and any earlier project name override. Starting under another project can create a fresh chain. Preserve the remaining volumes and recover the original set or its backup.
- If all eight containers are running, go to step 3. A container marked `Restarting` repeatedly needs the diagnostics in step 4.
- If the volumes are intact and containers are absent or stopped, continue to step 2.

## 2. Start missing or stopped containers

The [pinned configuration](https://github.com/F1R3FLY-io/f1r3node-rust/blob/b622788b9b2068618e2a0ff495f9a97ad18c2d5a/docker/shard.yml) gives the five nodes and three queues [Docker’s `always` restart policy](https://docs.docker.com/engine/containers/start-containers-automatically/). An ordinary reboot should bring existing containers back when Docker starts. A prior `./shard/up.sh down` removes the containers, so that case needs a manual start.

With the original volumes present, check the ignored checkout and project before starting. If this check fails, recover the original checkout, configuration and project settings first. Keep the original `.env` private.

```bash
test "$(docker context show)" = default &&
  docker volume inspect docker_{boot,validator1,validator2,validator3,readonly,deploy-queue1,deploy-queue2,deploy-queue3}-data >/dev/null &&
  test -s shard/upstream/docker/.env &&
  test "$(git -C shard/upstream rev-parse HEAD)" = b622788b9b2068618e2a0ff495f9a97ad18c2d5a &&
  test "$(docker compose -f shard/upstream/docker/shard.yml -f shard/local.yml \
    config --format json | jq -r .name)" = docker &&
  ./shard/up.sh
```

The wrapper pins the node image, selects eight services and applies [the loopback port bindings](../../shard/local.yml). Starting the upstream Compose file alone would omit those bindings. Allow about five minutes for the wrapper’s readiness checks.

## 3. Verify recovery before resuming work

**Current health.** Repeat the container listing in step 1. Check all three queues, including the unpublished third queue, and the observer. Historical startup log lines can survive a reboot.

```bash
docker inspect --format '{{.Name}} {{.State.Health.Status}}' rnode.deploy-queue{1,2,3}
curl -fsS --max-time 5 http://127.0.0.1:40413/queue/status
curl -fsS --max-time 5 http://127.0.0.1:40423/queue/status
curl -fsS --max-time 5 http://127.0.0.1:40453/api/status |
  jq '{isReady, isReadOnly, shardId, lastFinalizedBlockNumber}'
```

Wait for three healthy queues and two successful HTTP responses. On the observer, expect `isReady` and `isReadOnly` to be true, `shardId` to be `root` and the finalized height to be nonnegative. Confirm only the six shard ports on `127.0.0.1` are published. They are `40411/40413`, `40421/40423` and `40451/40453`.

**Chain continuity.** If you have the [pre-reboot checkpoint](#before-a-planned-reboot), ask the [observer](https://github.com/F1R3FLY-io/f1r3node-rust/blob/master/docs/node/api-reference.md#block-endpoints) about that exact block. Expect `true`.

```bash
checkpoint="$HOME/.local/state/iter-on-firefly/finalized.hash"
if test -s "$checkpoint"; then
  curl -fsS --max-time 10 "http://127.0.0.1:40453/api/is-finalized/$(cat "$checkpoint")" |
    jq -se '. == [true]'
else
  echo "No saved checkpoint. Chain continuity is unverified."
fi
```

If it fails, allow the observer to catch up and retry. Without a checkpoint, look up a known pre-reboot deploy at `GET /api/deploy-finalization-status/{deploy_id}` on port `40453` and verify its state is `Finalized`. If neither is available, record continuity as unverified. A higher block number or a successful new deploy alone cannot establish continuity. Historical retention with block store garbage collection remains unmeasured.

**New finalization.** Once the shard identity is established, run [the existing check](../../shard/check.py) in the virtual environment containing `pyf1r3fly`. This writes two small test deploys to the local chain. It makes no model call.

```bash
python shard/check.py
```

Expect exit code zero and two `ok` lines. Validator1 must return `41` and validator2 `42`, both finalized on the observer with the expected creator. Claude measured 21–36 seconds per deploy. If the environment was temporary, recreate it once from [the pinned requirement](../../shard/requirements.txt) with network access.

```bash
/usr/bin/python3 -m venv "$HOME/.venvs/if-shard"
"$HOME/.venvs/if-shard/bin/python" -m pip install -r shard/requirements.txt
"$HOME/.venvs/if-shard/bin/python" shard/check.py
```

## 4. If recovery stalls

Inspect current-boot logs and free space. Keep raw logs local. Record the failing service, current height and last known good block before any intervention.

```bash
docker compose -f shard/upstream/docker/shard.yml -f shard/local.yml \
  logs --since "$(date --date="$(uptime -s)" --iso-8601=seconds)" --tail 50 \
  boot validator1 validator2 validator3 readonly deploy-queue1 deploy-queue2 deploy-queue3
docker system df
df -h .
```

If a queue answers but finalization stalls, check the validators and observer before submitting more deploys. If the observer reports a fresh genesis, conflicting history or persistent storage errors, keep clients paused and investigate the original volume mounts and backups.

## Before a planned reboot

Run `systemctl is-enabled docker.service containerd.service` to check [startup at boot](https://docs.docker.com/engine/install/linux-postinstall/#configure-docker-to-start-on-boot-with-systemd). Pause new work and let outstanding deploys settle. Save a recent finalized **non-genesis** block hash outside the repository. This identifies the old chain. Restoring lost data requires a separate backup.

```bash
checkpoint="$HOME/.local/state/iter-on-firefly/finalized.hash"
block_hash=$(curl -fsS --max-time 10 'http://127.0.0.1:40453/api/last-finalized-block?view=summary' |
  jq -er '(.blockInfo // .) | select((.blockNumber | tonumber) > 0) | .blockHash') &&
  [[ "$block_hash" =~ ^[0-9a-fA-F]{64}$ ]] &&
  mkdir -p "$(dirname "$checkpoint")" &&
  printf '%s\n' "$block_hash" > "$checkpoint.tmp" &&
  mv "$checkpoint.tmp" "$checkpoint" &&
  echo "Saved $block_hash"
```

Confirm the save succeeded. Leave the containers in place for automatic restart. If you deliberately run `./shard/up.sh down`, follow steps 1 and 2 after reboot.

**First reboot test.** Record the saved hash, the observer’s post-boot answer, both `check.py` results and the time until ready. Claude verified that a controlled stop and start retained block 69. I verified the merged Compose settings and tested the volume guard and checkpoint commands with simulated responses. A host reboot still needs a live test.

## When the Option B bridge exists

At milestone 1 the shard check completes recovery. The current [Iter client](../../iter/utils.py#L10) still defaults to a direct provider connection. Leave it stopped during shard testing.

For [Option B](iter_llm_calls_on_shard.md#decision), restore the bridge journal and reconcile pending attempts against finalized deploys before restarting Iter. Resume publication of a saved response using its existing attempt and deploy IDs. If a provider may have received a request but no response was saved, mark the outcome unknown and pause it. Never repeat that call automatically. Verify finalized response bytes and any already executed tools before resuming the session.
