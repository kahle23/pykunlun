"""
usage-guide-standard 技能的 check_docs.py 在本项目用的配置：文档示例里哪些调用不能实跑。

通用的禁跑规则脚本里自带，这里只写本项目特有的调用。没有这个文件时按通用规则检查。
"""

# 文档和 docstring 的示例里都不实跑的调用：(正则, 原因)
NEVER_RUN = [
    # system.pip：换了目标解释器，这个进程里后面的 pip 调用都跟着换过去
    (r"set_python_command\(", "换 pip 的目标解释器"),
    # util.modutil.import_module 缺包时会自动 pip 安装
    (r"modutil\.import_module\(|(?<![\w.])import_module\(", "modutil.import_module 可能自动装包"),
    # util.fileutil 里会删目录的两个函数
    (r"\b(remove_target_dirs|remove_suffix_dirs)\(", "删目录或文件"),
    # system.env_var：永久改动机器的环境变量
    (r"\.(set_var|append_to_path|remove_from_path)\(|EnvVarService\(", "写环境变量（注册表或 shell 配置）"),
]

# 文档里不实跑；docstring 里本机装齐这些模块才实跑：(正则, 原因, 需要的模块)
RUN_ONLY_WITH = [
    # ai.ocr 的内置实现：缺依赖时实例化会触发自动安装
    (r"\bRapidOcr\(", "加载 OCR 引擎和模型", ["rapidocr", "onnxruntime"]),
]
