#!/bin/bash
# 带 cd_plugin.dylib 启动 Crimson Desert（Steam 版）。
#
# 用法：CD_TEXPROBE=1 ./run.sh [游戏参数...]
#
# fast-math 默认使用轻量模式；只有显式 CD_TEXPROBE=1 才启动完整取证。
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

GAME_APP="${CD_GAME_APP:-/Volumes/LexarSSD/SteamLibrary/steamapps/common/Crimson Desert/CrimsonDesert_Steam.app}"
BIN="$GAME_APP/Contents/MacOS/CrimsonDesert_Steam"
DY="${CD_PLUGIN_LIBRARY:-$DIR/cd_plugin.dylib}"
STEAM_APPID=3321460
LOG_DIR="$HOME/Library/Logs/cd-plugin"

usage() {
    cat <<'EOF'
用法：CD_TEXPROBE=1 ./run.sh [-h|--help] [游戏参数...]

  带 cd_plugin.dylib 启动 Crimson Desert（Steam 版）。
  除 -h/--help 外，其余参数原样传给游戏本体。

环境变量：
  CD_PLUGIN_LIBRARY=/绝对路径.dylib  显式选择实验插件；默认仍为原生产插件
  CD_FPS_LIMIT=90      最终drawable节奏上限90（含帧生成）；默认不限制，0关闭，重启生效
  CD_TEXPROBE=1        显式开启完整取证；默认关闭资源统计、周期报告和曝光回读
  CD_SHADER_TRACE=1    只读记录shader源码调用者/选项及file/URL路径（不保存源码正文，最多512次）
  CD_UPSCALE_DEBUG=1   显式LLDB启动比例取证（会短暂停顿；限当前已核对版本）
  CD_UPSCALE_CAP_FIX=0  关闭启动前隐藏尺寸上限修复（默认开；先备份，只改cap为None，保留超分档位）
  CD_HUD_JITTER_FIX=0   关闭HUD序列长度卡72修复（默认开；仅修正实测统计，不改游戏jitter）
  CD_FX_AUTO_ZERO_FIX=0 关闭auto亮度统计half溢出修复（auto时默认开；不改系统文件）
  CD_CAPTURE_METALLIB=1 采样成功加载的 metallib（需探针；最多 64 个/64MiB，影响计时）
  CD_CAPTURE_METALLIB_LIMIT=N 捕获数量上限 1–1024（默认64；总上限仍64MiB）
  CD_FORCE_FAST_MATH=0  关闭默认开启的全阶段 fast-math 替换（重启生效）
  CD_FAST_MATH_DIR=路径 替换库包目录（默认 build/cd-fastmath-all-stages-20261110）
  CD_FP16_BLOOM=1     叠加5个实验Bloom FP16库（默认关；需fast-math开启且未指定自定义包）
  CD_FX_EXPOSURE=...   独立MetalFX曝光：auto / 正数（常量覆盖），不需要CD_TEXPROBE
  CD_FX_FI=WxH         帧插值目标分辨率，如 1920x1080
  CD_DISABLE_HIDPI=1   把 drawable contentsScale 钳到 1.0（降像素量）
  CD_KBD_GUARD=0       关闭失焦键盘保护（默认开）
  CD_MOUSE_GUARD=0     关闭失焦鼠标保护（默认开）
  CD_STDERR_RAW=1      不过滤游戏 stderr 噪声
  CD_GAME_APP=<path>   覆盖游戏 .app 路径
  CD_HUD_LOG=1         额外启用 Metal HUD metrics 日志（HUD 与普通日志默认开启）

退出码：3 = 找不到可执行文件；4 = 已有实例在运行；5 = 缺少shader包；6 = 比例配置修复失败
EOF
}

for a in "$@"; do
    case "$a" in
        -h|--help|-help) usage; exit 0 ;;
    esac
done

export CD_FORCE_FAST_MATH="${CD_FORCE_FAST_MATH:-1}"
export CD_HUD_JITTER_FIX="${CD_HUD_JITTER_FIX:-1}"
export CD_FX_AUTO_ZERO_FIX="${CD_FX_AUTO_ZERO_FIX:-1}"
export CD_FX_AUTO_ZERO_LIBRARY="${CD_FX_AUTO_ZERO_LIBRARY:-$DIR/../../build/cd-metalfx-auto-zero-fix-20261111/luma-fp32.metallib}"

