# codex-auto-title

[![Codex CLI plugin](https://img.shields.io/badge/Codex_CLI-plugin-24292f)](#快速开始) [![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/) [![License MIT](https://img.shields.io/badge/License-MIT-27855B)](LICENSE)

[English](README.md) · **简体中文**

首轮由 Codex CLI 自己起名。插件默认在第 5、10、15…轮答完后，创建截至该轮的后台临时副本，让原会话的模型评估当前标题。任务仍与标题相符时沿用原名，换题时按用户提问的语言更新。

| 轮次 | `codex resume` 中的标题示例 |
| ---: | --- |
| 1 | 调整笔记面板 |
| 5 | 调整笔记面板 |
| 10 | 修复笔记下拉菜单的方向键 |

每次到期最多发起一次模型请求，会消耗模型额度。命名提示和回复只出现在只读临时副本中。副本释放后，Codex 仍可能保留诊断日志。

插件首次遇到已有名字的会话时会保留原名。对于新会话，插件记下首次观察到的名称，在生成标题前和写入前分别检查一次。检测到手动改名后，插件会停止更新该会话。如果你在插件记下首个名称前改名，它可能把手动标题当作初始名称。如果恰好在最后一次检查和写入之间改名，手动标题仍可能被覆盖。

**如果终端底栏仍显示旧标题**，可用 `codex resume` 查看会话列表。实测 Codex CLI 0.180.0 的列表已更新时，原窗口底栏仍可能显示旧名。重新打开会话即可刷新。

## 快速开始

需要 Python 3.9+ 和已启用 hooks 的 Codex CLI。CLI 需支持按已完成轮次创建临时副本，0.172.0 已提供该功能。同一套 Codex 配置只选一种安装方式。从 GitHub 安装时，可在任意目录运行以下命令。

```sh
codex plugin marketplace add https://github.com/syy674998887/codex-auto-title.git
codex plugin add codex-auto-title@codex-auto-title
```

回到自己的项目，新开一条 Codex 会话。发送第一条消息前，在 `/hooks` 中信任 `UserPromptSubmit` 和 `Stop` 下的 `Auto Title`。

要更新插件，运行 `codex plugin marketplace upgrade codex-auto-title`，再到 `/hooks` 检查这两项。标为已变更的 hook 需重新信任后才会运行。

要暂停插件，在 `/plugins` 里停用。要卸载，运行 `codex plugin remove codex-auto-title@codex-auto-title`。

<details>
<summary>用 Bash 手动安装</summary>

1. 在仓库根目录运行 `./install.sh`，将两项 hook 注册到 `$CODEX_HOME/hooks.json`（默认 `~/.codex/hooks.json`）。
2. 在 Codex 打开 `/hooks`，分别信任 `UserPromptSubmit` 和 `Stop` 下的 `codex-auto-title`。
3. 在仓库根目录运行 `./enable.sh`。

手动安装的配置文件是 `plugins/codex-auto-title/config.json`。运行 `./disable.sh` 可暂停，运行 `./uninstall.sh` 可移除注册。卸载后保留本地状态、日志和备份。

</details>

## 配置

通过 Marketplace 安装时，可在插件数据目录（`PLUGIN_DATA`，默认位于 `~/.codex/plugins/data/` 下）创建 `config.json`，覆盖以下默认值。

```json
{
  "every": 5
}
```

`every` 指定按已完成轮次的整数倍评估。设为 `1` 时从第 2 轮开始每轮评估，设为 `0` 时关闭插件的周期评估。旧配置中的 `first_turn` 已停用。生成标题失败时保留已有名称。如果 Codex 已改名但后台没有收到回执，插件会在下一次评估时读回名称确认。

## 许可证

[MIT](LICENSE)
