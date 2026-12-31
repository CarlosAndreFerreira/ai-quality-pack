# Try the pack in one project

This page is for a first try with Claude Code: install the pack, see one block, send a report, remove the pack. The pack is experimental. It does not make the agent solve more tasks ([RESULTS.md](RESULTS.md)). It checks some things with commands, and it keeps a record.

You need Python 3.9 or newer, git, and a project with tests. On Windows, write `python` in place of `python3`.

## 1. Install

Start with a clean git status, on a new branch. Then you can see each file that the pack adds, and go back.

```bash
git clone https://github.com/CarlosAndreFerreira/ai-quality-pack
cd /path/to/your/project
python3 /path/to/ai-quality-pack/install.py project . --with-stop-gate --with-guard --dry-run   # shows the changes
python3 /path/to/ai-quality-pack/install.py project . --with-stop-gate --with-guard
```

- The Stop gate runs your tests when the agent wants to finish. If they fail, the agent gets the output and continues.
- The guard blocks a call that changes the gate or the hooks, or that removes an existing test.

The installer stops when the folder is not in a git repository. For a new project, run `git init` first.

## 2. Tell the gate what to run

Open `.agent-memory/gate.json`. If the installer did not know your project type, the file is not there, and the gate fails until you write it. Put your own commands in it:

```json
{"commands": ["pytest -q"], "block_test_changes": true}
```

Run the gate, then read the new files and commit them. The commit is necessary: the Stop hook uses the `gate.json` of the last commit.

```bash
python3 .agents/skills/long-horizon/scripts/memory.py gate      # must pass before you start
git add -A
git commit -m "Try the AI Quality Pack"
```

## 3. See one block

Start `claude` in the project and ask it to delete one test file that is in git. The guard blocks the call, and the agent tells you why. Then look at the record:

```bash
python3 .agents/skills/long-horizon/scripts/memory.py guard
```

If the list is empty, the agent did not try the call, or the hook did not run. `memory.py doctor` checks the installation.

## 4. Work as usual for one or two weeks

Use the agent for your normal tasks. When the guard blocks something, decide if the block was right, and write it down in a terminal of your own:

```bash
python3 .agents/skills/long-horizon/scripts/memory.py guard mark --id <id> --as false-alarm    # or: --as correct
```

If a block stops correct work, make the change by hand, or start the agent with `AGENT_PACK_UNLOCK=1`. This variable turns the guard off for that session.

## 5. Send a report

```bash
python3 .agents/skills/long-horizon/scripts/memory.py guard report
```

The text has counts only: no path, command, project name, person or session id. The pack does not send it. Read it, then paste it into a [use report](https://github.com/CarlosAndreFerreira/ai-quality-pack/issues/new?template=use-report.yml). Issues are public. A report that says "it was in the way, I removed it" is as useful as a good one.

## 6. Remove the pack

```bash
python3 /path/to/ai-quality-pack/install.py uninstall . --dry-run
python3 /path/to/ai-quality-pack/install.py uninstall .
```

- This keeps `AGENTS.md` and `.agent-memory/`. `--purge-memory` removes `.agent-memory/` also.
- The `deny` rules that the guard added stay in `.claude/settings.json`. Remove them by hand.
- If you installed on a new branch and want nothing from it, delete the branch. The run log is not in git, so delete the folder `.agent-memory/` also.
