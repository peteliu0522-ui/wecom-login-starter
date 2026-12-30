# 开发接入指南

## 在 FastAPI 中复用

将仓库检出到本地。使用业务系统的 Python 环境执行 `python -m pip install /path/to/wecom-login-starter`。业务项目只需安装主包。在本仓库内运行完整示例时另装 `.[example]`，离线演练和测试需要 `.[dev]`。

配置[四个登录环境变量](setup.md)。以下代码示意如何接入已有系统。`accounts` 和 `sessions` 由业务系统提供，接口名称可按项目调整。完整的可运行实现见 [examples/app.py](../examples/app.py) 和 [examples/accounts.py](../examples/accounts.py)。

```python
from fastapi import FastAPI, Request, Response
from wecom_login import Member, Settings, WeComLogin

app = FastAPI(redirect_slashes=False)


def on_login(member: Member, request: Request, response: Response) -> bool:
    with accounts.transaction():
        account = accounts.find_unique(
            corp_id=member.corp_id,
            agent_id=member.agent_id,
            user_id=member.user_id,
        )
        if not account or not account.active or not account.can_use_app:
            return False
        sessions.rotate(account, request, response)
    return True


login = WeComLogin(Settings.from_env(), on_login=on_login, landing="/")
app.include_router(login.router)
```

- `on_login` 是同步函数。先按企业、应用和 UserID 精确查找已批准的唯一绑定，再核对本地账号、角色和访问条件。用新会话替换旧会话，将本地 Cookie 写入给定的 `response`。只有显式返回 `True` 才发送成功响应。
- 回调失败时框架丢弃成功响应，返回 `/?wecom=failed`。数据库操作和其他副作用需由宿主在事务内控制。前端统一提示重试或联系管理员。
- `landing` 可以改成本站固定路径，如 `/login`。登录成功和失败都回到该路径，失败时追加 `?wecom=failed`。若需回到业务详情页，可在服务端记录并校验目标资源 ID，登录后重新检查该资源权限。不要直接采用请求中的跳转 URL。
- 在首页先验证现有会话。仅在未登录时调用 `auto = login.mobile_entry(request)`。如果 `auto is not None`，直接返回该响应。其余情况下保留现有登录页，按下表提供按钮。退出后回到 `/?login=manual` 可避免立即自动授权。
- 每个应用实例配置一个自建应用。建议按应用区分域名，独立使用账号绑定、会话、密钥和访问策略。无需复制参考应用的 JSON 文件或会话实现。

## 入口与回调

| 本站路径 | 作用 |
| --- | --- |
| `GET /auth/wecom/desktop` | 电脑端跳转至企业微信 Web 登录页 |
| `GET /auth/wecom/workbench` | 手机企业微信内发起网页授权 |
| `GET /auth/wecom/desktop/callback` | 接收电脑端 `code` 和 `state` |
| `GET /auth/wecom/workbench/callback` | 接收手机端 `code` 和 `state` |

四个路径按域名根目录挂载。反向代理须保留路径和查询参数。框架只通过固定 HTTPS 来源构造回调地址。客户端类型仅用来选择入口，不能证明用户身份。

## 其他技术栈的接入顺序

1. **发起授权。** 由服务端生成 48 位随机十六进制 `state` 和独立的浏览器随机凭据。将 `state`、来源域名、企业、应用、入口、凭据和到期时间关联保存。浏览器凭据放入 `__Host-` Cookie，设置 `Secure`、`HttpOnly`、`SameSite=Lax`、`Path=/`，省略 Domain。有效期五分钟。
2. **选择入口。** 两条授权链接都携带 `appid=CorpID`、`agentid=AgentID`、对应的 `redirect_uri` 和 `state`。将回调地址作为参数编码一次，不携带应用密钥。电脑使用[企业微信 Web 登录](https://developer.work.weixin.qq.com/document/path/98152)，手机使用[网页授权](https://developer.work.weixin.qq.com/document/path/91022)。
3. **验证回调。** 确认 HTTPS、固定域名、入口、浏览器凭据和状态一致。在一次原子操作中校验时效并消费登录状态。拒绝重复参数、取消授权、空码或超过 512 字节的授权码。避免在回调页面加载第三方脚本，处理后立即返回不含授权参数的本站地址。
4. **换取身份。** 服务端按应用缓存 [access_token](https://developer.work.weixin.qq.com/document/path/91039)，用授权码获取[电脑端登录身份](https://developer.work.weixin.qq.com/document/path/98176)或[手机端访问身份](https://developer.work.weixin.qq.com/document/path/91023)。拒绝外部联系人、只有 OpenID 的身份和跨企业标识。
5. **读取成员。** 使用同一应用的令牌调用[读取成员](https://developer.work.weixin.qq.com/document/path/90196)，核对 UserID 一致、`status=1`，若提供 `enable` 则须为 `1`。只取得 UserID 仍不足以确认应用可见范围。读取失败或响应异常时停止。
6. **建立本地会话。** 校验本应用的绑定、角色和账号状态。账户停用时应同时撤销相关会话。退出使用带防跨站请求校验的 POST，并在服务端撤销会话。

| 服务 | HTTPS 地址 | 关键参数 |
| --- | --- | --- |
| 电脑扫码 | `https://login.work.weixin.qq.com/wwlogin/sso/login` | `login_type=CorpApp` 加通用授权参数 |
| 手机网页授权 | `https://open.weixin.qq.com/connect/oauth2/authorize` | `response_type=code`、`scope=snsapi_base` 加通用授权参数，链接末尾保留 `#wechat_redirect` |
| 获取应用令牌 | `https://qyapi.weixin.qq.com/cgi-bin/gettoken` | `corpid`、`corpsecret` |
| 获取成员身份 | `https://qyapi.weixin.qq.com/cgi-bin/auth/getuserinfo` | `access_token`、`code` |
| 读取成员 | `https://qyapi.weixin.qq.com/cgi-bin/user/get` | `access_token`、`userid` |

以上均为 GET。后面三个接口只允许服务端调用，使用正常的 TLS 证书校验，不跟随重定向。令牌按上游有效期提前刷新。框架仅在收到明确的令牌无效或过期错误码 `40014`、`42001` 时重试一次。超时、授权码失效或成员拒绝时重新发起登录。

## 部署范围

默认 `MemoryStates` 为每个实例保留最多 1,024 条待登录状态。示例应用最多保留 1,024 个会话，每个会话有效期 30 分钟。达到容量上限时淘汰最早记录。进程重启后需要重新登录，同一浏览器同一入口多次发起时应使用最近一次登录。

多进程或多实例部署前，请用共享存储实现 [StateStore](../src/wecom_login/state.py)，通过 `WeComLogin(..., states=store)` 注入。`save` 设置五分钟有效期，`consume` 应在同一个事务或原子操作中比较作用域和浏览器凭据、检查是否过期并删除匹配记录。业务会话也要跨实例可用。高并发部署还需协调同一应用的令牌缓存和刷新，并在网关按来源限制登录发起频率。

安全设计可参考 [RFC 9700 的 OAuth 回调保护](https://www.rfc-editor.org/rfc/rfc9700.html#section-2.1)、[OWASP 会话管理指南](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)和[日志脱敏建议](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html#data-to-exclude)。
