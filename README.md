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

## 黄金 JSON API（小程序/网页接入）
基础地址 `https://ai-gateway-lm607gfa-brave-otter-8.cloady.io`，公开只读、无需令牌、
CORS `Access-Control-Allow-Origin: *`（含 OPTIONS 预检），价格服务端缓存 60 秒，
建议客户端每 10 分钟拉一次。接口文档页：`GET /gold/api/docs`。

| 端点 | 说明 |
|---|---|
| `GET /gold/api/gold` | 全量数据（旧扁平格式，兼容 Altare 推送与黄金页自动刷新） |
| `GET /gold/api/price` | 实时价格：黄金9999/伦敦金/纽约期金/汇率/涨跌/开高低昨收/数据时间 |
| `GET /gold/api/history` | 近7日收盘与涨跌、月内区间与位置、比昨天/上周/上月 |
| `GET /gold/api/brands` | 品牌金价+银行金条测算表（`estimated:true`，含校准日 `cal_date`） |
| `GET /gold/api/analysis` | AI 每日行情分析（`lines`/`text`/`generated_date`） |
| `GET /gold/api/docs` | 中文接口文档（字段表、示例、wx.request 示例） |

新端点统一响应 `{code:0, message:"ok", data:{...}, updated_at}`；价格为数字类型，
取不到为 `null` 不编造；单位：黄金9999/品牌/银行/历史为 CNY/gram（元/克），
伦敦金/纽约期金为 USD/troy_ounce（美元/金衡盎司，另有 `price_cny_per_gram` 折合元/克）；
时间均为北京时间。

微信小程序示例：
```js
wx.request({
  url: 'https://ai-gateway-lm607gfa-brave-otter-8.cloady.io/gold/api/price',
  method: 'GET',
  success(res) {
    if (res.data.code === 0) {
      const au = res.data.data.quotes.au9999;
      console.log('黄金9999', au.price, au.unit, au.updated_at);
    }
  }
});
```

⚠️ 备案提醒：小程序正式版 request 合法域名需 ICP 备案域名，cloady.io 子域名大概率
过不了备案校验；开发阶段在开发者工具勾「不校验合法域名」调试，正式上线需自有
备案域名做转发/绑定。
