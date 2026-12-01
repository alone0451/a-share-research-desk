# Agent Stock Lab · A 股研究工作台

> 版本：v0.3.1 · 更新：2026-12-01

一个**本地运行、面向个人投资者**的 A 股研究工具：研究 / 选股 / 策略 / 回测 / 模拟盘 / 报告。

- **不连接券商、不下单、不做自动交易**。只输出研究结论、候选池和 B/S 提示，交易由你手动执行。
- **规则分决定结论，LLM 只写叙事**。LLM 不参与分数、仓位、止损、买卖结论的计算。
- **本地优先**：行情缓存后可离线使用；LLM 可选，没有 Key 也能跑主要功能。
- **通用配置**：票池、资金、持仓、评分权重、风控、LLM、新闻都来自配置，不把具体股票硬编码进代码。

仓库：<https://github.com/alone0451/a-share-research-desk>

## 功能总览

| 模块 | 能做什么 |
|---|---|
| 看盘 | 持仓/自选、日 K 与分时、5 秒刷新、B/S 标记、当前策略持仓/空仓；单击看 K 线、双击看最近报告；组合风险、勾选批量分析、历史报告 |
| 分析 | 只看大盘：盘面评分、六大指数、涨跌家数、涨跌停、板块强弱、资金/情绪、消息、明日计划、风险与数据边界 |
| 个股报告 | 决策卡、操作计划、资金/板块/关键价位、风险警报、利好催化、逐项检查清单、数据限制、四分析师/辩论/风控/PM |
| 策略配置 | 六类策略模板 + 自定义条件；模板参数只读，可复制到自定义再改；保存策略 |
| 策略选股 | 按风格做全市场初筛，生成候选池；候选可加自选或加入回测池；“只看 B 信号”只是结果表二次过滤 |
| 回测 | 选策略/草稿、股票池（默认 40 / 自选+持仓 / 自定义）、2/3/5 年区间；输出年化、回撤、夏普、胜率、交易次数、样本内外 |
| 模拟 | 独立虚拟账户，绑定一套策略，按自选+持仓模拟调仓，记录净值、持仓、交易；不自动下单 |
| AI 助手 | 顶部“问 AI”抽屉；看盘带入当前股票，分析带入市场，个股报告可追问；内部数据优先，再补充公开新闻 |
| 历史分析 | 全部 / 大盘 / 个股 / 批量 / 选股，按类型筛选和回看 |
| 设置 | 账户与风控、编辑持仓、交易流水导入、交易费用、策略/数据/模型参数、LLM 使用量 |

导航：**看盘 → 分析 → 策略 → 模拟 → 设置**。

> 报告里的“信号强度”是 `|综合分-50| / 40 + 10%`，只表示方向强弱，不是上涨概率。

## 快速开始

```bash
git clone https://github.com/alone0451/a-share-research-desk.git
cd a-share-research-desk
python -m pip install -r requirements.txt

# 启动本地 Web 工作台
python -m stocklab web --port 8765 --open
```

打开 <http://127.0.0.1:8765/>。

首次使用建议：

1. 设置 → 账户与风控：填写股票账户总资金、风险偏好、单只最大仓位。
2. 设置 → 编辑持仓：录入数量/成本，或从交易记录 CSV 导入；也可以先留空。
3. 看盘 → 添加自选；看盘/策略页都可以发起分析。
4. 设置 → 模型：需要 AI 叙事时再配置 LLM；不配也能用规则分析。

## 数据来源与边界

免费公开数据，本地缓存：

- 行情：腾讯行情、新浪行情；日 K / 分时 / 全市场列表。
- 资金：新浪资金流。
- 财务：东方财富 F10 **最新一期**主要财务指标。
- 公告/新闻：东方财富公告与免费公开信息；没有研报库、新闻全文库、商业搜索。
- 指数：上证、深证、创业板、科创 50、上证 50、沪深 300。

必须知道的限制：

- 财务只有最新一期，不是完整年报、研报或 DCF。
- 公告/新闻主要基于标题和摘要，免费接口不保证完整；没有消息时会明确写“没有取得可核验的消息”，不硬编原因。
- 行情不是 Level-2，没有逐笔委托/筹码；盘中日 K 的成交量可能不完整。
- 回测存在幸存者偏差，未建模涨跌停排队、滑点、停牌、冲击成本。
- 所有结论只用于研究，不构成投资建议。

## 策略工作流

```text
策略配置 → 保存策略 → 策略选股（启用 + 初筛）→ 候选池
                                      ↓
                                  回测验证
                                      ↓
                                  模拟盘跟踪
```

### 策略配置

- 模板：趋势跟随、回踩买入、突破、超跌反转、价值质量、自定义条件。
- 模板参数默认只读；要改参数，点“复制到自定义”，调整后另存为新策略。
- 自定义条件用白名单字段拼接，不执行用户代码。
- 这里只负责定义和保存规则，不跑回测、不启用策略。

### 策略选股

