#!/usr/bin/env bash
# Print literal test data only: never evaluate a URL or launch an opener.
set -euo pipefail

if [[ ${1-} == --help ]]; then
    printf '%s\n' \
        'Usage: bash scripts/samples.sh [--help]' \
        'Print Chinese/emoji, truecolor, punctuation, IPv6 and soft-wrap URL samples.' \
        'Run inside a disposable Zellij session with the plugin loaded.' \
        'Hover / move away; ordinary click must not open; Alt-left opens on press.' \
        'This script only prints data. It does not open URLs or execute their text.'
    exit 0
fi
if (( $# != 0 )); then
    printf '%s\n' 'Usage: bash scripts/samples.sh [--help]' >&2
    exit 2
fi

printf '%s\n' \
    '=== Zellij URL 点击：手工终端样例（仅输出文字，不执行链接内容）===' \
    '普通悬停：下划线 + 斜体；移开：恢复原样；Alt + 左键按下：打开。' \
    '普通左键 / Ctrl + 左键不应由此插件启动 opener；不要用真实敏感 token。' \
    '' \
    '01 基础 https://example.com' \
    '02 大写 HTTPS://example.com/Path?Keep=Case#Fragment' \
    '03 参数 https://example.com/a?x=1&y=2#part' \
    '04 本机 http://localhost:8080/a' \
    '05 IPv4 http://127.0.0.1:8080/a?x=1' \
    '06 IPv6 http://[::1]:8080/a' \
    '07 百分号 https://example.com/a%20b?x=%2f&y=%2520' \
    '08 平衡括号 https://en.wikipedia.org/wiki/Function_(mathematics)' \
    '09 文本括号 (https://example.com/a)、<https://example.com/b>。' \
    '10 Markdown [链接](https://example.com/markdown?q=1#part)' \
    '11 引号 "https://example.com/double" 和 '\''https://example.com/single'\''' \
    '12 句末启发式 https://example.com/dot. https://example.com/comma,' \
    '13 中文🙂前缀https://example.com/中文/路径?q=中文#片段' \
    '14 同行两个 https://example.com/first https://example.com/second' \
    '15 紧邻分隔 https://example.com/left,https://example.com/right' \
    '16 保留参数 https://example.com/safe?literal=%24%28echo%20NO%29&x=1#no-shell' \
    '17 仅文本，不执行：https://example.com/path?literal=$(echo_NOT_EXECUTED)&x=1' \
    ''

printf '%s\n' '18 彩色 URL：悬停不应覆盖其前景色或背景色；移开后颜色保持。'
printf '\033[38;2;210;80;40;48;2;20;40;60m%s\033[0m\n' \
    '中文🙂 https://example.com/color?escaped=%20&keep=%2f#Case'
printf '%s\n' '19 此行没有颜色：不应残留下划线、斜体或彩色背景。' ''

printf '%s\n' '20 下一行只有一个完整逻辑行：缩窄 pane 观察软换行，点击续行部分。'
printf '%s' 'https://example.com/soft-wrap/'
for ((i = 0; i < 24; i++)); do
    printf '%s' 'segment/'
done
printf '%s\n' 'end?keep=%2f&x=1#part' ''

printf '%s\n' \
    '21 以下是真换行：不得把第二行拼进第一个 URL（第一行本身仍可能合法）。' \
    'https://example.com/real-line-one/' \
    'this-is-another-real-line?not-a-url-continuation=1' \
    '' \
    '22 显式截断标记：不应打开；高亮正则范围与点击清理是不同阶段。' \
    'https://example.com/truncated…' \
    'https://example.com/truncated...' \
    '' \
    '23 不支持 / 非法候选（不应启动 opener）：' \
    'ftp://example.com/file' \
    'file:///tmp/not-a-web-link' \
    'https://' \
    'http:///missing-host' \
    'https://example.com:invalid/path' \
    'https://example.com\backslash' \
    '' \
    '24 官方 link 共存：可单独悬停一个真实文件路径，例如 /etc/hosts。' \
    '本脚本不自动点击文件，不创建临时用户文件，不修改 Zellij 配置。' \
    '' \
    '图形验收仍需 Foot 实测：字体斜体可见性、200% 缩放、指针坐标和拖动。' \
    'PTY 自动化只能证明宿主发出的终端属性，不能证明字体视觉呈现。'
