# 企业微信自建应用登录框架

让企业内部应用共用一套登录代码。电脑端使用企业微信扫码，员工在手机企业微信工作台打开应用时自动发起网页授权。每个应用独立配置密钥、可见范围、本地账号和会话。

| 打开方式 | 示例行为 |
| --- | --- |
| 电脑浏览器、电脑企业微信 | 显示「企业微信扫码登录」，点击后打开企业微信 Web 登录页 |
| 手机企业微信工作台 | 已登录时直接进入，未登录时自动授权，失败后可手动重试 |
| 手机系统浏览器或个人微信 | 提示从企业微信工作台打开，不自动授权 |

**使用范围**　Python 3.11+ 和 FastAPI，适用于企业内部自建应用。只核验本企业在用成员。框架不分配角色，不自动开户，也不提供跨系统共享会话。其他语言可以参考[协议和接入步骤](docs/integration.md)。

## 离线试跑

在克隆后的仓库根目录运行。以下命令以 Python 3.12 为例。安装依赖后，演练与测试均可断网进行，无需企业微信账号或应用密钥。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install ".[example,dev]"
python -m examples.offline
python -m pytest -q
```

演练会依次报告电脑扫码和手机工作台的模拟结果。它在进程内访问示例应用，模拟企业微信接口并验证登录和退出。模拟入口仅存在于[演练脚本](examples/offline.py)，正常启动的应用没有模拟登录路由。

## 接入自己的应用

1. **企业微信管理员**　按[应用配置和验收清单](docs/setup.md)准备自建应用、可信域名、授权回调域、出口 IP 和首批测试成员。
2. **应用开发人员**　按[接入指南](docs/integration.md)挂载登录路由，实现 `on_login`。用当前企业、应用和成员的唯一标识查找本地账号，核对权限后签发本系统会话。
3. **部署和验证人员**　先在独立的 HTTPS 测试域名完成电脑扫码、手机免扫码、拒绝访问和退出测试。默认登录状态和示例会话存于**单进程内存**，部署多实例前需替换为共享存储。

```mermaid
sequenceDiagram
    participant U as 员工
    participant A as 自建应用
    participant W as 企业微信
    participant L as 本地账号服务
    U->>A: 从电脑或手机打开应用
    A->>W: 发起扫码登录或网页授权
    W-->>A: 浏览器携带 code 和 state 返回
    A->>A: 核对一次性 state 和浏览器凭据
    A->>W: 换取 UserID 并读取成员
    W-->>A: 返回可读取的成员和状态
    A->>L: 核对企业、应用、成员绑定及账号权限
    alt 已绑定且允许访问
        L-->>A: 签发应用会话
        A-->>U: 返回应用首页
    else 无权访问或未绑定
        A-->>U: 提示重试或联系管理员
    end
```

## 代码位置

| 内容 | 文件 |
| --- | --- |
| 授权链接、应用令牌缓存、成员核验 | [client.py](src/wecom_login/client.py) |
| FastAPI 入口、回调和手机自动授权 | [router.py](src/wecom_login/router.py) |
| 一次性登录状态和共享存储接口 | [state.py](src/wecom_login/state.py) |
| 可运行的应用和账号绑定示例 | [app.py](examples/app.py) · [accounts.py](examples/accounts.py) |
| 配置模板和虚构成员 | [.env.example](.env.example) · [bindings.example.json](examples/bindings.example.json) |
| 自动化测试 | [tests](tests) |

仓库只提供示例值。真实密钥、人员名单、会话、回调完整地址和接口原文应留在受控环境，避免写入 Git、工单或聊天记录。
