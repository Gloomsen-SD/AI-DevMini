# AI DevMini `2.5.3`

> **Local multi-LLM orchestrator**.

Primarily designed for **strictly local environments** (localhost & local area network) using locally hosted LLM models. **Cloud endpoints requiring cloud API keys are not natively supported.**

Plans tasks, writes/edits code, reviews changes, and runs optional remote tests via SSH/SCP against OpenAI-compatible LM Studio endpoints — all controllable from a local web UI.

## Quick Start

```bash
git clone https://github.com/<your-user>/ai-devmini.git
cd ai-devmini
python3 run.py
```

Open **`http://127.0.0.1:8082`** in your browser.

## Configuration

* `config.json` is generated automatically on first start.
* Configure endpoint URLs and the sandbox host in the web UI, or copy `config.example.json` to `config.json` before starting.
* `config.json` and `projects/` are ignored by Git.

## Requirements

* **LLM endpoints:** Two reachable local/LAN OpenAI-compatible LM Studio endpoints (default: `http://127.0.0.1:1234/v1`). Cloud endpoints with API keys are not natively supported.
* **Orchestrator host:** Git, SSH client and `scp`
* **Sandbox (optional):** Separate, properly secured host (Linux preferred) with SSH access and `timeout`
  * Prepare SSH key & host key beforehand (`ssh user@host` and verify the fingerprint)

## Features

### Orchestration & Workflow

* **Multi-role pipeline:** Planner, coder, and reviewer with endpoint fallback and model selection
* **Plan control:** Configurable `max_tasks` (default: `6`; dropped tasks are logged) and optional plan review (edit tasks & test command before building)
* **Iterative changes:** Change requests after completion; tests are optional (new projects start with `"No test"`)
* **Scheduler:** Queue or fixed start time (one scheduled project at a time; process must stay running)

### Context, Edits & Safety

* **Atomic file operations:** Targeted edits (search/replace), deletes, and renames — all changes in a response apply together or not at all
* **Protected workspace:** Existing files not shown to the model are never overwritten
* **Context budgeting:** File-name-based selection + simple project memory sized per endpoint (`chars`); whole files only, omitted files logged, planner-named files prioritized
* **Retry logic:** Up to 3 attempts per coder call (task, review fix, test fix)

### State, Snapshots & Remote Testing

* **Persistence & UI:** Persistent project files, resume after restart, project view, file inspection, config editor, and selectable project path (existing projects are not moved)
* **Snapshots & restore:** Snapshot list with diff and restore in the web UI (saves current state first; restores files, task list, and project memory; each test run uploads into a fresh directory)
* **Git integration:** Git snapshots (Git is required)
* **Remote sandbox tests:** SSH/SCP execution with up to 5 fix rounds by default (`max_fixes`)

### Models & Endpoints

* **Model selection:** Per-endpoint selection (order = tick order); automatic fallback with loaded models first when unselected
* **Lifecycle:** Load/unload models; prompts to unload the previous model on switch
* **Reasoning levels:** Configurable per endpoint (`default` / `off` / `low` / `high` / `very high`) 
> **Note** Not every LLM with reasoning capabilities supports this feature! 

## Security

> **SSH alone does not isolate processes.** Test code and LLM test commands run on the sandbox server.

* Use a **dedicated, unprivileged user** without `sudo`, without confidential files, with resource limits, and with restricted network access.
* Each test run uses a new directory under `~/devmini-sandbox/<project>/`, which is deleted afterwards (failures are logged).
* The web server binds to `127.0.0.1` only. **Do not expose it** without authentication in front of it.

## Limitations

* **Local-only focus:** Built for local LLMs (localhost/LAN); cloud endpoints with API keys are not natively supported
* No guaranteed immediate interruption of running HTTP or SSH calls
* No automatic Git rollback (commits are for recovery)
* No automatic syntax check for all programming languages
* Dependencies are not kept between test runs
* Model load/unload requires LM Studio / `llmster` `0.4.0+` (REST API v1) without an API token
* A project can run only once at a time per process

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Disclaimer

AI DevMini is an orchestrator; output quality depends on the selected LLM's weights/training and your project descriptions. **Review all generated output manually** — AI can make mistakes. The author assumes no responsibility or liability for failed projects or damages resulting from using this application.

## License

This project is licensed under the MIT License.

You are free to use, modify and distribute this software under the terms of the MIT License.

See the `LICENSE` file for details.

## Trademarks and Affiliation

Product, service and company names mentioned in this project belong to their respective owners.

This project is an independent development tool and is not affiliated with, endorsed by or sponsored by any service provider mentioned in the documentation.

## AI Assistance Disclosure

This application was developed with the assistance of AI tools.

AI was used as a supporting tool during development, including code generation, problem-solving and documentation.

The project design, implementation decisions, integration and final responsibility remain with the human developer.