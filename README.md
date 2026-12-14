# 差评归因

B 端商家侧，非 C 端看评价。输入一个统计窗口内的真实评论导出，输出可复核的**差评原因树与改进清单**。

## 它解决什么

商家看到的差评列表是散点：一条说物流慢，一条说包装破，一条说客服不理人。运营真正需要的是「这个月差评集中在哪几条链路、各自占多少、先改哪条、改完拿什么验收」。本仓把这件事拆成两半：

- **程序算硬事实**：评论清洗（空文本/过短/重复）、品类词典命中、否定极性抑制（「没有破损」不算破损）、按星级加权的维度影响度排序、系统性问题判定（≥3 条且 ≥20% 差评）、配送天数中位对比。
- **模型做语义归因**：解释每条链路的根因、从真实差评里逐字挑代表原话、给出带责任方与验收口径的改进任务。

模型不得改写条数、占比、天数、等级；七类门禁不过就不产出。

## 阶段 C：先查证据，再归因

正式入口是规划代理，不是一次盲生成：

1. 模型看到 7 个只读工具（总览、维度、评论、引用池、配送、剔除、来源）和已返回观测；
2. 每次只做一个决定：查一个工具，或输出 final；最多 5 步；
3. final 前必须至少成功调用一次工具，否则规划直接拒绝；
4. 确认时逐个重放工具，比对观测内容与 SHA-256，再重跑全部输出门禁；
5. 任一观测被改或输出被改，确认失败，不会把篡改内容当成正式原因树。

不同合法模型响应可以改变先查哪个维度、引用哪条原话、整改顺序与验收口径；
条数、占比、天数、系统性等级和 P0 约束仍由程序锁定。

确认不是信任记录里的摘要：系统从留存的原 case 重算输入与硬事实，重建阶段 A 字段，B 阶段禁止计划，C 阶段逐步重放成功/失败工具并要求唯一末步 final 等于原模型稿；原稿 SHA、actions 编辑终稿 SHA、before/after 日志、计划摘要/解释与调用信息都会进入 final SHA。只允许改改进清单，原稿永远保留，页面和导出同时展示两套来源。

模型配置每次调用实时解析：`LLM_BASE_URL`/`LLM_MODEL`/`LLM_API_KEY`/`LLM_TIMEOUT_SECONDS` 中非空的环境变量逐字段优先，其余读 SQLite 保存值；不再把应用值注入全局环境。清除应用 Key 只清数据库，不会覆盖或删除外部显式 Key。

## 七类门禁

| 门禁 | 拦截什么 |
| --- | --- |
| G1 结构 | summary 80-500 字；根因/证据/引用/任务字段长度与键集 |
| G2 维度 | 归因维度必须与程序维度一一对应，不新增不遗漏；每维度 1-2 条引用、至少 1 条改进任务 |
| G3 等级 | 系统性问题必须「高」，偶发问题不得「高」 |
| G4 数字 | 输出里的每个数字都必须能回溯到硬事实 |
| G5 任务 | 责任方白名单；系统性 P0、偶发不得占 P0；每维度必须有任务与验收口径 |
| G6 引用 | 引用必须逐字来自该评论原文、评论必须是有效差评、且真的命中该维度 |
| G7 措辞 | 禁止删差评、返现、刷单、水军、威胁、骚扰、人肉、绝对化承诺 |

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 只做输入校验与硬事实测算（不调模型）
python -m review_attribution intake --input examples/review-attribution-case.json --out draft.json

# 配置模型后生成正式原因树（直接归因，单次模型调用）
export LLM_BASE_URL=https://your-endpoint/v1
export LLM_MODEL=your-model
python -m review_attribution run --input examples/review-attribution-case.json --out review.json

# 规划代理：先查只读证据，再输出原因树
python -m review_attribution agent --input examples/review-attribution-case.json --out review.json
python -m review_attribution show --review RA-XXXXXXXXXXXX
python -m review_attribution history

# BYOK 设置（也可在 /settings 页面操作）
python -m review_attribution settings-set --base-url https://your-endpoint/v1 --model your-model --api-key sk-...
python -m review_attribution settings-probe
python -m review_attribution settings-clear

uvicorn review_attribution.iface.web:app --reload
```

Web 七页：

- `/` 总览与四步流程
- `/workbench` 载入样例、运行规划代理、历史复核
- `/detail/{id}` 原因树、工具轨迹、引用、改进清单与确认
- `/method` 硬事实、模型职责与门禁
- `/assistant` 7 个只读工具与规划示例
- `/settings` BYOK 设置、探测与清除
- `/about` 失败矩阵与可靠性说明

Web 工作台支持改写改进清单（保存时重跑门禁）、确认定稿与历史回访。

## 输入结构

`facts` 必填：`store`（店铺/商品/品类）、`reviews`（`review_id`、`rating`、`text`、`date`、`channel`，可选 `logistics_days`、`refunded`、`variant`）、可选 `negative_threshold`（默认 3 星）、可选 `category_lexicon`（覆盖默认品类词典）。

`examples/review-attribution-case.json` 为合成样例（15 条评论，9 条有效差评，5 个维度），只用于契约与门禁测试，不代表真实业务记录。

## 失败行为

- 未配置 `LLM_BASE_URL` / `LLM_MODEL`：直接失败，不生成树。
- 超时、非 2xx、非 JSON、键集不符：显式报错，CLI 退出码 3，Web 返回 502。
- 门禁不通过：抛出门禁报告，逐条列出失败规则，不落库。
- 规划越界：final 早于工具、超过 5 步、工具参数非法，显式拒绝。
- 已确认的树不可再改写；确认时重放每个工具并重算摘要，观测或内容被改过则拒绝。

## 目录

```text
review_attribution/
  domain/       spec（校验/词典）· facts（硬事实）· tools（只读证据）· plan（规划协议）
                model（模型客户端/规划器）· ai_settings（BYOK）· gate（七类门禁）
                engine（直接与代理编排）· render（原因树）· store（SQLite）
  iface/        Typer CLI / FastAPI Web
  templates/    七页模板 + base
  static/       app.css、workbench/detail/settings 脚本
examples/       合成输入
docs/           能力边界、构建状态、页面清单、自检、商用标准
tests/          契约、硬事实、模型、门禁、代理规划、端到端流程
```

## 开发边界

- Python 3.10+；依赖见 `pyproject.toml`，开发用 `.[dev]`。
- 不在仓库提交真实 Key；`.env.example` 只有占位。
- CI 用合成 HTTP 端点跑真实模型调用路径，证明协议与门禁集成；真实模型效果需接入自己的模型另测。
- 不在本机跑项目 pytest，测试以远端 CI 的 JUnit 为准。

## 作者

Ophelia Hartwell · GitHub @wushiyi105-jpg · CandiceUrbanova@outlook.com
