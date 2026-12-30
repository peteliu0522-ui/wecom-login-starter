"""单进程参考应用。只使用真实的企业微信登录接口，没有调试登录入口。"""

import os
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from wecom_login import Settings, WeComLogin, mobile_wecom

from .accounts import SESSION_COOKIE, Accounts

HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
}


def page(body: str):
    return HTMLResponse(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>企业微信登录示例</title><main><h1>企业微信登录示例</h1>" + body + "</main></html>",
        headers=HEADERS,
    )


def create_app() -> FastAPI:
    settings = Settings.from_env()
    path = Path(os.getenv("WECOM_BINDINGS_FILE", ""))
    if not path.is_absolute():
        raise ValueError("请用 WECOM_BINDINGS_FILE 指定绑定文件的绝对路径")
    accounts = Accounts(path, settings)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    login = WeComLogin(settings, on_login=accounts.on_login)
    app.include_router(login.router)
    host = urlsplit(settings.origin).netloc

    @app.middleware("http")
    async def check_origin(request: Request, call_next):
        if request.url.scheme != "https" or request.headers.getlist("host") != [host]:
            return Response(status_code=404)
        return await call_next(request)

    @app.get("/")
    def home(request: Request):
        account = accounts.current(request)
        if account:
            return page(
                f"<p>登录成功，当前应用账号为 <strong>{escape(account)}</strong>。</p>"
                '<form action="/logout" method="post"><button>退出登录</button></form>'
            )
        auto = login.mobile_entry(request)
        if auto:
            return auto
        message = ""
        if request.query_params.get("wecom") == "failed":
            message = (
                '<p role="alert">登录未完成，请重试或联系管理员核对应用可见范围和账号绑定。</p>'
            )
        if mobile_wecom(request):
            return page(message + '<p><a href="/auth/wecom/workbench">使用企业微信登录</a></p>')
        return page(
            message + '<p><a href="/auth/wecom/desktop">企业微信扫码登录</a></p>'
            "<p>手机用户请从企业微信工作台打开本应用。</p>"
        )

    @app.post("/logout")
    def logout(request: Request):
        if request.headers.getlist("origin") != [settings.origin]:
            raise HTTPException(status_code=403)
        accounts.logout(request)
        response = RedirectResponse("/?login=manual", status_code=303, headers=HEADERS)
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    return app
