# 🌙 全球智能睡眠每日简报（GitHub Actions 云端免费版）

每天早上 **8:30（北京时间 / Asia/Shanghai）** 由 GitHub Actions 云端自动运行，**电脑关机、断网也能准时推送** 5 条全球智能睡眠前沿资讯（头部厂家、创新产品、核心专利、行业趋势）到你的钉钉群。

## ✨ 特点

- **100% 免费托管**：运行在 GitHub Actions，Python 3 零第三方依赖。
- **全球多源检索 + AI 深度精选**：自动汇总欧美、中国、日韩智能睡眠与专利动态；支持免费 **Gemini API（自带 Google 实时联网搜索）** 或任意 OpenAI 兼容接口（DeepSeek / 硅基流动 / 通义千问等）。
- **钉钉美化卡片排版**：清晰分割线 + 分类图标 + 精炼 1–2 句摘要，支持加签与自定义关键词双校验。

---

## 🚀 5 分钟部署指南

### 第 1 步：新建 GitHub 仓库并上传代码

1. 登录 [GitHub](https://github.com/new) 新建一个仓库（例如 `smart-sleep-dingtalk-bot`，**公开或私有都可以**，公开仓库免费额度无限制）。
2. 将本项目文件（`main.py`、`.github/workflows/daily-sleep-briefing.yml`、`README.md`）推送或直接网页上传到该仓库。

### 第 2 步：在 GitHub 仓库配置 Secrets（密钥）

打开仓库 → **Settings** → **Secrets and variables** → **Actions** → 点击 **New repository secret**，依次添加：

| Secret 名称 | 是否必填 | 填写内容 |
| --- | --- | --- |
| `DINGTALK_WEBHOOK` | 必填 | 你的钉钉机器人 Webhook 完整地址 |
| `DINGTALK_SECRET` | 选填（开启加签时必填） | 你的钉钉加签密钥（`SEC...` 开头） |
| `DINGTALK_KEYWORD` | 选填（开启关键词时必填） | 你的钉钉关键词（如 `智能推送全球智能数据`） |
| `DEEPSEEK_API_KEY` | 推荐（二选一） | 你的 DeepSeek API Key（`sk-...`，默认调用 `deepseek-chat`） |
| `GEMINI_API_KEY` | 可选（二选一） | 在 [Google AI Studio](https://aistudio.google.com/apikey) 申请的免费 Key |

> **改用 DeepSeek / 硅基流动 / 通义千问等模型（可选）**：
> 如果不填 `GEMINI_API_KEY`，改为填写以下 3 个 Secret 即可：
> - `OPENAI_API_KEY`：对应平台 API Key
> - `OPENAI_BASE_URL`：接口地址（例如 DeepSeek 填 `https://api.deepseek.com/v1`，硅基流动填 `https://api.siliconflow.cn/v1`）
> - `OPENAI_MODEL`：模型名称（例如 `deepseek-chat`）

### 第 3 步：一键手动测试运行

1. 打开仓库顶部 **Actions** 标签页 → 左侧点击 **Daily Smart Sleep Briefing**。
2. 点击右侧 **Run workflow** → **Run workflow**。
3. 约 15–30 秒后，你的钉钉群就会收到当天的 5 条美化简报！之后每天早上 **8:30（北京时间）** 会自动运行。

> 注：GitHub Actions 定时调度在整点/半点高峰期偶尔会有 5–15 分钟队列延迟，属于平台正常现象。
