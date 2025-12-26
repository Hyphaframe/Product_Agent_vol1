import os
import logging
import psycopg2
import hashlib
import uuid
from datetime import datetime
from typing import Optional, Dict, List, Any
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# 加载环境变量
load_dotenv()

DB_URL = os.environ.get("USER_DB_URL")
DB_SCHEMA = os.environ.get("USER_DB_SCHEMA", "user_record")
USER_TABLE = os.environ.get("USER_TABLE_NAME", "users")
USER_TASK_TABLE = os.environ.get("USER_TASK_TABLE_NAME", "user_tasks")

class UserManager:
    def __init__(self):
        self.db_url = DB_URL
        if not self.db_url:
            logger.error("USER_DB_URL not configured")
        
        # 初始化数据库表
        self.init_db()

    def _get_connection(self):
        """获取数据库连接"""
        if not self.db_url:
            raise ValueError("USER_DB_URL not configured")
        return psycopg2.connect(self.db_url)

    def init_db(self):
        """初始化数据库表结构"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    # 创建 Schema
                    try:
                        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {DB_SCHEMA}")
                    except psycopg2.errors.UniqueViolation:
                        # 忽略 schema 已存在的并发冲突
                        conn.rollback()
                    except Exception as e:
                        # 忽略其他创建 schema 可能的非致命错误，或者重新抛出
                        if "23505" in str(e) or "already exists" in str(e):
                             conn.rollback()
                        else:
                             raise e
                    
                    # 创建 Users 表
                    cur.execute(f"""
                        CREATE TABLE IF NOT EXISTS {DB_SCHEMA}.{USER_TABLE} (
                            id SERIAL PRIMARY KEY,
                            username VARCHAR(255) UNIQUE NOT NULL,
                            password_hash VARCHAR(255) NOT NULL,
                            points INTEGER DEFAULT 0,
                            is_admin BOOLEAN DEFAULT FALSE,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """)
                    
                    # 创建 User Tasks 表
                    cur.execute(f"""
                        CREATE TABLE IF NOT EXISTS {DB_SCHEMA}.{USER_TASK_TABLE} (
                            id SERIAL PRIMARY KEY,
                            user_id INTEGER REFERENCES {DB_SCHEMA}.{USER_TABLE}(id),
                            task_id VARCHAR(100) NOT NULL,
                            task_name TEXT,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """)
                    conn.commit()
                    logger.info("User database initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize user database: {str(e)}")

    def _hash_password(self, password: str) -> str:
        """简单的密码哈希 (实际生产建议用 bcrypt)"""
        return hashlib.sha256(password.encode()).hexdigest()

    def register_user(self, username, password) -> Dict[str, Any]:
        """注册新用户，送300积分"""
        try:
            password_hash = self._hash_password(password)
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    # 检查用户是否存在
                    cur.execute(f"SELECT id FROM {DB_SCHEMA}.{USER_TABLE} WHERE username = %s", (username,))
                    if cur.fetchone():
                        return {"success": False, "message": "用户名已存在"}
                    
                    # 创建用户
                    cur.execute(f"""
                        INSERT INTO {DB_SCHEMA}.{USER_TABLE} (username, password_hash, points)
                        VALUES (%s, %s, 300)
                        RETURNING id, username, points, is_admin
                    """, (username, password_hash))
                    
                    user = cur.fetchone()
                    conn.commit()
                    
                    return {
                        "success": True,
                        "user": {
                            "id": user[0],
                            "username": user[1],
                            "points": user[2],
                            "is_admin": user[3]
                        }
                    }
        except Exception as e:
            logger.error(f"Register failed: {str(e)}")
            return {"success": False, "message": f"注册失败: {str(e)}"}

    def login_user(self, username, password) -> Dict[str, Any]:
        """用户登录"""
        try:
            password_hash = self._hash_password(password)
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"""
                        SELECT id, username, points, is_admin 
                        FROM {DB_SCHEMA}.{USER_TABLE} 
                        WHERE username = %s AND password_hash = %s
                    """, (username, password_hash))
                    
                    user = cur.fetchone()
                    if user:
                        return {
                            "success": True,
                            "user": {
                                "id": user[0],
                                "username": user[1],
                                "points": user[2],
                                "is_admin": user[3]
                            }
                        }
                    else:
                        return {"success": False, "message": "用户名或密码错误"}
        except Exception as e:
            logger.error(f"Login failed: {str(e)}")
            return {"success": False, "message": f"登录失败: {str(e)}"}

    def get_user_info(self, user_id) -> Dict[str, Any]:
        """获取最新用户信息"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"""
                        SELECT id, username, points, is_admin 
                        FROM {DB_SCHEMA}.{USER_TABLE} 
                        WHERE id = %s
                    """, (user_id,))
                    user = cur.fetchone()
                    if user:
                         return {
                            "success": True,
                            "user": {
                                "id": user[0],
                                "username": user[1],
                                "points": user[2],
                                "is_admin": user[3]
                            }
                        }
                    return {"success": False, "message": "用户不存在"}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def deduct_points(self, user_id, amount=10) -> Dict[str, Any]:
        """扣除积分"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    # 检查余额
                    cur.execute(f"SELECT points FROM {DB_SCHEMA}.{USER_TABLE} WHERE id = %s", (user_id,))
                    res = cur.fetchone()
                    if not res:
                        return {"success": False, "message": "用户不存在"}
                    
                    current_points = res[0]
                    if current_points < amount:
                        return {"success": False, "message": "积分不足"}
                    
                    # 扣分
                    new_points = current_points - amount
                    cur.execute(f"""
                        UPDATE {DB_SCHEMA}.{USER_TABLE} 
                        SET points = %s 
                        WHERE id = %s
                    """, (new_points, user_id))
                    
                    conn.commit()
                    return {"success": True, "new_points": new_points}
        except Exception as e:
            logger.error(f"Deduct points failed: {str(e)}")
            return {"success": False, "message": str(e)}

    def record_task(self, user_id, task_id, task_name) -> bool:
        """记录用户任务"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"""
                        INSERT INTO {DB_SCHEMA}.{USER_TASK_TABLE} (user_id, task_id, task_name)
                        VALUES (%s, %s, %s)
                    """, (user_id, task_id, task_name))
                    conn.commit()
                    return True
        except Exception as e:
            logger.error(f"Record task failed: {str(e)}")
            return False

    def get_user_history(self, user_id) -> List[Dict[str, Any]]:
        """获取用户历史任务"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"""
                        SELECT task_id, task_name, created_at 
                        FROM {DB_SCHEMA}.{USER_TASK_TABLE} 
                        WHERE user_id = %s 
                        ORDER BY created_at DESC
                    """, (user_id,))
                    
                    tasks = []
                    for row in cur.fetchall():
                        tasks.append({
                            "task_id": row[0],
                            "task_name": row[1],
                            "created_at": row[2].strftime("%Y-%m-%d %H:%M:%S")
                        })
                    return tasks
        except Exception as e:
            logger.error(f"Get user history failed: {str(e)}")
            return []

    def get_all_users(self) -> List[Dict[str, Any]]:
        """获取所有用户（管理员用）"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"""
                        SELECT id, username, points, is_admin, created_at 
                        FROM {DB_SCHEMA}.{USER_TABLE} 
                        ORDER BY id ASC
                    """)
                    users = []
                    for row in cur.fetchall():
                        users.append({
                            "id": row[0],
                            "username": row[1],
                            "points": row[2],
                            "is_admin": row[3],
                            "created_at": row[4].strftime("%Y-%m-%d %H:%M:%S") if row[4] else ""
                        })
                    return users
        except Exception as e:
            logger.error(f"Get all users failed: {str(e)}")
            return []

    def update_user_points(self, user_id, new_points) -> Dict[str, Any]:
        """更新用户积分（管理员用）"""
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"""
                        UPDATE {DB_SCHEMA}.{USER_TABLE} 
                        SET points = %s 
                        WHERE id = %s
                    """, (new_points, user_id))
                    conn.commit()
                    return {"success": True}
        except Exception as e:
            logger.error(f"Update points failed: {str(e)}")
            return {"success": False, "message": str(e)}

    def create_mock_users(self):
        """生成Mock数据"""
        try:
            # 检查是否已有数据
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(f"SELECT count(*) FROM {DB_SCHEMA}.{USER_TABLE}")
                    count = cur.fetchone()[0]
                    if count >= 10:
                        logger.info("Mock users already exist.")
                        return

            # 创建管理员
            admin_user = "admin"
            admin_pass = self._hash_password("admin123")
            
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    # 检查管理员是否存在
                    cur.execute(f"SELECT id FROM {DB_SCHEMA}.{USER_TABLE} WHERE username = %s", (admin_user,))
                    if not cur.fetchone():
                        cur.execute(f"""
                            INSERT INTO {DB_SCHEMA}.{USER_TABLE} (username, password_hash, points, is_admin)
                            VALUES (%s, %s, 9999, TRUE)
                        """, (admin_user, admin_pass))
            
            # 创建普通用户
            for i in range(1, 10):
                username = f"user{i}"
                password = self._hash_password(f"pass{i}")
                with self._get_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(f"SELECT id FROM {DB_SCHEMA}.{USER_TABLE} WHERE username = %s", (username,))
                        if not cur.fetchone():
                            cur.execute(f"""
                                INSERT INTO {DB_SCHEMA}.{USER_TABLE} (username, password_hash, points, is_admin)
                                VALUES (%s, %s, 300, FALSE)
                            """, (username, password))
                            conn.commit()
            
            logger.info("Mock users created successfully.")
            return True

        except Exception as e:
            logger.error(f"Create mock users failed: {str(e)}")
            return False
