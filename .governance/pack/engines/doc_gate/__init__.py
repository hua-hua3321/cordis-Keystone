"""doc_gate — 模块域④：文档门（DOC-031 §7 第 4 步收编 scripts/shared/doc-governance 工具链）。

构成（A-08 裁定：engine.py 薄装配 + 既有工具为支撑件）：
- engine.py：rev-gate / canonical / domain-check 三机械闸的统一接线
  （gate_contract Report 语义，语义不变）；
- html_doc_lib / doc_verify_html / md_to_html / doc_edit / doc_render：
  收编支撑件（整体迁入，非只收 engine 单文件）。

兼容转发：scripts/shared/doc-governance/ 旧位置保留 shim（各项目软链
引用面过渡，§5.3——退役归后续批次）。本 __init__ 把子模块以旧扁平名
注册进 sys.modules，使包内保留的 `from html_doc_lib import …` 形态与
旧位置兄弟模块（locate/edit_plan）的扁平导入在两种模式下都可达。
"""
# 包内统一相对导入（P0-3 / TK-0095）：不再向 sys.modules 注入扁平别名，
# 也不依赖 scripts/shared/doc-governance 下 shim 的导入顺序。旧扁平名引用面
# 已归零（locate/edit_plan 已改 engines 导入；shim 已删）；若外部仍以
# `from html_doc_lib import …` 引用，属未登记的旧引用面，必须改 import。
