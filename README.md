# AI 员工网关

OpenAI 兼容代理：AMD Radeon Token Factory（DeepSeek/GLM/Qwen）+ OpenRouter 免费模型。
手机 ChatBox / Cherry Studio 填网关地址和令牌即可连。

环境变量：`GATEWAY_TOKEN`（网关令牌，必填）、`AMD_KEY`、`OPENROUTER_KEY`、`PORT`。
路由：模型名含 `/` 或以 `:free` 结尾走 OpenRouter，其余走 AMD；`or/`、`amd/` 前缀强制指定。
启动：`python3 app.py`

## 每日黄金资讯（/gold）
黄金页挂在网关域名 `/gold`，摘要 JSON 在 `/gold/api/gold`（Altare 简报站每天 09:10 拉取发 Bark，`GOLD_SITE_URL` 填 `https://<网关域名>/gold`）。
数据：金价通 goldauprice.com 实时接口 + Yahoo/新浪降级；品牌/金条/回收为测算参考。
AI 分析用现有 `AMD_KEY` 调 DeepSeek-V4.1-Flash，每天一次。/gold 公开访问，不回显任何密钥。
