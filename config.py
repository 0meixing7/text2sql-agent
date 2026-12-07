"""
=============================================================================
全局配置 —— 所有可调参数集中管理
=============================================================================
面试Tips：每个参数背后都应该有一个"我试过别的值"的理由。
    - SCHEMA_TOP_K=4：表越多 prompt 越贵，JOIN 路径也越多、模型反而更容易连错。
      怎么定？跑 eval/run.py，看执行准确率和 prompt 成本随 k 的变化再定，别拍脑袋。
    - MAX_REPAIR_ATTEMPTS=3：第 3 次之后成功率已经很低，纯属烧钱烧时间。
=============================================================================
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# ==================== 项目路径 ====================
DATA_DIR = BASE_DIR / "data"
DOCS_DIR = BASE_DIR / "docs"
DB_PATH = os.getenv("T2SQL_DB_PATH") or str(DATA_DIR / "ecommerce.db")
SCHEMA_META_PATH = DOCS_DIR / "schema_meta.json"
EVAL_DIR = BASE_DIR / "eval"

# ==================== LLM 配置 ====================
# DashScope 的 OpenAI 兼容端点，和 rag_doc_qa 保持同一套密钥
LLM_MODEL = os.getenv("T2SQL_LLM_MODEL", "qwen4-max")
LLM_BASE_URL = os.getenv(
    "T2SQL_LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
)
LLM_API_KEY_ENV = "DASHSCOPE_API_KEY"
LLM_TEMPERATURE = 0.0        # 生成 SQL 要确定性，不要"创意"
LLM_TIMEOUT = 60
LLM_MAX_RETRIES = 2

# ==================== Schema 检索 ====================
# lexical   ：纯 Python 关键词打分（默认，零依赖、零网络、可解释）
# embedding ：调用 text-embedding-v4 做向量检索（更准，但要多一次 API 调用）
# ⚠️ 降级必须显式：embedding 调用失败时默认直接报错，而不是偷偷退回 lexical
#    —— rag_doc_qa 的 Rerank 静默降级事故就是栽在这里
SCHEMA_RETRIEVAL_BACKEND = os.getenv("T2SQL_SCHEMA_BACKEND", "lexical")
EMBEDDING_MODEL = "text-embedding-v4"
SCHEMA_TOP_K = 4             # 检索命中的表数量
SCHEMA_EXPAND_FK = True      # 命中表后自动补上直接外键邻居表（JOIN 必需）
SCHEMA_MAX_TABLES = 6        # 补邻居后的硬上限，防止 prompt 爆炸

# ==================== 生成与自修复 ====================
MAX_REPAIR_ATTEMPTS = 3      # 执行失败后最多让模型改几次
MAX_FEW_SHOT = 2             # prompt 里带几条示例（从成功案例里检索）

# ==================== 执行与安全 ====================
MAX_ROWS = 200               # 返回给前端 / 评测的最大行数
QUERY_TIMEOUT_SEC = 10       # 单条 SQL 的墙钟超时（用 progress_handler 实现）
ALLOWED_TABLES = ()          # 空元组 = 全部表可读；填表名即白名单
FORBID_SYSTEM_TABLES = True  # 禁止读 sqlite_master 等系统表

# ==================== 评测 ====================
EVAL_DATASET = EVAL_DIR / "qa_dataset.jsonl"
