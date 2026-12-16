# FastAPI 本地服务

在项目根目录安装依赖并启动，已验证 Python 3.9.6、Node 24 和 macOS。运行中只监听本机，使用一个工作进程。服务退出后可用 npm run api 重启。服务运行期间默认定时同步，可选安装 [macOS 登录自启动](../docs/V5.1-稳定性与自动化.md)。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
npm ci
npm run build
npm run api
```

打开 [H5](http://127.0.0.1:8000/) 或 [接口文档](http://127.0.0.1:8000/docs)。服务端读取项目 CSV，不接收个人库、预测或训练数据。端口变更会隔离浏览器本地数据，旧地址上的个人库可通过实验室导出后重新导入。旧实验和锁定记录留在原地址。

| 请求 | 用途 |
| --- | --- |
| GET /api/v1/{game}/diagnostics | [V6.1 研究诊断](../docs/V6.1-研究诊断中心.md)，可用 cutoff 指定快照期号 |
| GET /api/v1/{game}/dashboard | 只读双彩种摘要、验证结果、任务、特征贡献及简报目录 |
| GET /api/v1/{game}/briefings/{period} | 北京时间 YYYY-MM-DD 日报或 YYYY-MM 月报快照 |
| GET /api/health | 校验两个档案并返回条数和末期开奖 |
| GET /api/v1/{game}/draws | 倒序分页，start 和 end 为闭区间期号，page 从 1 起，size 默认 50，最大 500 |
| GET /api/v1/{game}/draws/latest | 本地库末期开奖 |
| GET /api/v1/{game}/draws/{issue} | 单期详情。期号为字符串，保留前导零 |
| GET /api/v1/{game}/archive.csv | 完整历史数据 |
| POST /api/v1/{game}/refresh | 调用固定官方更新脚本，要求请求头 X-Rising-Action 为 refresh |
| GET /api/v1/{game}/validation | 统一统计验证，cutoff 可选历史截止期，默认最新。forward 为当前全部共同核验统计 |
| GET /api/v1/{game}/models | 模型版本、当前输出、进度与占用状态 |
| GET /api/v1/{game}/models/{key} | 训练报告、滚动验证、参数和环境 |
| POST /api/v1/{game}/models/start | strategy 查询参数为 auto 或 basic，异步启动 |
| POST /api/v1/{game}/models/cancel | 取消本彩种进行中的训练中心任务 |
| POST /api/v1/{game}/models/{key}/activate | 验证模型并复算，成功才切换 |
| GET /api/v1/{game}/tasks | 当前彩种及全局任务，limit 默认 25，最大 200 |
| GET /api/v1/{game}/experiments | 返回运行状态、下次核对时间、最新期号和最近一次成功的实验报告 |
| POST /api/v1/{game}/train | 强制重新训练并等待结果，要求请求头 X-Rising-Action 为 train |
| GET /api/v1/{game}/research | 版本列表及全量前瞻排名，limit 默认 30、上限 100，offset 从 0 起 |
| GET /api/v1/{game}/research/{run} | 指定版本的实验指标、特征重要性、融合权重与预测快照 |

模型中心的三个 POST 请求都要求本机同源及请求头 `X-Rising-Action: models`。详见 [V5.3 训练和恢复](../docs/V5.3-模型训练中心.md)。迁移研究库时请另行安全保存 .runtime/model.key，密钥不随数据库备份。

game 取 ssq 或 dlt。大乐透的 redBalls 表示前区，blueBall 和 blueBall2 表示两枚后区号码，沿用已有 H5 数据格式。

在后端托管的页面进入实验室，选择只读历史库并点击“同步官方开奖”。更新需 curl 和网络，会写入项目对应 CSV。冲突或获取失败时检查服务日志。页面启动会读取两份 CSV，按既有样例校验并只接受追加。失败时回退到构建快照，实验室显示警告。服务端同步后自动核验 V4 主方案及 V5 逐期登记，并生成 [V5.4 统一统计报告](../docs/V5.4-统一回测与统计验证.md)。静态部署和 Vite 开发模式仍使用内置快照。

默认首页为 [V6.0 研究驾驶舱](../docs/V6.0-研究驾驶舱.md)。自动简报保存在研究库中。页面刷新只读取本地数据。

## 自动同步与实验

启动时及每天北京时间 08:00、22:00、22:30、23:30，依次核对双色球和大乐透。同步出错后分别等待 60 秒、120 秒重试。网络失败时仍可用已有档案做实验。用 `RISING_SYNC=0 npm run api` 关闭启动和定时任务，仍可在实验室手动操作。

后台按 CSV 的 SHA-256 和实验版本复用报告。首次运行、数据或版本变化时按彩种串行训练，训练版本与逐期记录保存在 `.runtime/research.sqlite3`。训练失败时保留旧报告，请核对报告截止期。修改特征或算法时更新 registry.py 的 VERSION。原研究版本保存实验参数、指标和输出，V5.3 训练中心另行保存可加载的模型。详见 [V5 研究中心](../docs/V5.0-智能模型研究中心.md)。

V5.2 同步生成 [扩展特征研究](../docs/V5.2-特征工程中心.md)，报告 featureSet 描述定义，两个分区的 study 包含 26 项特征对照、消融及相关性结果。

前瞻分支每个号码按分区独立构造特征，使用目标期之前的 30 期。前 30 期预热，最后 400 期按时间平分为验证集和测试集，中间数据用于训练。逻辑回归、随机森林、XGBoost、LightGBM 和神经网络各比较两组参数，以验证集 Brier 分数较低者为准。测试期间固定模型，逐期更新输入。下期预测单独按选定参数拟合至最新开奖。M14 对五个模型的输出取算术平均。M15 使用目标期前 60 期的误差调整权重。

Brier 分数衡量每个号码出现概率的均方误差，越低越好。平均命中数按区内得分最高的规定数量计算。若区内 N 个号码每期抽 k 个，均匀基准的 Brier 为 (k/N)(1−k/N)，随机选 k 个的期均命中为 k²/N。相邻报告的测试窗口高度重叠，不能当成独立复验。历史实验与前瞻登记分开，不能据此推断未来中奖率提高。

## 本地验证

本服务用于本机开发，无公网认证、限流或多进程锁。不要公开暴露更新端点，避免同时运行命令行更新。后端测试使用模拟更新进程，避免修改源文件。

```sh
npm run test:api
node scripts/check_api.mjs
```

第二条命令需先启动服务并安装 Chrome。
