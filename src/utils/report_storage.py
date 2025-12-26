import os
import json
import logging
import psycopg2
from psycopg2.extras import Json
from datetime import datetime
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# 加载环境变量
load_dotenv()

DB_URL = os.environ.get("REPORTS_STORE_DB_URL")
DB_SCHEMA = os.environ.get("REPORTS_STORE_SCHEMA", "report_record")
DB_TABLE = os.environ.get("REPORTS_STORE_TABLE", "report_log")

def _get_connection():
    """获取数据库连接"""
    if not DB_URL:
        raise ValueError("REPORTS_STORE_DB_URL not configured in .env")
    return psycopg2.connect(DB_URL)

def _ensure_table_exists():
    """确保 Schema 和 Table 存在"""
    if not DB_URL:
        return

    try:
        with _get_connection() as conn:
            with conn.cursor() as cur:
                # 创建 Schema
                cur.execute(f"CREATE SCHEMA IF NOT EXISTS {DB_SCHEMA}")
                
                # 创建 Table
                # 字段: id, task_id, report, research_data, created_at
                cur.execute(f"""
                    CREATE TABLE IF NOT EXISTS {DB_SCHEMA}.{DB_TABLE} (
                        id BIGSERIAL PRIMARY KEY,
                        task_id VARCHAR(100),
                        report TEXT,
                        research_data JSONB,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                
                # 创建索引
                cur.execute(f"""
                    CREATE INDEX IF NOT EXISTS idx_report_task_id 
                    ON {DB_SCHEMA}.{DB_TABLE} (task_id)
                """)
            conn.commit()
    except Exception as e:
        logger.error(f"Failed to ensure report table exists: {e}")
        # 不抛出异常，以免阻塞主流程，但会记录错误

def save_report_to_db(task_id: str, report_content: str, research_data: List[Dict[str, Any]]):
    """
    保存报告和研究数据到数据库
    
    Args:
        task_id: 任务ID
        report_content: 报告内容 (Markdown)
        research_data: 搜索数据列表
    """
    if not DB_URL:
        logger.warning("REPORTS_STORE_DB_URL not set, skipping DB save.")
        return

    try:
        # 确保表存在 (可以优化为只在启动时检查，这里为了简单每次检查，或者假设已存在)
        # 为了性能，可以加个全局标志位
        _ensure_table_exists()

        with _get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO {DB_SCHEMA}.{DB_TABLE} 
                    (task_id, report, research_data, created_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        task_id, 
                        report_content, 
                        Json(research_data), 
                        datetime.now()
                    )
                )
            conn.commit()
        
        logger.info(f"Report and research data saved to DB for task {task_id}")
        
    except Exception as e:
        logger.error(f"Failed to save report to DB: {e}")
        # 不抛出异常，以免影响主流程

def get_report_from_db(task_id: str) -> Optional[Dict[str, Any]]:
    """
    根据 task_id 获取报告和研究数据
    """
    if not DB_URL:
        logger.warning("REPORTS_STORE_DB_URL not set.")
        return None

    try:
        with _get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT report, research_data, created_at
                    FROM {DB_SCHEMA}.{DB_TABLE}
                    WHERE task_id = %s
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (task_id,)
                )
                row = cur.fetchone()
                if row:
                    return {
                        "report": row[0],
                        "research_data": row[1],
                        "created_at": row[2]
                    }
                return None
    except Exception as e:
        logger.error(f"Failed to get report from DB: {e}")
        return None
