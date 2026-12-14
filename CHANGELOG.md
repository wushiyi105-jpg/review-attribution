# Changelog

## 0.4.1 - 2026-12-14

- 确认时从持久化的原始 case 重建 input、硬事实正文/摘要、阶段 A 字段与来源，不再信任记录里的派生值；B 阶段禁止计划，C 阶段必须有计划并逐步核成功/失败观测、连续步序、唯一末步 final 与原模型稿绑定。
- 保存原模型稿/原 SHA 与 `actions` 编辑终稿/before-after 日志，确认时按日志从原稿重放；`model_output_sha256` 保留原稿，新增 `edited_output_sha256`，导出与详情展示两套来源。
- `plan_summary`、`plan_explanation`、`model_meta` 从 trace/调用记录重建并纳入 final SHA；失败工具必须复现同一 `Type: message`。
- 模型设置改为每次调用实时 `effective_config`：环境非空字段优先、其余读 SQLite；移除全局 `apply_env` 注入，清除应用 Key 不影响外部显式 Key，探测与业务均使用同一实时配置。
- 新增 hardening/settings/evidence 测试；CI 归档实际 Agent、双合法模型稿、编辑原/终稿、失败恢复与 13 文件原始字节 manifest，单字节变化可检出。

## 0.4.0 - 2026-12-12

- 新增 7 个只读证据工具：总览、维度、评论、引用池、配送、剔除、来源；每条观测带 SHA-256。
- 新增 tool-or-final 规划器：最多 5 步，final 前必须至少一次成功工具；final 直接走 16 项门禁。
- 确认升级为逐工具重放，比对观测内容与 SHA，再重跑输出门禁；规划摘要纳入最终摘要。
- 新增 SQLite 单行 BYOK：SHA-256 派生密钥异或 + nonce 封印、掩码、探测、清除。
- Web 扩为七页：总览、工作台、详情、方法、助手、设置、可靠性；移动 390 无横向溢出。
- CLI 新增 `agent` 与 `settings-show/set/clear/probe`。
- 新增代理规划、HTTP 规划、重放拒绝、七页与 BYOK 测试。

## 0.2.0 - 2026-12-10

- 新增硬事实引擎：评论清洗（空文本/过短/重复）、品类词典命中、否定极性抑制、星级加权影响度排序、系统性问题判定、配送天数中位对比。
- 新增运行时模型路径：四键输出（summary / attributions / quotes / actions）、缺配置/超时/非 2xx/非法 JSON 显式失败。
- 新增七类门禁：结构、维度一一对应、等级服从系统性判定、数字可回溯、任务责任方与优先级、引用逐字归属、禁用措辞。
- 新增 SQLite 复核库（按 case+输入摘要 upsert）、改写重跑门禁、确认时摘要校验。
- 新增 Web 工作台（载入样例、运行、原因树、改写、确认、历史）与 CLI run/show/revise/export/confirm/history。
- CI 扩为双版本 12 步，产出合成 HTTP 证据与 JUnit。

## 0.1.0 - 2026-12-10

- 阶段 A 原创骨架、输入样例、契约测试与基础 CI。
