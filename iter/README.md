# Iter

**Iterative Transformation through Experience-guided Reprogramming**

## About

LLM agents can write code, maintain memories, and use tools, but the machinery that governs their execution is typically fixed. Iter removes this limitation. Within a continuously running execution loop, the agent can create and modify its own tools, communication channels, persistent memory mechanisms, and context transformations. Changes take effect on the next execution step, without restarting, forking, or creating a separate instance for evaluation.

This enables the agent to adapt to its environment and continuously extend its capabilities. Context management, traditionally hard-coded into the agentic harness, becomes something the agent can develop and refine itself. Dynamically generated code executes in isolated, time-limited processes, while the core loop maintains interaction history and manages scheduling, reducing the risk of disrupting the running system.

Iter starts with a lightweight core and a minimal toolset, extending its capabilities as needed. It can incorporate Omega's sophisticated cognitive operations and state-of-the-art memory and reasoning mechanisms, introduce task tracking and monitoring capabilities, and develop its own memory mechanisms.

## Installation

Requirements:

- Python 3 with the packages in `../requirements.txt`
- Git 2.23 or later
- The local F1R3FLY shard (`../shard/up.sh`) and the bridge (`python -m chain_llm.bridge`, run from the repository root)

This copy of Iter has no direct connection to a model provider. Each request is stored on the shard as a request record, the bridge sends it to the provider, and Iter reads the answer back from the shard after it is finalized. See `../docs/dev_plans/iter_llm_calls_on_shard.md`.

```sh
git clone https://github.com/patham9/iter.git
cd iter
```

## Running

```sh
export CHAIN_SIGNING_KEY_FILE="..."      # File holding Iter's private key in hex
export CHAIN_BRIDGE_PUBLIC_KEY="..."     # Public key of the bridge, in hex
export LLM_MODEL="qwen/qwen4-35b-a3b"    # Model identifier
python3 iter.py
```

The provider address and the provider API key belong to the bridge. Iter is given neither.

Commonly used settings:

| Variable | Default | Description |
|---|---|---|
| `LLM_MODEL` | `google/gemma-4-26b-a4b-it` on OpenRouter; `mlx-community/gemma-4-26b-a4b-it-4bit` otherwise | Primary model |
| `LLM_BACKUP_MODEL` | (none) | Used if the primary model refuses a request or encounters an API error |
| `LLM_PROVIDER` | `auto` | Optional OpenRouter provider or endpoint slug for the primary model |
| `LLM_BACKUP_PROVIDER` | `auto` | Independent OpenRouter provider or endpoint slug for the backup model |
| `CHAIN_NODE_GRPC_ADDRESS` | `127.0.0.1:40411` | Host and port of the gRPC API of Iter's own node (validator1's deploy queue) |
| `CHAIN_SIGNING_KEY_FILE` | (none) | File holding the private key that signs Iter's request records |
| `CHAIN_BRIDGE_PUBLIC_KEY` | (none) | Only response records signed by this key are accepted |
| `LLM_TIMEOUT` | `500` | Seconds to wait for the request record to be finalized, and again for the response record |
| `MAX_TOKENS` | `20000` | Maximum generated tokens per request |
| `TOOL_CHOICE` | `required` | Tool selection mode; the terminal UI can toggle between `auto` and `required` by clicking the TOOLS label |

Stop the agent with `Ctrl+C`.

## Omega Cognitive Extensions

The `master` branch contains Iter's lightweight, self-programming core. The `omega` branch provides optional extensions that equip Iter with Omega's cognitive capabilities, including long-term memory with NAL truth values, episodic retrieval, symbolic reasoning, task management, and monitoring.

Extensions can be added to an existing `master` checkout using the included script:

```sh
./get_omega_extensions.sh                        # All extensions
./get_omega_extensions.sh tools/remember.py ...  # Selected files only
```

The script copies the extension files into `tools/` and `transformations/` without switching branches. Existing files are not removed, nothing is staged or committed, and the files are loaded without a restart. Running the script again updates the files to the latest version. To remove an extension, delete its file. Do not use `git clean`, because it also deletes local runtime state.

