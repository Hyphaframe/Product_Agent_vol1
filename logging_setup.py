import logging
import os
from typing import List, Dict, Optional, Callable, Any
from logging.handlers import RotatingFileHandler
import contextvars
import datetime
import sys
import threading
import queue
import atexit
import time
import smtplib
from email.mime.text import MIMEText
import psycopg2
from psycopg2.extras import Json
from psycopg2.pool import SimpleConnectionPool
from concurrent.futures import ThreadPoolExecutor

BASE_CONFIGURED: bool = False
TASK_HANDLERS: Dict[str, List[logging.Handler]] = {}
current_task_id: contextvars.ContextVar = contextvars.ContextVar('current_task_id', default=None)
DB_POOL: Optional[SimpleConnectionPool] = None
DB_HANDLER_INSTALLED: bool = False
DB_SCHEMA: str = "test_log"
DB_TABLE: str = "test_api_logs"
LOG_QUEUE: Optional[queue.Queue] = None
LOG_WORKER: Optional[threading.Thread] = None
LOG_WORKER_STARTED: bool = False
BATCH_SIZE: int = 100
FLUSH_INTERVAL: float = 1.0
QUEUE_MAXSIZE: int = 10000
QUEUE_WARN_THRESHOLD: float = 0.8
QUEUE_ERROR_THRESHOLD: float = 0.95
ALERT_COOLDOWN_SECONDS: int = 300
LAST_WARN_ALERT_AT: float = 0.0
LAST_ERROR_ALERT_AT: float = 0.0
LOG_MONITOR: Optional[threading.Thread] = None
# 报警配置
ALERT_SMTP_HOST: str = os.environ.get("ALERT_SMTP_HOST", "smtp.qq.com")
ALERT_SMTP_PORT: int = int(os.environ.get("ALERT_SMTP_PORT", "465"))
ALERT_SMTP_USER: Optional[str] = os.environ.get("ALERT_SMTP_USER")
ALERT_SMTP_PASS: Optional[str] = os.environ.get("ALERT_SMTP_PASS")
ALERT_TO: str = os.environ.get("ALERT_TO", "1469030210@qq.com")


# 生产级降级策略全局变量
EMERGENCY_HANDLER: Optional[logging.Handler] = None
DROPPED_LOGS_COUNT: int = 0
LAST_DROP_LOG_TIME: float = 0.0

class ContextTaskFilter(logging.Filter):
    """
    为日志记录注入任务上下文。

    参数: 无
    返回值: 无
    异常: 无（调用方统一按错误码506处理）
    """
    def filter(self, record: logging.LogRecord) -> bool:
        tid = current_task_id.get()
        record.task_id = tid if tid is not None else "unknown"
        return True

class TaskFilter(logging.Filter):
    """
    仅放行匹配指定 task_id 的日志记录。

    参数:
    - expected_task_id: 目标任务ID

    返回值: 无
    异常: 无（调用方统一按错误码506处理）
    """
    def __init__(self, expected_task_id: str) -> None:
        super().__init__()
        self.expected_task_id = expected_task_id

    def filter(self, record: logging.LogRecord) -> bool:
        tid = getattr(record, 'task_id', None) or current_task_id.get()
        return tid == self.expected_task_id

def _ensure_base_config() -> None:
    """
    初始化根日志记录器的基础配置（只执行一次）。

    参数: 无
    返回值: 无
    异常: 无（调用方统一按错误码506处理）
    """
    global BASE_CONFIGURED
    if BASE_CONFIGURED:
        return
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addFilter(ContextTaskFilter())
    orig_factory = logging.getLogRecordFactory()
    def record_factory(*args, **kwargs):
        record = orig_factory(*args, **kwargs)
        if not hasattr(record, 'task_id'):
            tid = current_task_id.get()
            record.task_id = tid if tid is not None else "unknown"
        return record
    logging.setLogRecordFactory(record_factory)
    BASE_CONFIGURED = True

def _init_db_pool(db_url: Optional[str] = None) -> None:
    global DB_POOL
    if DB_POOL is not None:
        return
    url = db_url or os.environ.get("MARKET_LOG_DB_URL")
    if not url:
        raise RuntimeError("MARKET_LOG_DB_URL 未配置")
    DB_POOL = SimpleConnectionPool(1, 10, dsn=url)
    _ensure_db_objects()

