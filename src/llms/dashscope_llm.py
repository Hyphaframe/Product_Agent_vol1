
"""
DashScope LLM 客户端实现
支持通义千问模型
"""
from typing import Optional, Dict, Any, List
from openai import OpenAI
import json
import os
import logging
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

logger = logging.getLogger(__name__)

class DashScopeLLM:
    """DashScope LLM 客户端 (OpenAI 兼容接口)"""
    
    def __init__(self, api_key: str, model_name: str = "qwen-plus", base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"):
        """
        初始化 DashScope 客户端
        
        Args:
            api_key: DashScope API 密钥
            model_name: 模型名称,默认 qwen-plus
            base_url: API 端点
        """
        self.api_key = api_key
        self.model_name = model_name
        self.base_url = base_url
        
        # 使用 OpenAI SDK 初始化，因为 DashScope 提供了兼容接口
        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        retry=retry_if_exception_type(Exception),
        reraise=True
    )
    def _call_api(self, params: Dict[str, Any]) -> Any:
        """调用 API (带重试)"""
        try:
            return self.client.chat.completions.create(**params)
        except Exception as e:
            logger.warning(f"DashScope API 调用失败，正在重试: {str(e)}")
            raise e

    def chat(self, messages: List[Dict[str, str]], json_schema: Optional[Dict] = None, **kwargs) -> Dict[str, Any]:
        """
        使用消息列表调用 LLM,支持 JSON Schema 结构化输出
        
        Args:
            messages: 消息列表,格式为 [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}]
            json_schema: JSON Schema 定义,用于结构化输出
            **kwargs: 其他参数(temperature, max_tokens 等)
            
        Returns:
            解析后的 JSON 对象(如果提供了 json_schema)或字符串响应
        """
        try:
            # 构建请求参数
            params = {
                "model": self.model_name,
                "messages": messages,
                "temperature": kwargs.get("temperature", 0.7),
            }
            
            # 如果提供了 max_tokens，添加到参数中
            if "max_tokens" in kwargs:
                params["max_tokens"] = kwargs["max_tokens"]
            
            # 如果提供了 JSON Schema,使用 response_format (如果 DashScope 支持)
            # 注意: 并非所有 DashScope 模型都完全支持 OpenAI 格式的 json_schema response_format
            # 对于不支持的情况，可能需要在 prompt 中强调 JSON 格式，并手动解析
            if json_schema:
                # 尝试使用 OpenAI 兼容的 response_format
                # 注意：部分模型可能不支持 strict: True
                params["response_format"] = {
                    "type": "json_object" # DashScope 兼容模式通常支持 json_object
                }
                # 将 schema 提示添加到 system prompt 中以增强效果
                schema_prompt = f"\n请以 JSON 格式输出，符合以下 Schema:\n{json.dumps(json_schema, ensure_ascii=False)}"
                
                # 查找 system message 并追加，如果没有则创建
                system_msg_found = False
                for msg in messages:
                    if msg["role"] == "system":
                        msg["content"] += schema_prompt
                        system_msg_found = True
                        break
                if not system_msg_found:
                    messages.insert(0, {"role": "system", "content": schema_prompt})

            # 调用 API (使用带重试的内部方法)
            response = self._call_api(params)
            
            # 提取响应内容
            if response.choices and response.choices[0].message:
                content = response.choices[0].message.content
                
                # 如果使用了 JSON Schema,解析 JSON
                if json_schema:
                    try:
                        # 尝试清理 markdown 代码块标记
                        clean_content = content.replace("```json", "").replace("```", "").strip()
                        return json.loads(clean_content)
                    except json.JSONDecodeError:
                        logger.error(f"JSON 解析失败: {content}")
                        # 简单的重试或错误处理逻辑可以加在这里
                        raise Exception("模型未返回有效的 JSON 格式")
                else:
                    return content
            else:
                raise Exception("API 返回空响应")
                
        except Exception as e:
            logger.error(f"DashScope API 调用错误: {str(e)}")
            raise e

    def get_model_info(self) -> str:
        """返回模型信息"""
        return f"DashScope ({self.model_name})"
