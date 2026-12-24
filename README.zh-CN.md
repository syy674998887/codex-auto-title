# codex-auto-title

[![Codex CLI plugin](https://img.shields.io/badge/Codex_CLI-plugin-24292f)](#快速开始) [![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/) [![License MIT](https://img.shields.io/badge/License-MIT-27855B)](LICENSE)

[English](README.md) · **简体中文**

首轮由 Codex CLI 自己起名。插件默认在第 5、10、15…轮答完后，创建截至该轮的后台临时副本，让原会话的模型评估当前标题。任务仍与标题相符时沿用原名，换题时按用户提问的语言更新。

| 轮次 | `codex resume` 中的标题示例 |
| ---: | --- |
| 1 | 调整笔记面板 |
| 5 | 调整笔记面板 |
| 10 | 修复笔记下拉菜单的方向键 |

每次到期最多发起一次模型请求。如果后台在生成前发现会话已被手动改名，就跳过这次请求。命名提示和回复只在副本中，副本结束后释放，`codex resume` 显示原会话的名称。Codex 仍可能保留副本的诊断日志。

插件首次遇到已经有名字的会话会保留原名。对于新建的无名会话，它记住首次观察到的名称，之后从 Codex 读回的名字如果与预期不同，就保留它并停止更新。如果你在插件记下首个名字之前就手动改名，该名称也可能被当作初始名称。写回前插件会再读一次原会话的名字。Codex 的改名接口只接受会话 ID 和新名字，两步之间恰好发生的人工改名仍可能被覆盖。

## 快速开始

需要 Python 3.9+ 和已启用 hooks 的 Codex CLI。后台命名使用 Codex CLI 0.172.0 提供的按轮次创建临时副本功能。在任意目录运行以下命令即可从 GitHub 安装。

```sh
codex plugin marketplace add https://github.com/syy674998887/codex-auto-title.git
codex plugin add codex-auto-title@codex-auto-title
```

回到自己的项目，新开一条 Codex 会话。发送第一条消息前，在 `/hooks` 中信任 `UserPromptSubmit` 和 `Stop` 下的 `Auto Title`。

要更新插件，运行 `codex plugin marketplace upgrade codex-auto-title`，再到 `/hooks` 重新信任这两项。重新信任之前，插件不会运行。

要暂停插件，在 `/plugins` 里停用。要卸载，运行 `codex plugin remove codex-auto-title@codex-auto-title`。

<details>
<summary>用 Bash 手动安装</summary>

同一套 Codex 配置只选一种安装方式。手动安装时，在仓库根目录运行这两个脚本，再到 `/hooks` 信任上述两项，它们在列表里显示为 `codex-auto-title`。

```sh
./install.sh
./enable.sh
```

手动安装的配置文件是 `plugins/codex-auto-title/config.json`。运行 `./disable.sh` 可暂停，运行 `./uninstall.sh` 可移除注册的 hooks。

</details>

## 配置

通过 marketplace 安装时，可在插件数据目录（`PLUGIN_DATA`，默认位于 `~/.codex/plugins/data/` 下）创建 `config.json`，覆盖以下默认值。

```json
{
  "every": 5
}
```

`every` 指定按已完成轮次的整数倍评估。设为 `1` 时从第 2 轮开始每轮评估，设为 `0` 时关闭插件的周期评估。旧配置中的 `first_turn` 已停用。生成标题失败时保留已有名称。如果 Codex 已改名但后台没有收到回执，插件会在下一次评估时读回名称确认。

## 许可证

[MIT](LICENSE)
