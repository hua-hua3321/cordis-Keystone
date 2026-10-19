"""verdict_verify — 裁定期核验引擎域（DOC-031 §7 第 3a 步 + B5 同族清零）。

模块构成：
- engine.py：裁定期解析（"R-Gxx（P1·已执行）"期式 + 无编号降级 + git
  修复单主体降级）→ 目标节 grep 自证 → 测试义务逐号对账 → B5 同族清零。
- family_extract.py：从 ISSUES/收敛记录提取缺陷族清单（供审核第 1 轮注入）。

依赖纪律：本域只依赖 engines.lib 与 engines.ratchet.probes._common
（退出码映射单源）；一切契约违反 raise gc.ContractError（接线层单点
except 后归 exit 2）。
"""
