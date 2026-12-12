# 页面清单

| 路由 | 模板 | 作用 |
| --- | --- | --- |
| `/` | `landing.html` | 总览：差评原因树定位、四步流程、能力边界 |
| `/workbench` | `workbench.html` | 工作台：载入样例、运行规划代理、结果入口、历史复核 |
| `/detail/{id}` | `detail.html` | 详情：综述、工具轨迹、原因与引用、改进清单、摘要链、确认 |
| `/method` | `method.html` | 方法：程序硬事实、模型职责、七类门禁、确认重放 |
| `/assistant` | `assistant.html` | 模型助手：七个只读工具、合成轨迹、四能力落点 |
| `/settings` | `settings.html` | BYOK：地址、模型、Key、探测、清除与当前状态 |
| `/about` | `about.html` | 可靠性：失败矩阵、可靠性动作、已知限制 |

公共导航、页脚与视觉来自 `templates/base.html`、`static/app.css`；工作台、详情、设置分别使用
`static/workbench.js`、`static/detail.js`、`static/settings.js`。