if [[ "${CD_TEXPROBE:-}" != "1" ]]; then
    echo "轻量模式：不采集资源统计、不启动曝光回读；fast-math 及显式优化独立生效。" >&2
    echo "      要采集请用：CD_TEXPROBE=1 $0 [参数...]" >&2
fi

if [[ ! -x "$BIN" ]]; then
    echo "找不到游戏可执行文件：$BIN" >&2
    echo "可用 CD_GAME_APP=<path/to/CrimsonDesert_Steam.app> 覆盖" >&2
    exit 3
fi

# 同一时刻只允许一份实例（避免两个探针抢日志/互相干扰）
if pgrep -f "CrimsonDesert_Steam$" >/dev/null 2>&1; then
    echo "游戏已在运行，拒绝重复启动（pgrep -fl CrimsonDesert_Steam）" >&2
    exit 4
fi

if [[ ! -f "$DY" ]]; then
    if [[ -n "${CD_PLUGIN_LIBRARY:-}" ]]; then
        echo "指定的实验插件不存在：$DY" >&2
        exit 5
    fi
    echo "cd_plugin.dylib 不存在，先构建"
    "$DIR/build.sh"
fi
if [[ -n "${CD_PLUGIN_LIBRARY:-}" && "$DY" != /* ]]; then
    echo "CD_PLUGIN_LIBRARY必须是绝对路径。" >&2
    exit 5
fi

# 游戏二进制已带 com.apple.security.cs.allow-dyld-environment-variables，
# 因此 DYLD_INSERT_LIBRARIES 在 hardened runtime 下依然生效。
if ! pgrep -f "steam_osx|Steam.AppBundle/Steam/Contents/MacOS/steam" >/dev/null 2>&1; then
    echo "警告：Steam 客户端未运行；本作 steam_api 需要 Steam 在线，否则可能卡在鉴权" >&2
fi

mkdir -p "$LOG_DIR"

case "${CD_FP16_BLOOM:-0}" in
    0|1) ;;
    *) echo "CD_FP16_BLOOM 只接受0或1。" >&2; exit 5 ;;
esac
if [[ "${CD_FP16_BLOOM:-0}" == "1" && "${CD_FORCE_FAST_MATH:-0}" != "1" ]]; then
    echo "CD_FP16_BLOOM=1 需要 CD_FORCE_FAST_MATH=1；停止启动，未静默忽略请求。" >&2
    exit 5
fi
if [[ "${CD_FORCE_FAST_MATH:-0}" == "1" ]]; then
    if [[ "${CD_FP16_BLOOM:-0}" == "1" ]]; then
        if [[ -n "${CD_FAST_MATH_DIR:-}" ]]; then
            echo "CD_FP16_BLOOM=1 不覆盖显式 CD_FAST_MATH_DIR；请取消自定义包后重试。" >&2
            exit 5
        fi
        export CD_FAST_MATH_DIR="$DIR/../../build/cd-fastmath-fp16-bloom-20261111"
        echo "[fp16-bloom] 已选择5库实验覆盖；尚未验证完整输出/游戏画面/耗时，可能变慢。" >&2
    else
        export CD_FAST_MATH_DIR="${CD_FAST_MATH_DIR:-$DIR/../../build/cd-fastmath-all-stages-20261110}"
    fi
    if [[ ! -f "$CD_FAST_MATH_DIR/manifest.txt" ]]; then
        echo "找不到 fast-math 包：$CD_FAST_MATH_DIR/manifest.txt" >&2
        exit 5
    fi
    echo "警告：实验 fast-math 替换已开启；画面/PSO 失败不保证自动恢复，关闭开关重启可退回。" >&2
fi

# 必须在重复实例检查之后、游戏启动之前执行，避免与游戏退出回写互相覆盖。
# 只移除会重算并覆盖用户超分选择的隐藏cap；不强制Quality，也不恢复旧配置整份文件。
case "${CD_UPSCALE_CAP_FIX:-1}" in
    1)
        if ! python3 "$DIR/fix_upscale_cap.py" \
            "$HOME/Library/Application Support/Pearl Abyss/CD/save/user_engine_option_save.xml" \
            --backup-dir "$LOG_DIR"; then
            echo "配置修复失败，停止启动以免丢失比例；CD_UPSCALE_CAP_FIX=0 可跳过修复。" >&2
            exit 6
        fi
        ;;
    0) echo "[upscale-cap-fix] 已按 CD_UPSCALE_CAP_FIX=0 关闭，不修改配置。" >&2 ;;
    *) echo "CD_UPSCALE_CAP_FIX 只接受0或1。" >&2; exit 6 ;;
esac

export MTL_HUD_ENABLED=1
export MTL_HUD_INSIGHTS_ENABLED=1
export MTL_HUD_LOG_ENABLED=1
export MTL_HUD_DISABLE_MENU_BAR=0
export MTL_HUD_LOG_SHADER_ENABLED=0
export MTL_HUD_SCALE=0.23
export MTL_HUD_ALIGNMENT=topright
export MTL_HUD_ELEMENTS=device,rosetta,memory,fps,thermal,disk,metalfx

# Metal HUD 额外指标日志（不需要截图）：CD_HUD_LOG=1 时打开，
# 输出目录由 libMTLHud 固定为 /tmp/com.apple.gputools.mtlhud。
if [[ "${CD_HUD_LOG:-0}" == "1" ]]; then
    export MTL_HUD_ENABLED=1
    export MTL_HUD_LOG_ENABLED=1
    export MTL_HUD_LOG_METRICS_ENABLED=1
fi

# 完整取证仅显式开启；轻量 fast-math / HiDPI / FI 与完整探针独立。
if [[ "${CD_TEXPROBE:-}" == "1" ]]; then export CD_TEXPROBE=1; fi
# 注意：DYLD_INSERT_LIBRARIES 绝不 export。本 dylib 是 arm64，而系统二进制（grep /
# env / 任何被 shell 拉起的助手）是 arm64e，一旦继承该变量 dyld 会直接打死它们。
# 只在 exec 游戏本体时用 env 显式传入。
# 直接从二进制启动（open 不透传环境变量）；补上 Steam 需要的 AppID
export SteamAppId="$STEAM_APPID"
export SteamGameId="$STEAM_APPID"

echo "注入：$DY"
echo "日志：$LOG_DIR/texprobe-<pid>.log"
echo "采集期间：主界面 + 读档各跑一段，累计 ≥5 分钟；结束后看日志尾部 report"

# 游戏自身（与本探针无关）在启动时会打三类纯噪声，刷屏且无信息量：
#   1) objc[pid]: Class _TtC15GameCommonSwift… / CloudSyncState is implemented in both …（Swift/ObjC 重复注册）
#   2) [libMTLHud] Metric com.apple.hud-… already exist（Metal HUD 指标重复注册）
#   3) NSEventModifierFlagFunction specified to -setKeyEquivalentModifierMask: …（Metal HUD 菜单项快捷键）
# 这里在 stderr 上滤掉这些行，其余 stderr 原样透传。要看原始输出用 CD_STDERR_RAW=1。
NOISE='is implemented in both .*One of the duplicates must be removed'
NOISE+='|\[libMTLHud\] Metric .* already exist'
NOISE+='|NSEventModifierFlagFunction specified to -setKeyEquivalentModifierMask'
NOISE+='|metal-HUD:'
if [[ "${CD_UPSCALE_DEBUG:-0}" == "1" ]]; then
    # Do not inject into LLDB itself (system tool may be arm64e). Pass only to target.
    exec xcrun lldb \
        -o "command script import \"$DIR/debug_upscale_startup.py\"" \
        -o "script debug_upscale_startup.install(lldb.debugger); lldb.debugger.SetAsync(False); lldb.debugger.HandleCommand(\"process launch -E 'DYLD_INSERT_LIBRARIES=$DY'\")" -- "$BIN" "$@"
fi
if [[ "${CD_STDERR_RAW:-0}" == "1" ]]; then
    exec env DYLD_INSERT_LIBRARIES="$DY" "$BIN" "$@"
fi
exec env DYLD_INSERT_LIBRARIES="$DY" "$BIN" "$@" 2> >(grep -v -E "$NOISE" >&2)
