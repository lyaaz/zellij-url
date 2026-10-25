# zellij-url-click

Zellij 的 Rust/WASM 后台插件：悬停 HTTP(S) URL 时显示下划线、斜体及原生 `Alt <Click> - Open` 提示，`Alt + 左键` 调用系统默认浏览器打开链接。

## 构建

需要 Rust 工具链与 `wasm32-wasip1` target：

```sh
rustup target add wasm32-wasip1
cargo build --locked --release --target wasm32-wasip1
```

构建产物位于 `target/wasm32-wasip1/release/zellij-url-click.wasm`。

## 安装与配置

1. 将构建好的 WASM 复制到固定路径，例如 `~/.config/zellij/plugins/zellij-url-click.wasm`。
2. 在 Zellij 配置的 `load_plugins` 块中添加插件条目（示例见 [examples/config.kdl](examples/config.kdl)）：

   ```kdl
   load_plugins {
       "file:/absolute/path/zellij-url-click.wasm" {
           underline true
           italic true
           opener "xdg-open"
       }
   }
   ```

3. 启动或重载后授予 `ReadApplicationState`、`ChangeApplicationState`、`RunCommands` 权限。

### 配置项

| 键 | 默认值 | 说明 |
|---|---|---|
| `underline` | `true` | 悬停时显示下划线（`true` / `false`） |
| `italic` | `true` | 悬停时显示斜体（`true` / `false`） |
| `opener` | `"xdg-open"` | 打开链接的可执行文件名或路径（不支持参数或 shell 语法） |

## 说明

- 仅匹配当前视口内的 `http://` 和 `https://` URL，悬停不修改原有前景色和背景色。
- 原生 `Alt <Click> - Open` 悬浮提示需要 Zellij 完整边框（`pane_frames true` 且 `pane_frame_style "full"`）。
- 点击时以 `[opener, url]` 参数数组直接执行，不经过 shell，运行在 Zellij 服务端所在机器。

## 测试

```sh
cargo test --locked
python3 scripts/smoke.py
```

## 许可

MIT
