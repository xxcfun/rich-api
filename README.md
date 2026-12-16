# 希望你一夜暴富 FastAPI

API 域名为 `api.rich.xxcfun.cn`。DNS 添加 A 记录 `api.rich` 指向 `47.104.3.183`。H5 由 Vercel 托管在 `rich.xxcfun.cn`，浏览器直接访问后端的 `/api/*`。FastAPI 允许前端域名跨域读取。

## 安装和运行

在本项目根目录执行。需要 Python、Node.js、npm 和 curl。服务工作目录需允许写入档案、实验报告和研究库。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
npm ci
npm run api
```

使用 `curl -fsS http://127.0.0.1:8000/api/health` 检查两个档案。使用 `npm run test:api` 运行测试。用 `RISING_SYNC=0 npm run api` 启动时可暂停自动同步。

## 部署

把 [Caddy 配置](deploy/Caddyfile) 合并进服务器的 Caddyfile，云服务器开放 80 和 443 端口。FastAPI 以单进程监听 `127.0.0.1:8000`，由系统服务管理器从本项目目录启动。Caddy 对外转发 `/api/*` 的 GET、HEAD 和跨域预检 OPTIONS。管理端点可通过本机 API 使用。

保留 `src/data` 的两份 CSV、`docs/reports` 中的前瞻记录以及 `.runtime/` 中的运行数据。研究库迁移时保留 `.runtime/model.key` 的私有权限。后端自带 Node 统计脚本及其所需模块，可以独立安装和运行。

上线后使用 `curl -i -H "Origin: https://rich.xxcfun.cn" https://api.rich.xxcfun.cn/api/health` 检查响应中的 `Access-Control-Allow-Origin`。
