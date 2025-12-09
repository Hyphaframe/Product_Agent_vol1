from copy import deepcopy
import psycopg2
from datetime import datetime
import json
import os
# 数据库连接信息
sql_url = os.getenv('AGENT_LOG_DB_URL','postgresql://postgres:a1472583@113.44.153.221:8665/market')
schema_name = os.getenv('AGENT_LOG_SCHEMA','test_agent_log')
table_name = os.getenv('AGENT_LOG_TABLE','test_agent_api_log')
DB_AVAILABLE = True

def get_db_connection():
    """
    创建并返回数据库连接

    参数:
    - 无

    返回值:
    - psycopg2.extensions.connection: 数据库连接对象

    异常:
    - 连接失败会抛出异常，调用方应按错误码 506 处理
    """
    conn = psycopg2.connect(sql_url)
    return conn
# 获取Log_Record对象的所有字段
fields = ['task_id', 'type','params', 'log_str', 'log_json', 'log_json_fields', 'response_time', 'error_msg']
def initialize_database():
    """
    初始化数据库，创建必要的表、列与索引

    参数:
    - 无

    返回值:
    - 无

    异常:
    - 执行DDL失败时抛出异常，调用方应按错误码 506 处理
    """
    conn = get_db_connection()
    c = conn.cursor()
    # 创建表结构
    c.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_name}")
    c.execute(f'''
        CREATE TABLE IF NOT EXISTS {schema_name}.{table_name} (
            record_id SERIAL PRIMARY KEY,
            task_id TEXT,
            type TEXT,
            params TEXT,
            log_str TEXT,
            log_json TEXT,
            log_json_fields TEXT,
            response_time FLOAT,
            error_msg TEXT,
            create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    # 如果表已经存在，检查并添加缺少的列
    column_check_and_add = [
        ('type', 'TEXT'),
        ('response_time', 'FLOAT'),
        ('log_str', 'TEXT'),
        ('log_json', 'TEXT'),
        ('log_json_fields', 'TEXT'),
        ('error_msg', 'TEXT'),
    ]
    for column_name, column_type in column_check_and_add:
        c.execute(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns 
                               WHERE table_schema='{schema_name}' AND table_name='{table_name}' AND column_name='{column_name}') THEN
                    ALTER TABLE {schema_name}.{table_name} ADD COLUMN {column_name} {column_type};
                END IF;
            END
            $$;
        """)
    # 创建常用索引以提升查询性能
    try:
        c.execute(f"CREATE INDEX IF NOT EXISTS idx_{schema_name}_{table_name}_task_id ON {schema_name}.{table_name}(task_id)")
        c.execute(f"CREATE INDEX IF NOT EXISTS idx_{schema_name}_{table_name}_type ON {schema_name}.{table_name}(type)")
        c.execute(f"CREATE INDEX IF NOT EXISTS idx_{schema_name}_{table_name}_create_time ON {schema_name}.{table_name}(create_time)")
    except Exception:
        pass
    conn.commit()
    conn.close()
# 确保数据库已初始化
try:
    initialize_database()
except Exception as _init_e:
    DB_AVAILABLE = False


class API_Log_Record:
    """
    API日志记录数据类

    参数:
    - task_id: 任务唯一标识，用于关联一次接口调用
    - type: 接口类型标识，例如 'competitor_lookup'、'dashboard' 等
    - params: 请求参数，字典或字符串，入库时会转为字符串
    - log_str: 纯文本日志内容，支持追加
    - log_json: 结构化日志内容，字典会以JSON字符串入库并自动抽取字段
    - log_json_fields: 提取的 log_json 的键列表字符串
    - response_time: 响应耗时，秒
    - error_msg: 错误信息累计文本

    返回值:
    - 无

    异常:
    - 统一在调用方按错误码 506 处理本类方法抛出的异常
    """
    def __init__(self, task_id, type, params, log_str=None, log_json=None, log_json_fields=None, response_time=None, error_msg=None):
        self.task_id = task_id
        self.type = type
        self.params = params
        self.log_str = log_str
        self.log_json = log_json if log_json is not None else {}
        self.log_json_fields = log_json_fields
        self.response_time = response_time
        self.error_msg = error_msg
    # 所有字典类型都转换为字符串
    def to_string(self):
        """
        生成适合入库的对象副本，处理字典与数值的序列化与规整

        参数:
        - 无

        返回值:
        - API_Log_Record: 可直接用于数据库写入的副本对象

        异常:
        - 无
        """
        result = deepcopy(self)
        for k, v in result.__dict__.items():
            if k == 'log_json' and isinstance(v, dict):
                # log_json 字段转换为 JSON 字符串（ensure_ascii=False）
                result.__dict__[k] = json.dumps(v, ensure_ascii=False)
                # 自动提取 log_json 的 keys，转换为列表字符串存储到 log_json_fields（每次更新都重新提取）
                result.log_json_fields = json.dumps(list(v.keys()), ensure_ascii=False)
            elif isinstance(v, dict):
                # result.__dict__[k] = json.dumps(v, ensure_ascii=False) #json写到数据库里bool值会变成小写
                result.__dict__[k] = str(v)
            elif k == 'response_time' and isinstance(v, float):
                result.__dict__[k] = round(float(v), 3)
        # 如果 log_json 不是字典但已经是字符串，尝试从字符串解析并提取 keys
        if result.log_json and isinstance(result.log_json, str):
            try:
                log_json_dict = json.loads(result.log_json)
                if isinstance(log_json_dict, dict):
                    # 每次更新都重新提取 keys，转换为列表字符串
                    result.log_json_fields = json.dumps(list(log_json_dict.keys()), ensure_ascii=False)
            except (json.JSONDecodeError, TypeError):
                pass
        return result
            # elif v is not None and not isinstance(v, str):
            #     self.__dict__[k] = str(v)
    def log(self,*args,**kwargs):
        """
        追加纯文本日志

        参数:
        - *args: 文本片段
        - **kwargs: 键值对，将以 key=value 形式拼接

        返回值:
        - 无

        异常:
        - 无
        """
        if not self.log_str:
            self.log_str=''
        self.log_str+=f'{"".join(args)}'
        self.log_str+=f'{"".join([f"{k}={v}" for k, v in kwargs.items()])}'
        self.log_str+='\n'
        #新增日志到log_str,实现类似print的效果
    
    def log_error(self, error_msg):
        """
        记录错误信息到 error_msg 字段，自动带时间戳

        参数:
        - error_msg: 错误文本

        返回值:
        - 无

        异常:
        - 无
        """
        if not self.error_msg:
            self.error_msg = ''
        if not error_msg: #如果error_msg为空，则不记录
            return
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.error_msg += f'[{timestamp}] {error_msg}\n'
    
    def log_dict(self, key_name, value):
        """
        记录结构化字典到 log_json 字段

        参数:
        - key_name: 字典写入的键名
        - value: 字典或可序列化对象

        返回值:
        - 无

        异常:
        - 无
        """
        if not self.log_json:
            self.log_json = {}
        self.log_json[key_name] = value
    
    @staticmethod
    def create_new_record(log_record):
        """
        创建新的API日志记录

        参数:
        - log_record: API_Log_Record 实例

        返回值:
        - int: 新记录的 record_id

        异常:
        - 写库失败时抛出异常，调用方应按错误码 506 处理
        """
        if not DB_AVAILABLE:
            return None
        log_record=log_record.to_string()
        
        conn = get_db_connection()
        try:
            c = conn.cursor()
            
            # 创建字段字符串和参数占位符
            fields_str = ', '.join(fields)
            placeholders = ', '.join(['%s'] * len(fields))
            
            # 构建SQL语句
            sql = f"INSERT INTO {schema_name}.{table_name} ({fields_str}) VALUES ({placeholders}) RETURNING record_id"
            
            # 准备参数值，将字典转换为JSON字符串
            values = []
            for field in fields:
                value = getattr(log_record, field)
                if isinstance(value, dict):
                    value = json.dumps(value, ensure_ascii=False)
                values.append(value)
            
            # 执行SQL
            c.execute(sql, values)
            record_id = c.fetchone()[0]
            conn.commit()
            return record_id
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def update_record(record_id, log_record):
        """
        全量更新API日志记录

        参数:
        - record_id: 记录ID
        - log_record: API_Log_Record 实例

        返回值:
        - 无

        异常:
        - 写库失败时抛出异常，调用方应按错误码 506 处理
        """
        if not DB_AVAILABLE:
            return
        log_record=log_record.to_string()
        conn = get_db_connection()
        try:
            c = conn.cursor()
            
            # 构建SET部分的SQL语句
            set_clause = ', '.join([f"{field} = %s" for field in fields])
            
            # 构建完整的SQL语句
            sql = f"UPDATE {schema_name}.{table_name} SET {set_clause} WHERE record_id = %s"
            
            # 准备参数值，将字典转换为JSON字符串
            values = []
            for field in fields:
                value = getattr(log_record, field)
                if isinstance(value, dict):
                    value = json.dumps(value, ensure_ascii=False)
                values.append(value)
            values.append(record_id)  # 添加WHERE条件的参数
            
            # 执行SQL
            c.execute(sql, values)
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()
    
    @staticmethod
    def update_fields(record_id, **kwargs):
        """
        部分字段更新

        参数:
        - record_id: 记录ID
        - kwargs: 需要更新的字段键值对，仅支持 `fields` 列表中的字段

        返回值:
        - 无

        异常:
        - 执行数据库更新失败时抛出异常，调用方应按错误码 506 处理
        """
        if not DB_AVAILABLE:
            return
        allowed = set(fields)
        update_items = {k: v for k, v in kwargs.items() if k in allowed}
        if not update_items:
            return
        # 转换字典与时间等类型
        if 'log_json' in update_items and isinstance(update_items['log_json'], dict):
            update_items['log_json_fields'] = json.dumps(list(update_items['log_json'].keys()), ensure_ascii=False)
            update_items['log_json'] = json.dumps(update_items['log_json'], ensure_ascii=False)
        if 'params' in update_items and isinstance(update_items['params'], dict):
            update_items['params'] = str(update_items['params'])
        if 'response_time' in update_items and isinstance(update_items['response_time'], float):
            update_items['response_time'] = round(float(update_items['response_time']), 3)
        set_clause = ', '.join([f"{k} = %s" for k in update_items.keys()])
        sql = f"UPDATE {schema_name}.{table_name} SET {set_clause} WHERE record_id = %s"
        values = list(update_items.values()) + [record_id]
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute(sql, values)
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_record(record_id):
        """
        按记录ID查询一条日志

        参数:
        - record_id: 记录ID

        返回值:
        - dict: 日志记录字典，若不存在返回 None

        异常:
        - 执行数据库查询失败时抛出异常，调用方应按错误码 506 处理
        """
        if not DB_AVAILABLE:
            return None
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute(f"SELECT record_id,{', '.join(fields)},create_time FROM {schema_name}.{table_name} WHERE record_id = %s", (record_id,))
            row = c.fetchone()
            if not row:
                return None
            keys = ['record_id'] + fields + ['create_time']
            return dict(zip(keys, row))
        except Exception as e:
            raise e
        finally:
            conn.close()

    @staticmethod
    def list_records(task_id=None, type=None, limit=100, order='desc'):
        """
        条件查询日志列表

        参数:
        - task_id: 任务ID，可选
        - type: 接口类型，可选
        - limit: 返回数量上限，默认 100
        - order: 排序方向 'asc' 或 'desc'，按 create_time 排序

        返回值:
        - list[dict]: 日志记录列表

        异常:
        - 执行数据库查询失败时抛出异常，调用方应按错误码 506 处理
        """
        if not DB_AVAILABLE:
            return []
        where = []
        params = []
        if task_id:
            where.append("task_id = %s")
            params.append(task_id)
        if type:
            where.append("type = %s")
            params.append(type)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        order_sql = "ASC" if order.lower() == 'asc' else "DESC"
        sql = f"SELECT record_id,{', '.join(fields)},create_time FROM {schema_name}.{table_name} {where_sql} ORDER BY create_time {order_sql} LIMIT %s"
        params.append(limit)
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute(sql, tuple(params))
            rows = c.fetchall()
            keys = ['record_id'] + fields + ['create_time']
            return [dict(zip(keys, row)) for row in rows]
        except Exception as e:
            raise e
        finally:
            conn.close()
        
        
if __name__ == '__main__':
    api_log_record = API_Log_Record(
        task_id='test_task',
        type='demo_interface',
        params={'test': 'test'},
        log_str='initial log',
        log_json={'test': 'test'},
        response_time=1.234,
        error_msg=''
    )
    record_id = API_Log_Record.create_new_record(api_log_record)
    print(record_id)
