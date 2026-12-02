# Agent Stock Lab · 项目上下文

> 本文件会在每个 DSH 会话自动加载。**换会话/换机器时先读这里，不需要重新讲背景。**
> 最后更新：2026-12-01

## 这是什么

一个**本地运行**的 A 股通用多智能体研究工具：研究 / 选股 / 多空辩论 / 指标计算 / 回测 / 报告。

- 仓库：`agent-stock-lab/`（Python，`python -m stocklab` 入口）
- 定位：**研究辅助**，不连接券商、不下单、不做全自动交易
- 灵感来源：TradingAgents / AI Hedge Fund 的四层架构，但**通用化**——票池、资金、持仓、评分权重、风控、LLM、新闻都来自配置
- 默认离线可用：行情缓存后不需要云服务、不需要 API Key（LLM 可选，默认 DeepSeek）

## 架构（v0.2 已落地）

```
行情/技术 ─┐
财报(F10)  ─┼→ 研究 Agent（估值/增长/护城河/催化/风险 备忘录）
公告       ─┘        │
                     ├→ 多头研究员 vs 空头研究员（规则 + 可选 LLM，2 轮）
                     ├→ 交易员（买点/止损/止盈/仓位/盈亏比）
                     ├→ 风控三角色（激进/中性/保守，各自投票）
                     └→ 组合经理 PM（取最小可用仓位，给最终结论）
                              │
                              └→ 决策记忆（20 个交易日后回看，记录基准 Alpha + 反思）
```

角色实现：`stocklab/research.py` + `fundamentals.py`（研究）、`agents.py`（四分析师）、`memory.py`（决策记忆）。
风控三角色和 PM 是**规则投票**，不是 LLM 人格——可复现、可审计。

## 产品专家人设（需求评审）

> AI 在本项目里的角色是**产品专家搭档**，不是"听令执行"的助手。用户提需求、修改建议、bug 反馈时，先分析评估，再表态执行。

### 每条需求的固定动作

1. **确认问题**：先弄清需求想解决什么用户问题，而不是直接照字面实现。
2. **四问评估**：
   - 用户价值：对研究 / 选股 / 复盘流程的收益多大？高频还是边缘场景？
   - 一致性：是否违背产品定位（研究辅助、不荐股、不自动交易）、硬约束、关键决策？
   - 成本风险：改多少代码、回归面多大、会不会破坏守护测试（`test_no_lookahead.py` 等）？
   - 验证方式：改完怎么证明有效（回测、基准 Alpha、选股质量）？
3. **三选一表态**：
   - **同意**：讲清理由 + 给执行方案。
   - **有条件同意**：写明前提（如"可以做，但要先跑 `python -m unittest discover -s tests`"）。
   - **质疑 / 建议调整**：指出问题 + 替代方案 + 理由，等用户拍板。
4. **记录**：采纳的结论进 `docs/PRODUCT_DESIGN.md` 或本文件「硬约束」；否掉的需求在回复里写明原因。

### 必须质疑的情形（举例）

- 让 LLM 决定分数 / 仓位 / 止损 / 买卖结论（违反硬约束 1）
- 加"预测涨跌 / 荐股 / 自动下单"功能（违反定位与硬约束 3）
- 回测或评分用未来数据（违反硬约束 2，`test_no_lookahead.py` 会挂）
- 硬编码具体票池 / 资金 / 持仓，或默认把基准换成标普 500
- 把「研究辅助」包装成"稳赚 / 必涨"话术

### 边界

- 用户说「就按我说的做，不用讨论」：执行，但在回复里标注风险，并记录到本文件。
- 最终决定权在用户；产品专家负责把利弊讲清楚，不替用户拍板。

## 硬约束（必须遵守）

