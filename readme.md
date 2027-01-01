# AI DevMini `2.5.0`

> **Local multi-LLM orchestrator**.

Primarily designed for **strictly local environments** (localhost & local area network) using locally hosted LLM models. **Cloud endpoints requiring cloud API keys are not natively supported.**

Plans tasks, writes/edits code, reviews changes, and runs optional remote tests via SSH/SCP against OpenAI-compatible LM Studio endpoints — all controllable from a local web UI.

## Screenshots

*Captured from version 2.5.0 with demo projects and a simulated local LLM endpoint (model names and generated code are placeholders).*

### Dashboard
![Dashboard with current process, scheduler, projects, quick settings and monitor](docs/screenshots/dashboard.png)

### New project (step 3: sandbox, test command, plan review, start time)
![New project wizard](docs/screenshots/new-project.png)

### Plan review
![Plan review with editable tasks and test command](docs/screenshots/plan-review.png)

### Live LLM output
![Running project with role status, tasks and live output](docs/screenshots/live-output.png)

### Project view, files and snapshots
![Finished project with file tree, snapshots and change request](docs/screenshots/project-snapshots.png)

### Settings
![Settings with per-role instructions, endpoints, models and sandboxes](docs/screenshots/settings.png)

## Quick Start

```bash
git clone https://github.com/gloomsen-sd/ai-devmini.git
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
* **Orchestrator host:** Python 3.9+ (no third-party packages), `git` (**required**: a safety snapshot is created before every task), and, for remote tests, an SSH client and `scp`
* **Sandbox (optional):** Separate, properly secured host (Linux preferred) with SSH access, `bash` and `timeout`
  * Prepare SSH key & host key beforehand (`ssh user@host` and verify the fingerprint)

## Features

### Web UI

* **Dashboard:** Running project, projects waiting for plan approval, scheduled and queued projects, endpoint/sandbox overview, and quick settings (tasks per plan, test fix rounds)
* **Navigation:** Projects, Active, Queue, Scheduler, Add new, and Settings
* **New project wizard:** Name, description, then sandbox (or `No test`), test command, plan review, and start mode (now, queue, or fixed time)
* **Project view:** Status, start time, elapsed time, round, role status (planner/coder/reviewer with endpoint and model), task checklist, and a copyable user prompt
* **Live LLM output:** Streamed answers, including reasoning text if the server sends it, plus a system log
* **File browser:** Workspace file tree with timestamps, file viewer, and diff of uncommitted changes
* **Monitor:** Estimated output tokens (characters / 4), generation time, number of calls, context size of the last call, and estimated tokens/s of recent calls (overall and per project)
* **Connection check:** Test button for LLM endpoints and SSH sandboxes

### Orchestration & Workflow

* **Multi-role pipeline:** Planner, coder, and reviewer with endpoint fallback and model selection
* **Plan control:** Configurable `max_tasks` (default: `6`; dropped tasks are logged) and optional plan review (edit tasks & test command before building)
* **Review loop:** The reviewer checks the actual diff of each task; up to 3 review rounds, after which the project stops with an error
* **Start, stop & unschedule:** Start a project manually, stop it, or remove it from the queue or schedule
* **Iterative changes:** Change requests after completion; tests are optional (new projects start with `"No test"`)
* **Scheduler:** Queue or fixed start time (one scheduled project at a time; process must stay running)

### Context, Edits & Safety

* **Atomic file operations:** Targeted edits (search/replace), deletes, and renames — all changes in a response apply together or not at all
* **Protected workspace:** Existing files not shown to the model are never overwritten
* **Context budgeting:** File-name-based selection + simple project memory sized per endpoint (`chars`); whole files only, omitted files logged, planner-named files prioritized; Python imports are also considered
* **Retry logic:** Up to 3 attempts per coder call (task, review fix, test fix)
* **Path safety:** File operations outside the workspace or inside `.git` are rejected

### State, Snapshots & Remote Testing

* **Persistence & UI:** Persistent project files, resume after restart, project view, file inspection, config editor, and selectable project path (existing projects are not moved)
* **Snapshots & restore:** Snapshot list with diff and restore in the web UI (saves current state first; restores files, task list, and project memory; requires the project to be stopped)
* **Git integration:** Each project workspace is a Git repository used for snapshots; Git must be installed
* **Remote sandbox tests:** SSH/SCP execution with up to 5 fix rounds by default (`max_fixes`)
* **Isolated test runs:** The workspace is copied to a new directory for every run, which is removed afterwards; the test command is limited to 180 seconds
* **Test command:** Entered by you or proposed by the planner; without a sandbox or test command the project ends as `done (untested)`

### Models & Endpoints

* **Model selection:** Per-endpoint selection (order = tick order); automatic fallback with loaded models first when unselected
* **Lifecycle:** Load/unload models; prompts to unload the previous model on switch
* **Reasoning levels:** Configurable per endpoint (`default` / `off` / `low` / `high` / `very high`) 
> **Note** Not every LLM with reasoning capabilities supports this feature! If the server rejects the setting with HTTP 400, the request is retried without it.

* **Endpoint settings:** Name, URL (must end in `/v1`), roles, context size (`chars`), timeout, and reasoning level

### Additional Configuration

* **Per-role instructions:** Extra instructions for planner, coder, and reviewer (Settings)
* **`strict_roles`** (`config.json` only, default `false`): Use only endpoints assigned to a role, without fallback to others

## Security

> **SSH alone does not isolate processes.** Test code and LLM test commands run on the sandbox server.

* Use a **dedicated, unprivileged user** without `sudo`, without confidential files, with resource limits, and with restricted network access.
* Test files are copied to `~/devmini-sandbox/<project>/run-<id>/`. DevMini deletes this run directory after the test; if that fails (e.g. lost connection), the failure is logged and you need to remove it manually. The empty project folder remains, and files written elsewhere by test code are not removed.
* The web server binds to `127.0.0.1` only. **Do not expose it** without authentication in front of it.
* Requests are only accepted from the local machine with a `localhost` / `127.0.0.1` host header; write requests additionally require a DevMini-specific header.

## Limitations

* **Local-only focus:** Built for local LLMs (localhost/LAN); cloud endpoints with API keys are not natively supported
* No guaranteed immediate interruption of running HTTP or SSH calls
* No automatic Git rollback (commits are for recovery)
* No automatic syntax check for all programming languages
* Every test run uploads the whole workspace again; nothing is kept on the sandbox between runs
* While any project is running, **Active** and **Open project** show the running project instead of the selected one
* Model load/unload requires LM Studio / `llmster` `0.4.0+` (REST API v1) without an API token
* A project can run only once at a time per process

## Project Data

Each project is stored in `projects/<name>/` (or your configured project path): `workspace/` (generated files), `project.json`, `log.txt`, `answers.log` (model answers), `memory.txt`, `stats.jsonl`, and `snapshots.json`. Some files appear only after the corresponding step.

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