import warnings
warnings.filterwarnings("ignore", message="The pynvml package is deprecated")

import os
import sys
import json
import time
import uuid
import traceback
import logging
from flask import Flask, request, Response, jsonify
from dotenv import load_dotenv

# 加载 .env 环境变量
load_dotenv()

# 将项目根目录加入 sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

from src import DeepSearchAgent, Config
from api_log_db import API_Log_Record
from logging_setup import setup_logging, set_current_task_id, remove_task_logging

app = Flask(__name__)


def _init_api_log_record(interface_type, data, task_id):
    """
    初始化接口日志记录

    参数:
    - interface_type: 接口类型标识
    - data: 请求体JSON对象
    - task_id: 任务ID

    返回值:
    - (start_time, api_log_record, record_id): 开始时间戳、日志对象、入库记录ID
    """
    start_time = time.time()
    api_log_record = API_Log_Record(task_id=task_id, type=interface_type, params=data)
    try:
        record_id = API_Log_Record.create_new_record(api_log_record)
    except Exception:
        record_id = None
    return start_time, api_log_record, record_id

def _finalize_api_log_record(record_id, api_log_record, start_time, error_message=None):
    """
    结束并更新接口日志记录
    """
    if not api_log_record:
        return
    if error_message:
        api_log_record.log_error(error_message)
    response_time = round(time.time() - start_time, 3)
    api_log_record.response_time = response_time
    try:
        if record_id is not None:
            API_Log_Record.update_fields(record_id,
                                         log_str=api_log_record.log_str,
                                         log_json=api_log_record.log_json,
                                         log_json_fields=api_log_record.log_json_fields,
                                         response_time=api_log_record.response_time,
                                         error_msg=api_log_record.error_msg)
    except Exception:
        pass

@app.route('/api/research', methods=['POST'])
def research_api():
    """
    产品创新智能体研究接口
    """
    try:
        data = request.json
        if not data:
            return jsonify({"error": "No JSON data provided"}), 400

        # 获取或生成任务ID
        task_id = data.get('task_id')
        if not task_id:
            task_id = str(uuid.uuid4())
        
        # 初始化应用日志 (Postgres)
        setup_logging("research_api", task_id)
        logger = logging.getLogger(__name__)

        # 初始化接口日志 (API_Log_Record - 用于统计)
        start_time, api_log_record, record_id = _init_api_log_record('research', data, task_id)
        
        # 提取参数
        query = data.get('query')
        dashscope_api_key = data.get('dashscope_api_key')
        tavily_api_key = data.get('tavily_api_key')
        dashscope_model = data.get('dashscope_model', 'qwen-plus')
        
        # 校验参数
        if not query or not dashscope_api_key or not tavily_api_key:
            error_msg = "Missing required parameters (query, dashscope_api_key, tavily_api_key)"
            logger.error(error_msg)
            _finalize_api_log_record(record_id, api_log_record, start_time, error_msg)
            return jsonify({"error": error_msg, "code": 506}), 506

        # 其他配置参数
        max_reflections = data.get('max_reflections', 3)
        max_search_results = data.get('max_search_results', 3)
        max_content_length = data.get('max_content_length', 20000)
        output_dir = data.get('output_dir', 'reports')

        # 构造配置
        try:
            config = Config(
                dashscope_api_key=dashscope_api_key,
                tavily_api_key=tavily_api_key,
                default_llm_provider="dashscope",
                dashscope_model=dashscope_model,
                max_reflections=max_reflections,
                max_search_results=max_search_results,
                max_content_length=max_content_length,
                output_dir=output_dir,
                save_intermediate_states=False,
            )
            # 初始化 Agent
            agent = DeepSearchAgent(config)
            
        except Exception as e:
            error_msg = f"Agent initialization failed: {str(e)}"
            logger.error(error_msg)
            _finalize_api_log_record(record_id, api_log_record, start_time, error_msg)
            return jsonify({"error": error_msg, "code": 506}), 506

        def generate():
            # 确保在生成器上下文中设置 task_id
            set_current_task_id(task_id)
            try:
                # 记录开始日志
                if api_log_record:
                    api_log_record.log(f"Started research for query: {query}")
                logger.info(f"Started research workflow for query: {query}")
                
                # 执行研究
                # 注意：save_report=True 会在服务器端保存报告，这里我们也可以选择保存
                for progress_data in agent.research(query, save_report=True, task_id=task_id):
                    # 将进度数据转换为 JSON 字符串并添加换行符
                    yield json.dumps(progress_data, ensure_ascii=False) + "\n"
                    
                    # 记录过程日志（可选，避免日志过大）
                    # if api_log_record:
                    #    api_log_record.log(f"Node: {progress_data.get('node')}")

                # 完成日志
                if api_log_record:
                    api_log_record.log("Research completed successfully")
                logger.info("Research completed successfully")
                
            except Exception as e:
                error_msg = f"Research execution failed: {str(e)}\n{traceback.format_exc()}"
                if api_log_record:
                    api_log_record.log_error(error_msg)
                logger.error(error_msg)
                # yield 错误信息给前端
                yield json.dumps({"error": str(e), "code": 506}, ensure_ascii=False) + "\n"
            finally:
                # 最终化日志记录
                _finalize_api_log_record(record_id, api_log_record, start_time)
                # 清理上下文
                remove_task_logging("research_api", task_id)
                set_current_task_id(None)

        return Response(generate(), mimetype='application/x-ndjson')

    except Exception as e:
        # 全局异常捕获
        logging.getLogger(__name__).error(f"Global exception: {str(e)}")
        return jsonify({"error": str(e), "code": 506}), 506

if __name__ == "__main__":
    # 启动 Flask 服务
    # 初始化基础日志配置
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger(__name__)
    logger.info("Starting Flask server on port 8888...")
    app.run(host='0.0.0.0', port=7777, debug=False)