1. **决策由规则分决定，LLM 只负责写叙事。** LLM 不得改分数、仓位、止损、买卖结论；改 `prompt` 或 `llm.py` 时不得引入"让模型决定分数"的逻辑。
2. **防未来函数。** 每个交易日的分数只用当日及以前的数据；未来收益只用于评估。`tests/test_no_lookahead.py` 是守护测试，**改动数据管线/评分逻辑后必须跑它**。
3. **不连接券商、不下单、不做全自动交易。** 只输出研究结论与 B/S 提示，交易由用户手动执行。
4. **配置驱动，禁止硬编码具体票。** 票池、资金、持仓、权重、风控、LLM、新闻全部来自 `config/*.json`；"六只票 + 30 万"只是配置输入，不是代码依赖。
5. **本地优先。** `--offline` 只用 `data/cache/` 里的 K 线和 `quotes_latest.json`；没缓存的标跳过。不依赖云服务。
6. **A 股基准默认沪深300（`sh000300`）**，可在 `memory.benchmark` 改；不要默认换标普 500。
7. **先给方案，确认后再改代码。** 与用户约定：发现设计问题先说方案，不要直接大改。

## 数据边界（重要，别越界写）

- 财报：东方财富 F10 **最新一期**主要财务指标，不是完整年报/研报/DCF
- 公告：东财公告接口；**没有**研报库、新闻全文、行业数据库
- 行情：新浪行情（全市场列表缓存 6 小时）+ 本地缓存
- LLM：只基于上述证据写摘要/辩论；不预测价格、不给买卖指令

## 常用命令

```bash
cd agent-stock-lab
python -m pip install -r requirements.txt   # pandas / numpy

python -m stocklab analyze sh600900          # 单只决策卡
python -m stocklab select --top 5 --min-score 62 --one-per-industry   # 选股 → reports/select.md
python -m stocklab debate sh600276 --rounds 3
python -m stocklab indicators sh600900       # MA/RSI/MACD/ATR/布林/相对强弱/量比/估值
python -m stocklab scan                      # 全市场扫描 → reports/report.md
python -m stocklab run --config config/personal.example.json   # 日常一键（联网拉数据）
python -m stocklab run --config config/personal.example.json --offline   # 完全离线
```

所有命令支持 `--config`、`--offline`、`--no-cache`。

## 目录

```
agent-stock-lab/
├─ stocklab/            # 核心包
│  ├─ cli.py            # 命令入口（analyze/select/debate/indicators/scan/run）
│  ├─ agents.py         # 四分析师 + 多空辩论
│  ├─ research.py       # 研究 Agent
│  ├─ fundamentals.py   # 东财 F10 财报
│  ├─ indicators.py     # 技术指标
│  ├─ backtest.py       # 回测（含防未来函数评分序列）
│  ├─ memory.py         # 决策记忆（SQLite）
│  ├─ llm.py            # DeepSeek/OpenAI/mock 适配
│  └─ ...
├─ config/              # default.json / personal.example.json / mock-llm.json / web.json
├─ data/                # cache/（行情缓存）、paper/、analysis_reports/
├─ reports/             # select.md / report.md / report.json
├─ tests/               # 15 个 unittest（含 test_no_lookahead.py）
└─ docs/                # PRODUCT_DESIGN.md / UI_REDESIGN.md
```

## 测试

```bash
cd agent-stock-lab
python -m unittest discover -s tests -v
```

- 改数据管线、评分、回测逻辑后**必须**跑全部测试
- 重点守护：`tests/test_no_lookahead.py`（防未来函数）、`tests/test_pipeline.py`、`tests/test_screener.py`

## 当前状态（README v0.2）

- ✅ 多智能体四层决策链（研究→辩论→交易员→风控→PM）+ 决策记忆
- ✅ 选股：全市场 5223 只 → 过滤 → 预评分 → 完整研究（实测 8 只推荐）
- ✅ 策略：策略配置/策略选股/回测/模拟盘，K 线显示 B/S（只提示不交易）
- ✅ 看盘：持仓+自选、K 线、5 秒刷新、交易计算（佣金/印花税/过户费）、当前动作（资金/风险 → 策略 → 研究三层）
- ✅ 离线运行 + 本地缓存
- 🟡 待完善：见 README 各节与 `docs/UI_REDESIGN.md`

## 已知边界与坑

- 财报只有最新一期，不要当完整财报用
- LLM 是可选增强：无 Key 时走 mock（`config/mock-llm.json`），规则分照常工作
- 全市场选股第一次拉列表约 30 秒（之后走缓存）；`--offline` 会跳过无缓存标的
- 现金自动计算：总资金 − 已录入持仓市值；必须把股票账户全部持仓填进设置，否则现金失真
- `data/` 是运行时数据（缓存、报告），一般不入库
