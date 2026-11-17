# AgentFaultLab：工具型智能体故障注入与可靠性评测平台

本项目面向工具型智能体，支持注入超时、限流、Schema 异常、MCP 断连
及"响应丢失"等故障，评估智能体能否通过重试、降级、熔断和幂等机制安全恢复。

> 当前状态：开发中。

## 本地运行

    py -3.12 -m venv venv
    .\venv\Scripts\python.exe -m pip install pydantic pytest
    .\venv\Scripts\python.exe -m pytest