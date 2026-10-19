# review-gate 台账追加式合并配置（bootstrap 部署到项目根 .gitattributes）
# union 驱动：多分支并行审核各自追加台账行时，合并按行拼接（JSONL 追加日志专用），
# 避免 add/add 冲突阻塞合并。台账由 review-tool 机械写入、只增不减，union 语义安全。
.governance/review-ledger.jsonl merge=union
.governance/decisions.jsonl merge=union
