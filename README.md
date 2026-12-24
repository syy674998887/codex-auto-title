# codex-auto-title

[![Codex CLI plugin](https://img.shields.io/badge/Codex_CLI-plugin-24292f)](#quick-start) [![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/) [![License MIT](https://img.shields.io/badge/License-MIT-27855B)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

Codex CLI gives a new session its first title. By default, this plugin reviews that title after turns 5, 10, 15, and so on. A background worker forks the conversation through the completed turn and asks the session's model to keep an accurate title or update it in the user's language when the task changes.

| Turn | Example title in `codex resume` |
| ---: | --- |
| 1 | Update the notes pane |
| 5 | Update the notes pane |
| 10 | Fix arrow keys in the notes dropdown |

Each scheduled review makes at most one model request. If the worker finds a manual rename before generation, it skips the request. The naming prompt and reply stay in the ephemeral fork. The worker releases the fork when it finishes, and `codex resume` shows the name on the original session. Codex may retain diagnostic logs for the fork.

The plugin preserves sessions that already have a name when it first encounters them. For a new, unnamed session it remembers the first name it observes. If the name it reads back from Codex differs from the expected one, it keeps that name and stops updating the session. A manual name set before the plugin observes the first name can become that initial name. The worker reads the saved name again just before updating it. The Codex rename API accepts only the thread ID and new name, so a manual rename between those two calls can still be overwritten.

## Quick start

Requires Python 3.9+ and Codex CLI with hooks enabled. Background naming uses the turn-bounded ephemeral forks available in Codex CLI 0.172.0. Run these commands from any directory to install from GitHub.

```sh
codex plugin marketplace add https://github.com/syy674998887/codex-auto-title.git
codex plugin add codex-auto-title@codex-auto-title
```

Start a new session in your project. Before your first prompt, open `/hooks` and trust `Auto Title` under both `UserPromptSubmit` and `Stop`.

To update the plugin, run `codex plugin marketplace upgrade codex-auto-title`, then trust both entries again in `/hooks`. The plugin does not run until you do.

Disable the plugin in `/plugins` or uninstall it with `codex plugin remove codex-auto-title@codex-auto-title`.

<details>
<summary>Manual installation with Bash</summary>

Choose one installation method per profile. For manual setup, run both scripts from the repository root, then trust the same two entries in `/hooks`, where they appear as `codex-auto-title`.

```sh
./install.sh
./enable.sh
```

Edit `plugins/codex-auto-title/config.json` to configure this installation. Use `./disable.sh` to pause it or `./uninstall.sh` to remove the hooks.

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