- 先选风格，再扫描全市场。风格只影响初筛门槛（市值/PE/PB/换手），不影响回测和分析。
- 候选池只是“值得进一步研究”的名单，不是买入信号。
- “只看有 B 信号”是结果表的二次择时过滤，默认关闭；不会改变保存的候选，也不会自动进入回测池。
- 候选可以“加自选”或“加入回测池”。

### 回测

- 股票池：默认 40 只、自选+持仓、自定义池；也可以把最新策略选股候选导入自定义池。
- 区间：约 2 年（快速试跑）/ 约 3 年（默认）/ 约 5 年（稳健检验，首次较慢）。
- 日线收盘出信号，次日开盘成交，扣买卖费用。
- 少于 30 笔已平仓交易会标记“样本不足”，不判断策略好坏。
- 回测不会自动启用策略；启用入口只在策略选股顶部。

### 模拟

- 独立虚拟账户，默认 100 万，可重置资金。
- 绑定一套策略，按“自选 + 持仓”跟踪；每天收盘后手动点“按策略更新”。
- 记录总资产、现金、浮盈亏、持仓、净值、交易流水。
- 从回测结果点“去模拟盘测试”会带入该次回测的策略；换策略时如果账户已有交易，需要先重置。
- 只记录，不自动下单，不连接券商。

## CLI

```bash
# 单只股票研究
python -m stocklab analyze sh600900

# 选股
python -m stocklab select --top 5 --min-score 62 --one-per-industry

# 多空辩论
python -m stocklab debate sh600276 --rounds 2

# 技术指标
python -m stocklab indicators sh600900

# 全市场扫描 / 日常一键
python -m stocklab scan
python -m stocklab run --config config/personal.example.json
python -m stocklab run --config config/personal.example.json --offline

# 决策记忆
python -m stocklab memory list
python -m stocklab memory review
python -m stocklab memory stats

# 自检
python -m stocklab selftest --offline
```

所有命令支持 `--config`、`--offline`、`--no-cache`。

## LLM 配置（可选）

LLM 只负责把已有证据写成摘要/辩论叙事，**不能改分数、仓位、止损、买卖结论**。没有 Key 时自动回退到规则模板和本地回答。

推荐用环境变量，不把 Key 写进仓库：

```bash
export DEEPSEEK_API_KEY="<your-api-key>"
python -m stocklab web --port 8765 --open
```

也支持在设置页填写，或使用本地文件：

```bash
cp config/llm.local.example.json config/llm.local.json
# 编辑 config/llm.local.json，填入 api_key
```

`config/llm.local.json`、`config/web.json`、`.env` 都已在 `.gitignore` 中，不会进入版本库。

支持的接口：DeepSeek、OpenAI，以及任何 OpenAI 兼容的 `/chat/completions` 服务。

## 目录结构

```text
agent-stock-lab/
├── config/
│   ├── default.json              # 通用演示票池
│   ├── personal.example.json     # 个人配置示例（不含真实 Key）
│   ├── quant_universe.json       # 回测默认股票池
│   ├── mock-llm.json             # 测试用 mock LLM
│   └── llm.local.example.json    # 本地 Key 配置模板
├── stocklab/
│   ├── agents.py                 # 四分析师 + 多空辩论 + 交易员 + 风控
│   ├── research.py               # 研究备忘录
│   ├── indicators.py             # 技术指标
│   ├── market.py                 # 大盘/涨跌家数/板块
│   ├── market_review.py          # 大盘分析报告
│   ├── screener.py               # 全市场选股
│   ├── analysis_store.py         # 报告存储（大盘/个股/批量/选股）
│   ├── report_notes.py           # 风险/催化/检查清单/数据限制
│   ├── strategy_lab.py           # 策略模板、信号、回测
│   ├── quant/                    # 量化引擎、模拟盘、股票池
│   ├── webapp.py                 # 本地 Web API
│   ├── webui.html                # 前端页面
│   └── cli.py                    # 命令行入口
├── data/                         # 运行时缓存/报告/模拟账户（git 忽略）
├── reports/                      # 生成的报告/截图（git 忽略）
└── tests/                        # 56 个单元测试
```

## 测试

```bash
python -m unittest discover -s tests -v
```

重点守护：

- `tests/test_no_lookahead.py`：防未来函数。
- `tests/test_pipeline.py`：主流程。
- `tests/test_screener.py`：选股与行情。
- `tests/test_strategy_lab.py`：策略信号与回测。
- `tests/test_paper.py`：模拟账户。

## 安全与隐私

- 不提交 API Key、`.env`、个人持仓配置或运行数据。
- 如曾在旧版本中提交过 Key，请在模型服务商后台**立即吊销并重新生成**；仅删除文件不能使已泄露的 Key 失效。
- 本工具不执行交易，不接触券商账户；模拟盘是本地虚拟账本。
- 对外分享截图/报告前，注意其中可能包含个人持仓和资金信息。

## 免责声明

本项目仅用于研究与学习，不构成投资建议。历史数据、规则和评分不能保证未来收益；A 股有涨跌停、停牌、跳空等约束，实盘前请自行复核数据、公告和风险。
