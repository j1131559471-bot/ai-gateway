# AI 员工网关

OpenAI 兼容代理：AMD Radeon Token Factory（DeepSeek/GLM/Qwen）+ OpenRouter 免费模型。
手机 ChatBox / Cherry Studio 填网关地址和令牌即可连。

环境变量：`GATEWAY_TOKEN`（网关令牌，必填）、`AMD_KEY`、`OPENROUTER_KEY`、`PORT`。
路由：模型名含 `/` 或以 `:free` 结尾走 OpenRouter，其余走 AMD；`or/`、`amd/` 前缀强制指定。
启动：`python3 app.py`
