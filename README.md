# codex-auto-title

[![Codex CLI plugin](https://img.shields.io/badge/Codex_CLI-plugin-24292f)](#quick-start) [![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/) [![License MIT](https://img.shields.io/badge/License-MIT-27855B)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

Codex CLI gives a new session its first title. By default, this plugin reviews that title after turns 5, 10, 15, and so on. A background worker forks the conversation through the completed turn and asks the session's model to keep an accurate title or update it in the user's language when the task changes.

| Turn | Example title in `codex resume` |
| ---: | --- |
| 1 | Update the notes pane |
| 5 | Update the notes pane |
| 10 | Fix arrow keys in the notes dropdown |

Each scheduled review makes at most one model request. That request counts toward your model quota. The naming prompt and reply stay in a temporary, read-only copy of the conversation. Codex may keep diagnostic logs after the copy is released.

The plugin leaves previously named sessions alone. For a new session, it remembers the first name it sees. It checks for manual renames before generating a title and again before writing it. If it detects a change, it stops updating that session. A manual rename before the first name is recorded can count as the initial name. A rename between the final check and the write can still be overwritten.

**If the terminal still shows the old title**, check `codex resume`. In Codex CLI 0.180.0 the open window can keep the old title even after the list updates. Reopening the session refreshes the footer.

## Quick start

Requires Python 3.9+ and Codex CLI with hooks and support for forking at a completed turn, as in CLI 0.172.0. Choose one installation method per Codex configuration. To install from GitHub, run these commands from any directory.

```sh
codex plugin marketplace add https://github.com/syy674998887/codex-auto-title.git
codex plugin add codex-auto-title@codex-auto-title
```

Start a new session in your project. Before your first prompt, open `/hooks` and trust `Auto Title` under both `UserPromptSubmit` and `Stop`.

To update, run `codex plugin marketplace upgrade codex-auto-title`. Check both entries in `/hooks` and trust any marked as modified. Codex skips changed hooks until you approve them.

Disable the plugin in `/plugins` or uninstall it with `codex plugin remove codex-auto-title@codex-auto-title`.

<details>
<summary>Manual installation with Bash</summary>

1. From the repository root, run `./install.sh` to register both hooks in `$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`).
2. In Codex, open `/hooks` and trust `codex-auto-title` under both `UserPromptSubmit` and `Stop`.
3. From the repository root, run `./enable.sh`.

Edit `plugins/codex-auto-title/config.json` to configure this installation. Use `./disable.sh` to pause it or `./uninstall.sh` to remove the registrations. Uninstalling keeps local state, logs and backups.

</details>

## Configuration

To override the defaults, create `config.json` in the marketplace plugin's data directory (`PLUGIN_DATA`, under `~/.codex/plugins/data/` by default).

```json
{
  "every": 5
}
```

`every` schedules reviews at multiples of the completed-turn count. With `1`, reviews start on turn 2 and run every turn. Use `0` to turn off plugin reviews. The legacy `first_turn` setting is ignored. If title generation fails, the existing name stays in place. If Codex applies a rename but the worker loses the reply, the next review reads the saved name to confirm it.

## License

[MIT](LICENSE)
