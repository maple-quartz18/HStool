"""Lazy routing to standalone offline tools, preserving their own argument parsers."""
from importlib import import_module
import argparse

TOOLS = {
    'save': {},
    'data': {
        'sealed-artifacts': ('research_sealed_artifacts', '只读串联封印神器物品/使用条件/任务，输出逐项证据'),
    },
    'shader': {
        'select-all': ('select_all_air', '全量提取本地 PA AIR 与独立 Metal 库'),
        'select-compute': ('select_compute_air', '筛选有界普通 compute AIR 样本'),
        'rebuild': ('batch_rebuild_air', '离线批量改写、重建与校验 AIR'),
        'audit': ('audit_fastmath_changes', '只读复核 control/fast IR 计数'),
        'diagnose-counts': ('diagnose_air_counts', '诊断被拒绝的 AIR 指令计数差异'),
        'package': ('package_fastmath', '生成哈希校验的离线替换包（不部署）'),
        'package-link-optimized': ('package_link_optimized_candidates', '打包已诊断的链接优化候选（不部署）'),
        'fp16-colors': ('make_fp16_color_candidates', '制作带保护的局部颜色 FP16 候选'),
        'paair-gaps': ('research_shader_gaps', '只读检查无独立 MTLB 的 PA AIR 结构'),
        'paair-root': ('paair_root', '严格解析具名根绑定paair并验证无修改字节往返（不写资产）'),
        'paair-roundtrip': ('paair_roundtrip', '全类型无修改封装往返审计（未知尾部单独标明）'),
        'compare-containers': ('compare_shader_containers', '只读比较 PA AIR、反射与可选 Windows PASC 容器'),
        'build-metalfx-auto-fix': ('build_metalfx_auto_zero_fix', '制作固定版本 MetalFX 单函数修复库（不部署）'),
    },
    'binary': {
        'trace-dataflow': ('trace_arm64_dataflow', '保守多核ARM64结构基址与成对加载追踪'),
        'trace-blob-calls': ('trace_blob_calls', '多核扫描ARM64直接调用与尾调用'),
        'trace-shader-readers': ('trace_shader_readers', '多核只读扫描 ARM64 shader封装字符串引用'),
        'strings': ('read_image_strings', '仅在隔离宿主加载显式指定的原生镜像并读取字符串'),
    },
}


def register(subparsers, domain):
    for name, (_, description) in TOOLS[domain].items():
        parser = subparsers.add_parser(name, help=description, description=description, add_help=False)
        parser.add_argument('arguments', nargs=argparse.REMAINDER, help='参数和 --help 由对应离线工具解析')


def dispatch(argv):
    if len(argv) < 2:
        return False, None
    tool = TOOLS.get(argv[0], {}).get(argv[1])
    if tool is None:
        return False, None
    # Delegate before parsing the outer CLI so --help and all positional/flag
    # ordering are owned by the original tool; no parse_known_args reordering.
    return True, import_module('.' + tool[0], __package__).main(argv[2:])
