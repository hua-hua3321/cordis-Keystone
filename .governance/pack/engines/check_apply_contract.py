#!/usr/bin/env python3
"""check_apply_contract — 写盘通道安全契约接入闸（引擎入口，TK-0055/0059 R4）。

本模块是 `scripts/check-apply-contract.py`（闸体）的**引擎清单入口**：
`engines/README.md` 的「引擎清单」要求每个引擎键落在 `engines/` 下实存
（`scripts/check_modules_registry.py` 的清单↔实存覆盖闸）。闸体保留在
`scripts/`（历史路径与 `hooks/scripts/common/check-apply-contract.sh`
包装的调用契约不变），本模块只做转发，不复制判定逻辑（R24 单一事实源）。

用法（与闸体一致）：
    python3 engines/check_apply_contract.py [--root <仓根>] [--json]
    python3 engines/check_apply_contract.py --record-baseline
    python3 engines/check_apply_contract.py --undetectable
    python3 engines/check_apply_contract.py --runtime-audit --script <入口>

退出码：0 = 达标；1 = 存在违规；2 = 参数/环境/基线错误。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
_GATE = _HERE.parent.parent / "scripts" / "check-apply-contract.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("_apply_contract_gate", _GATE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_apply_contract_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str] | None = None) -> int:
    return _load_gate().main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