def _ensure_db_objects() -> None:
    if DB_POOL is None:
        return
    conn = None
    try:
        conn = DB_POOL.getconn()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {DB_SCHEMA}")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {DB_SCHEMA}.{DB_TABLE} (
                    id BIGSERIAL,
                    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    level VARCHAR(20),
                    module VARCHAR(200),
                    message TEXT,
                    task_id VARCHAR(100),
                    extra JSONB,
                    PRIMARY KEY (created_at, id)
                ) PARTITION BY RANGE (created_at)
                """
            )
            cur.execute(
                f"CREATE INDEX IF NOT EXISTS idx_api_logs_task_module ON {DB_SCHEMA}.{DB_TABLE} (task_id, module)"
            )
            now = datetime.datetime.now()
            start = datetime.datetime(now.year, now.month, 1)
            if now.month == 12:
                nxt = datetime.datetime(now.year + 1, 1, 1)
            else:
                nxt = datetime.datetime(now.year, now.month + 1, 1)
            part_name = f"{DB_TABLE}_{start.strftime('%Y_%m')}"
            cur.execute(
                f"CREATE TABLE IF NOT EXISTS {DB_SCHEMA}.{part_name} PARTITION OF {DB_SCHEMA}.{DB_TABLE} FOR VALUES FROM (%s) TO (%s)",
                (start, nxt)
            )
    finally:
        if conn is not None:
            DB_POOL.putconn(conn)

def _ensure_month_partition(conn: psycopg2.extensions.connection) -> None:
    now = datetime.datetime.now()
    start = datetime.datetime(now.year, now.month, 1)
    if now.month == 12:
        nxt = datetime.datetime(now.year + 1, 1, 1)
    else:
        nxt = datetime.datetime(now.year, now.month + 1, 1)
    part_name = f"{DB_TABLE}_{start.strftime('%Y_%m')}"
    with conn.cursor() as cur:
        try:
            cur.execute(
                f"CREATE TABLE IF NOT EXISTS {DB_SCHEMA}.{part_name} PARTITION OF {DB_SCHEMA}.{DB_TABLE} FOR VALUES FROM (%s) TO (%s)",
                (start, nxt)
            )
        except Exception:
            pass

def _flush_batch(records: List[tuple]) -> None:
    if not records:
        return
    if DB_POOL is None:
        return
    conn = None
    try:
        conn = DB_POOL.getconn()
        _ensure_month_partition(conn)
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO {DB_SCHEMA}.{DB_TABLE} (level, module, message, task_id, extra) VALUES (%s, %s, %s, %s, %s)",
                records
            )
        conn.commit()
    except Exception:
        try:
            sys.stderr.write("[LogDB] 批量写入失败\n")
        except Exception:
            pass
    finally:
        if conn is not None:
            DB_POOL.putconn(conn)

def _flush_remaining() -> None:
    try:
        if LOG_QUEUE is None:
            return
        buf = []
        while True:
            try:
                item = LOG_QUEUE.get_nowait()
                buf.append(item)
            except Exception:
                break
        _flush_batch(buf)
    except Exception:
        pass

def _start_log_worker() -> None:
    global LOG_QUEUE, LOG_WORKER, LOG_WORKER_STARTED
    if LOG_WORKER_STARTED:
        return
    _init_db_pool()
    LOG_QUEUE = queue.Queue(maxsize=QUEUE_MAXSIZE)
    def worker():
        buf: List[tuple] = []
        last = time.monotonic()
        while True:
            try:
                item = LOG_QUEUE.get(timeout=FLUSH_INTERVAL)
                buf.append(item)
            except Exception:
                pass
            now = time.monotonic()
            if buf and (len(buf) >= BATCH_SIZE or (now - last) >= FLUSH_INTERVAL):
                _flush_batch(buf)
                buf.clear()
                last = now
    LOG_WORKER = threading.Thread(target=worker, daemon=True)
    LOG_WORKER.start()
    LOG_WORKER_STARTED = True
    atexit.register(_flush_remaining)
    _start_log_monitor()

def send_email_alert(subject: str, body: str, to: Optional[str] = None) -> bool:
    try:
        _load_env_from_dotenv()
    except Exception:
        pass
    smtp_host = os.environ.get("ALERT_SMTP_HOST", ALERT_SMTP_HOST)
    smtp_port = int(os.environ.get("ALERT_SMTP_PORT", str(ALERT_SMTP_PORT)))
    smtp_user = os.environ.get("ALERT_SMTP_USER", ALERT_SMTP_USER or "")
    smtp_pass = os.environ.get("ALERT_SMTP_PASS", ALERT_SMTP_PASS or "")
    smtp_to = to or os.environ.get("ALERT_TO", ALERT_TO)
    if not (smtp_user and smtp_pass):
        logging.getLogger(__name__).warning("邮箱告警未配置: ALERT_SMTP_USER 或 ALERT_SMTP_PASS 缺失")
        return False
    try:
        msg = MIMEText(body or "", "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = smtp_user
        msg["To"] = smtp_to
        with smtplib.SMTP_SSL(smtp_host, smtp_port) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [smtp_to], msg.as_string())
        logging.getLogger(__name__).info("邮箱告警发送成功")
        return True
    except Exception as e:
        try:
            sys.stderr.write(f"[AlertEmail] 发送失败: {e}\n")
            logging.getLogger(__name__).error(f"邮箱告警发送失败: {e}")
        except Exception:
            pass
        return False


def send_alert(subject: str, body: str, to: Optional[str] = None) -> bool:
    # 优先使用飞书告警，保留邮件告警作为 fallback 或并行发送
    # 根据用户需求，这里将主要逻辑切换为飞书
    # 但为了兼容性，如果飞书配置缺失，可以回退到邮件（可选）
    
    # # 尝试发送飞书
    # if WEBHOOK_URL and WEBHOOK_SECRET:
    #     return send_feishu_alert(subject, body)
    
    # 如果没有飞书配置，回退到邮件
    return send_email_alert(subject, body, to)

def _start_log_monitor() -> None:
    global LOG_MONITOR, LAST_WARN_ALERT_AT, LAST_ERROR_ALERT_AT
    if LOG_MONITOR is not None:
        return
    def monitor():
        while True:
            try:
                if LOG_QUEUE is not None:
                    size = LOG_QUEUE.qsize()
                    ratio = size / float(QUEUE_MAXSIZE)
                    now = time.time()
                    if ratio >= QUEUE_ERROR_THRESHOLD and (now - LAST_ERROR_ALERT_AT) >= ALERT_COOLDOWN_SECONDS:
                        logging.getLogger(__name__).error(f"日志队列占用率 {ratio:.2f}, size={size}/{QUEUE_MAXSIZE}")
                        send_feishu_alert("日志队列错误告警", f"队列占用率 {ratio:.2f}, size={size}/{QUEUE_MAXSIZE}")
                        LAST_ERROR_ALERT_AT = now
                    elif ratio >= QUEUE_WARN_THRESHOLD and (now - LAST_WARN_ALERT_AT) >= ALERT_COOLDOWN_SECONDS:
                        logging.getLogger(__name__).warning(f"日志队列占用率 {ratio:.2f}, size={size}/{QUEUE_MAXSIZE}")
                        send_feishu_alert("日志队列警告", f"队列占用率 {ratio:.2f}, size={size}/{QUEUE_MAXSIZE}")
                        LAST_WARN_ALERT_AT = now
                time.sleep(FLUSH_INTERVAL)
            except Exception:
                time.sleep(FLUSH_INTERVAL)
    LOG_MONITOR = threading.Thread(target=monitor, daemon=True)
    LOG_MONITOR.start()

def _load_env_from_dotenv() -> None:
    try:
        env_path = os.path.join(os.path.dirname(__file__), ".env")
        if not os.path.isfile(env_path):
            return
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if k and v and (k not in os.environ):
                    os.environ[k] = v
    except Exception:
        pass

def _get_emergency_handler() -> logging.Handler:
    """
    获取或初始化紧急日志处理器（本地文件兜底）。
    """
    global EMERGENCY_HANDLER
    if EMERGENCY_HANDLER:
        return EMERGENCY_HANDLER
    
    try:
        # 确保日志目录存在
        log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, "market_emergency.log")
        
        # 使用 RotatingFileHandler 避免文件无限增长 (10MB * 5)
        handler = RotatingFileHandler(
            log_file, maxBytes=10*1024*1024, backupCount=5, encoding='utf-8'
        )
        formatter = logging.Formatter(
            '%(asctime)s - %(task_id)s - %(name)s - %(levelname)s - %(message)s'
        )
        handler.setFormatter(formatter)
        EMERGENCY_HANDLER = handler
        return handler
    except Exception:
        # 如果连创建文件都失败，退化为 stderr
        return logging.StreamHandler(sys.stderr)

class PostgresLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        _start_log_worker()

    def emit(self, record: logging.LogRecord) -> None:
        global DROPPED_LOGS_COUNT, LAST_DROP_LOG_TIME
        try:
            message = record.getMessage()
            extra = {
                "pathname": getattr(record, "pathname", None),
                "lineno": getattr(record, "lineno", None),
                "funcName": getattr(record, "funcName", None),
            }
            level = record.levelname
            module = getattr(record, "name", None)
            task_id_val = getattr(record, "task_id", None) or current_task_id.get() or "unknown"
            
            # 确保 record 上有 task_id，供 fallback formatter 使用
            if not hasattr(record, "task_id"):
                record.task_id = task_id_val

            if LOG_QUEUE is not None:
                try:
                    LOG_QUEUE.put_nowait((level, module, message, task_id_val, Json(extra)))
                except queue.Full:
                    # === 智能分级丢弃策略 ===
                    try:
                        # 策略：WARNING(30)及以上级别强制落盘，INFO(20)及以下丢弃
                        if record.levelno >= logging.WARNING:
                            h = _get_emergency_handler()
                            h.emit(record)
                        else:
                            DROPPED_LOGS_COUNT += 1
                            now = time.time()
                            # 简单的限流打印，避免 stderr 刷屏 (每5秒提示一次)
                            if now - LAST_DROP_LOG_TIME >= 5.0:
                                sys.stderr.write(f"[LogDB] 队列已满，过去5秒丢弃 {DROPPED_LOGS_COUNT} 条低优先级日志\n")
                                DROPPED_LOGS_COUNT = 0
                                LAST_DROP_LOG_TIME = now
                    except Exception:
                        pass
                except Exception:
                    # 其他入队异常
                    pass
        except Exception:
            try:
                sys.stderr.write("[LogDB] 日志处理严重错误\n")
            except Exception:
                pass

class ContextPropagatingThreadPoolExecutor(ThreadPoolExecutor):
    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any):
        """
        线程池任务提交时自动传播当前上下文（包含 task_id）。

        参数:
        - fn: 任务函数
        - args: 位置参数
        - kwargs: 关键字参数

        返回值:
        - Future 对象

        异常:
        - 统一按错误码506处理
        """
        ctx = contextvars.copy_context()
        def runner(*a: Any, **kw: Any):
            return ctx.run(fn, *a, **kw)
        return super().submit(runner, *args, **kwargs)

def submit_with_task_context(executor: ThreadPoolExecutor, fn: Callable[..., Any], *args: Any, **kwargs: Any):
    """
    在不更换执行器的前提下，为一次提交传播当前上下文。

    参数:
    - executor: 线程池执行器
    - fn: 任务函数
    - args: 位置参数
    - kwargs: 关键字参数

    返回值:
    - Future 对象

    异常:
    - 统一按错误码506处理
    """
    ctx = contextvars.copy_context()
    def runner(*a: Any, **kw: Any):
        return ctx.run(fn, *a, **kw)
    return executor.submit(runner, *args, **kwargs)

def start_thread_with_task_id(target: Callable[..., Any], *args: Any, task_id: Optional[str] = None, **kwargs: Any) -> threading.Thread:
    """
    启动普通线程并在其生命周期内设置/清理 task_id。

    参数:
    - target: 线程入口函数
    - args: 位置参数
    - task_id: 任务唯一标识
    - kwargs: 关键字参数

    返回值:
    - 已启动的 Thread 对象

    异常:
    - 统一按错误码506处理
    """
    def runner(*a: Any, **kw: Any):
        set_current_task_id(task_id)
        try:
            return target(*a, **kw)
        finally:
            set_current_task_id(None)
    t = threading.Thread(target=runner, args=args, kwargs=kwargs)
    t.start()
    return t

def setup_logging(service_name: str, task_id: str) -> List[logging.Handler]:
    """
    注册“任务专属”日志处理器，不重置全局配置，支持并发隔离。

    参数:
    - service_name: 服务名称（如 'dashboard', 'bands', 'asin_full' 等）
    - task_id: 任务唯一标识（用于区分并发请求）

    返回值:
    - 已注册到根记录器的处理器列表

    异常:
    - 文件创建失败、处理器注册异常等应由调用方捕获并按错误码506进行处理
    """
    _ensure_base_config()
    current_task_id.set(task_id)

    formatter = logging.Formatter('%(asctime)s - %(task_id)s - %(name)s - %(levelname)s - %(message)s')

    root = logging.getLogger()
    global DB_HANDLER_INSTALLED
    if not DB_HANDLER_INSTALLED:
        handler = PostgresLogHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
        DB_HANDLER_INSTALLED = True

    logging.info(f"日志系统初始化: service={service_name}, task_id={task_id}")
    return []

def remove_task_logging(service_name: str, task_id: str) -> int:
    """
    移除并关闭指定任务的日志处理器，避免资源泄露。

    参数:
    - service_name: 服务名称
    - task_id: 任务唯一标识

    返回值:
    - 已移除处理器数量

    异常:
    - 处理器移除失败等应由调用方捕获并按错误码506进行处理
    """
    key = f"{service_name}:{task_id}"
    root = logging.getLogger()
    removed = 0
    handlers = TASK_HANDLERS.pop(key, [])
    for h in handlers:
        try:
            root.removeHandler(h)
        except Exception:
            pass
        try:
            h.close()
        except Exception:
            pass
        removed += 1
    return removed

def set_current_task_id(task_id: Optional[str]) -> None:
    """
    设置当前任务ID上下文，用于日志记录关联。

    参数:
    - task_id: 任务唯一标识；传入 None 将重置为未知

    返回值: 无

    异常: 无（调用方统一按错误码506处理）
    """
    current_task_id.set(task_id)