The memory and reasoning extensions require [PeTTa](https://github.com/trueagi-io/PeTTa) installed at `~/PeTTa`.

## Terminal Interface

When run in an interactive terminal, Iter opens a full-screen console. It uses only the Python standard library (`curses`) and works over SSH and inside `tmux` or `screen`.

<img src="https://github.com/user-attachments/assets/5763bbde-86ad-4c4c-adc5-f92afdcc98ea" alt="Iter terminal interface" width="1000">

*Figure 1. The terminal interface: activity log (left), pinned panel with sliders (right), input area (bottom).*

### Layout

- **Header.** The current model, the session identifier and the agent state (`READY`, `THINKING` or `WAITING`).
- **Activity log.** A colour-coded, timestamped record of incoming messages, model calls (duration, token counts), tool calls with their arguments and results, and messages sent by the agent. Scroll with the mouse wheel, `PgUp`/`PgDn` or the scrollbar.
- **Input area.** Type at any time, including while the agent is working, and press `Enter` to send. `↑`/`↓` recall earlier input. The status line shows the connection state and the number of pending messages.

### Pinned Panel

The right-hand panel shows information that should stay visible, such as the current task, progress or live statistics. The agent updates it with the `tui_panel` tool, and colour is supported. The panel is for display only: its contents are not added to the agent's context or memory. It is saved to `.iter-ui-pin.json`, so it survives restarts.

`F2` shows or hides the panel, `F3`/`F4` scroll it, and `F5`/`F6` move the separator left/right by five columns. You can also drag the separator with the mouse. Set `ITER_PIN_PANEL=0` to turn the panel off.

### Sliders

Two sliders at the bottom of the panel control the agent's pace while it runs. Click or drag to set a value.

| Slider | Range | Effect |
|---|---|---|
| **STEPS** | 5–50, step 5 | How many consecutive steps the agent may take on a user task without new input before it pauses. Self-chosen work between tasks pauses after every step |
| **DELAY** | 1–30 s | How long each pause lasts. During a pause the agent checks for input every second and resumes as soon as a message arrives |

Lower STEPS and higher DELAY values make the agent slower and cheaper to run. Higher STEPS and lower DELAY values make it more autonomous. Changes take effect immediately and last until the program exits. The initial values come from `MAX_FAST_STEPS` and `SLOW_STEP_DELAY`.

### Model Selection

<img src="https://github.com/user-attachments/assets/7367e0f1-41e1-4871-b5ba-93c14836e33a" alt="Model selection menu" width="400">

*Figure 2. The model selection menu.*

With OpenRouter as the endpoint, click the `MODEL` label in the header to open a menu of five preset models, then click one to select it (`Esc` closes the menu). The new model is used from the next model call onward, at the same endpoint (`BASE_URL`), and the change is recorded in the log.

With other endpoints the menu is hidden and the header shows the configured model. The selection is not saved, and on restart Iter uses `LLM_MODEL` again.

### Other Controls

Left-drag selects text in the log or panel. Right-click copies the selection or pastes into the input line.

## Publication

For a detailed description of Iter's architecture, continual self-programming mechanisms, and theoretical foundations, see our publication:

> P. Hammer, P. Isaev, B. Goertzel. **Iter: Iterative Transformation through Experience-guided Reprogramming.** In: *Machine and Computing Technologies for Sustainable Development: Proceedings of MCT4SD 2026, Volume 2.* Lecture Notes in Networks and Systems. Springer Nature, 2026 (in press).

```bibtex
@inproceedings{hammer2026iter,
  title     = {Iter: Iterative Transformation through Experience-guided Reprogramming},
  author    = {Hammer, Patrick and Isaev, Peter and Goertzel, Ben},
  editor    = {Tafuri, Benedetta and Kumar, Satendra and Dasig Jr., Daniel D. and Joshi, Amit},
  booktitle = {Machine and Computing Technologies for Sustainable Development:
               Proceedings of MCT4SD 2026, Volume 2},
  series    = {Lecture Notes in Networks and Systems},
  publisher = {Springer Nature Switzerland AG},
  address   = {Cham},
  year      = {2026},
  note      = {In press; volume number, pages and DOI to be added}
}
```

Research using Iter should cite the publication above.

## License

MIT License. See [`LICENSE`](LICENSE).
