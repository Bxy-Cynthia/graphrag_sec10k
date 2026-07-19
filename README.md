# 企业风险 GraphRAG 分析系统

本项目以美国证券交易委员会（SEC）10-K 年报为数据源，使用 Microsoft GraphRAG 和大语言模型构建企业风险知识图谱。系统能够从年报中抽取公司、产品、市场、技术、财务指标及风险之间的关系，并支持局部检索、全局分析和 DRIFT 探索式问答。

## 系统流程

1. 从 SEC EDGAR 下载指定公司的最新 10-K 年报。
2. 清洗年报正文，并合并为 GraphRAG 输入文档。
3. 调用聊天大模型完成实体与关系抽取、实体描述归纳、社区报告生成。
4. 调用嵌入模型生成文本向量，并写入 LanceDB。
5. 根据问题检索知识图谱、社区报告和原始文本，再调用聊天大模型生成分析答案。

默认配置通过阿里云百炼的 OpenAI 兼容接口调用：

- 聊天模型：`qwen-coder-plus`
- 嵌入模型：`text-embedding-v1`
- API 地址：`https://dashscope.aliyuncs.com/compatible-mode/v1`

模型、并发数、重试策略、提示词和检索方式均可在 `settings.yaml` 中调整。

## 项目结构

```text
.
├── input/                     # GraphRAG 输入文档
│   ├── sec_10k/               # 各公司的 10-K 文本
│   └── book.txt               # 合并后的索引输入
├── prompts/                   # 图谱抽取、摘要和查询提示词
├── output/                    # GraphRAG 索引及 LanceDB 向量库
├── cache/                     # 大模型调用缓存
├── logs/                      # 索引日志
├── download_sec_10k.py        # 10-K 下载、清洗与合并脚本
├── settings.yaml              # GraphRAG 与模型配置
└── requirements.tx            # Python 依赖
```

## 环境要求

- Python 3.11
- GraphRAG 2.7.0
- 可访问阿里云百炼 OpenAI 兼容接口的 API Key

建议使用虚拟环境：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.tx
```

## 配置大模型

在项目根目录创建或修改 `.env`：

```dotenv
GRAPHRAG_API_KEY=你的阿里云百炼_API_Key
```

`settings.yaml` 已将 GraphRAG 的聊天和嵌入任务连接到 OpenAI 兼容接口。API Key 不应提交到版本库。

关键配置如下：

```yaml
models:
  default_chat_model:
    type: openai_chat
    model_provider: openai
    api_key: ${GRAPHRAG_API_KEY}
    model: qwen-coder-plus
    api_base: https://dashscope.aliyuncs.com/compatible-mode/v1
    model_supports_json: true

  default_embedding_model:
    type: openai_embedding
    model_provider: openai
    api_key: ${GRAPHRAG_API_KEY}
    model: text-embedding-v1
    api_base: https://dashscope.aliyuncs.com/compatible-mode/v1
```

## 准备 SEC 10-K 数据

SEC 要求请求携带可联系到使用者的 `User-Agent`，请将示例邮箱替换为自己的邮箱：

```powershell
python download_sec_10k.py --user-agent "GraphRAG research your_email@example.com"
```

默认下载以下公司：

- TSLA：Tesla
- F：Ford
- GM：General Motors
- NVDA：NVIDIA
- ALB：Albemarle

也可以指定公司列表：

```powershell
python download_sec_10k.py --tickers TSLA F GM RIVN LCID NVDA AMD INTC ON ALB --user-agent "GraphRAG research your_email@example.com"
```

脚本会把各公司年报保存到 `input/sec_10k/`，并生成合并后的 `input/book.txt`。GraphRAG 会读取 `input/` 下的文本文件，因此重新下载数据后应重新构建索引。

## 构建 GraphRAG 索引

在项目根目录运行：

```powershell
graphrag index --root .
```

索引阶段会调用聊天大模型抽取知识图谱并生成社区报告，同时调用嵌入模型建立向量索引。主要结果写入 `output/`，调用缓存写入 `cache/`，运行信息写入 `logs/`。

典型产物包括：

```text
output/entities.parquet
output/relationships.parquet
output/communities.parquet
output/community_reports.parquet
output/text_units.parquet
output/documents.parquet
output/lancedb/
```

如输入文件或抽取配置发生变化，可重建索引：

```powershell
graphrag index --root . --method standard
```

## 大模型问答

### Local Search

Local Search 从与问题最相关的实体、关系、文本单元和社区报告组织上下文，适合查询某家公司或某类具体风险。

```powershell
graphrag query --root . --method local --query "Tesla 的主要供应链风险有哪些？请说明相关实体及其关系。"
```

### Global Search

Global Search 对各图谱社区进行 Map-Reduce 式分析，适合回答跨公司、跨行业的总体性问题。

```powershell
graphrag query --root . --method global --query "新能源汽车行业共同面临哪些商业风险？"
```

### DRIFT Search

DRIFT Search 将局部检索与社区信息结合并逐步扩展问题，适合探索多跳关系和潜在关联。

```powershell
graphrag query --root . --method drift --query "NVIDIA 与汽车产业链有哪些直接或间接关系？"
```

更多示例问题：

- Tesla、Ford 和 GM 在电动车业务中的竞争关系是什么？
- 哪些公司面临相似的供应链、原材料或地缘政治风险？
- 锂、电池与半导体相关风险会如何影响新能源汽车企业？
- NVIDIA 在汽车产业链中扮演什么角色？
- 哪些财务指标与企业披露的经营风险存在关联？

查询阶段会先从已构建的图谱和向量库中检索证据，再调用聊天大模型综合上下文生成答案。答案用于研究和辅助分析，不构成投资建议。

## 自定义图谱抽取

当前 `settings.yaml` 面向企业风险场景定义了以下实体类型：

```yaml
entity_types: [organization, person, geo, product, market, risk, technology, financial_metric]
```

如需扩展供应商、监管机构、诉讼事件等类型，可同时修改 `extract_graph.entity_types` 与 `prompts/extract_graph.txt`，然后重新构建索引。查询提示词位于 `prompts/`，可按研究任务调整回答结构、证据引用方式和风险分类口径。

## 常见问题

### 提示找不到 API Key

确认项目根目录存在 `.env`，变量名为 `GRAPHRAG_API_KEY`，并从项目根目录执行命令。

### 模型返回格式错误

图谱抽取依赖结构化输出。请确认所选聊天模型支持 JSON 输出，并保持 `model_supports_json: true`；更换模型时也需要检查对应模型与 OpenAI 兼容接口的参数支持情况。

### 修改年报后查询结果没有变化

输入数据变化后需重新执行 `graphrag index --root . --method standard`，确保图谱、社区报告和向量索引同步更新。

### 请求过于密集

可在 `settings.yaml` 中降低 `concurrent_requests`，GraphRAG 已配置指数退避和自动重试。
