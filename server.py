# -*- coding: utf-8 -*-
import json
import re
import urllib.request
import urllib.error
from urllib.parse import unquote
from datetime import datetime
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "purchase.log"
PUBLIC_DIR = BASE_DIR / "public"


def load_config():
    if not CONFIG_PATH.exists():
        example = BASE_DIR / "config.example.json"
        if example.exists():
            CONFIG_PATH.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            CONFIG_PATH.write_text(
                json.dumps(
                    {
                        "baseUrl": "https://www.hnlsxxkj.com",
                        "skuId": 1074,
                        "cookie": "",
                        "xsrfToken": "",
                        "presetQQ": ["869760112", "3324544625", "2325086810"],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(updates: dict):
    cfg = load_config()
    allowed = {"cookie", "xsrfToken", "skuId", "baseUrl", "presetQQ"}
    for key, value in updates.items():
        if key in allowed and value is not None:
            cfg[key] = value
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def mask_secret(text: str, show=8):
    if not text or len(text) <= show * 2:
        return "（未设置）" if not text else "***"
    return f"{text[:show]}...{text[-show:]}"


def build_payment_url(config, order_number: str) -> str:
    return f"{config['baseUrl']}/orders/{order_number}/NiupayPay?type=create"


def parse_xsrf_from_cookie(cookie: str):
    m = re.search(r"XSRF-TOKEN=([^;]+)", cookie)
    if not m:
        return None
    return unquote(m.group(1).strip())


def write_log(message: str):
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n"
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line)
    print(message)


def build_headers(config, with_json=False):
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Connection": "keep-alive",
        "Cookie": config["cookie"],
        "X-XSRF-TOKEN": config["xsrfToken"],
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
        ),
        "Origin": config["baseUrl"],
        "Referer": f"{config['baseUrl']}/products/197",
    }
    if with_json:
        headers["Content-Type"] = "application/json"
    return headers


def http_request(url, method="GET", headers=None, body=None):
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, {"raw": text}
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, {"raw": text, "error": str(e)}


def create_single_order(config, qq: str, logs: list, index: int, total: int):
    def add_log(msg):
        write_log(msg)
        logs.append({"time": datetime.now().isoformat(), "message": msg})

    add_log(f"正在创建第 {index}/{total} 个订单…")

    status, _ = http_request(
        f"{config['baseUrl']}/carts/mini",
        "GET",
        build_headers(config),
    )
    add_log(f"第 {index} 个：GET /carts/mini 完成，HTTP {status}")

    status, cart_data = http_request(
        f"{config['baseUrl']}/carts",
        "POST",
        build_headers(config, True),
        {"sku_id": config["skuId"], "quantity": 1, "buy_now": True},
    )

    if cart_data.get("status") != "success":
        msg = f"第 {index} 个订单加购失败: {json.dumps(cart_data, ensure_ascii=False)}"
        add_log(msg)
        return None, msg

    add_log(f"第 {index} 个：加入购物车成功")

    status, confirm_data = http_request(
        f"{config['baseUrl']}/checkout/confirm",
        "POST",
        build_headers(config, True),
        {"comment": "", "qq": str(qq)},
    )

    order_number = confirm_data.get("number")
    if not order_number:
        msg = f"第 {index} 个订单获取失败: {json.dumps(confirm_data, ensure_ascii=False)}"
        add_log(msg)
        return None, msg

    payment_url = build_payment_url(config, order_number)
    add_log(f"第 {index} 个订单号: {order_number}")
    return {
        "index": index,
        "orderNumber": order_number,
        "paymentUrl": payment_url,
    }, None


def run_purchase(qq: str, quantity: int = 1):
    config = load_config()
    logs = []
    quantity = max(1, min(int(quantity), 20))
    orders = []

    def add_log(msg):
        write_log(msg)
        logs.append({"time": datetime.now().isoformat(), "message": msg})

    add_log(f"开始购买，QQ: {qq}，将生成 {quantity} 个独立订单")

    for i in range(1, quantity + 1):
        order, err = create_single_order(config, qq, logs, i, quantity)
        if err:
            if orders:
                return {
                    "ok": False,
                    "logs": logs,
                    "orders": orders,
                    "message": f"已完成 {len(orders)}/{quantity} 个，后续失败: {err}",
                }
            return {"ok": False, "logs": logs, "message": err, "orders": []}
        orders.append(order)

    add_log(f"全部完成，共 {len(orders)} 个订单")
    return {
        "ok": True,
        "logs": logs,
        "orders": orders,
        "orderNumber": orders[-1]["orderNumber"] if orders else None,
        "paymentUrl": orders[-1]["paymentUrl"] if orders else None,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC_DIR), **kwargs)

    def do_GET(self):
        if self.path == "/api/config":
            cfg = load_config()
            self._json_response({"presetQQ": cfg["presetQQ"], "skuId": cfg["skuId"]})
            return
        if self.path == "/api/settings":
            cfg = load_config()
            self._json_response({
                "baseUrl": cfg.get("baseUrl", ""),
                "skuId": cfg.get("skuId", 1074),
                "cookie": cfg.get("cookie", ""),
                "xsrfToken": cfg.get("xsrfToken", ""),
                "cookiePreview": mask_secret(cfg.get("cookie", "")),
                "xsrfPreview": mask_secret(cfg.get("xsrfToken", "")),
            })
            return
        if self.path == "/api/logs":
            text = LOG_PATH.read_text(encoding="utf-8") if LOG_PATH.exists() else ""
            self._json_response({"logs": text})
            return
        super().do_GET()

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def do_POST(self):
        if self.path == "/api/settings":
            body = self._read_json_body()
            cookie = (body.get("cookie") or "").strip()
            xsrf = (body.get("xsrfToken") or "").strip()
            if not cookie:
                self._json_response({"ok": False, "message": "Cookie 不能为空"}, 400)
                return
            if not xsrf:
                xsrf = parse_xsrf_from_cookie(cookie) or ""
            if not xsrf:
                self._json_response({
                    "ok": False,
                    "message": "未能从 Cookie 解析 XSRF-TOKEN，请手动填写 X-XSRF-TOKEN",
                }, 400)
                return
            try:
                cfg = save_config({"cookie": cookie, "xsrfToken": xsrf})
                write_log("Cookie 配置已更新")
                self._json_response({
                    "ok": True,
                    "message": "配置已保存",
                    "cookiePreview": mask_secret(cfg["cookie"]),
                    "xsrfPreview": mask_secret(cfg["xsrfToken"]),
                })
            except Exception as e:
                self._json_response({"ok": False, "message": str(e)}, 500)
            return

        if self.path == "/api/settings/test":
            body = self._read_json_body()
            cookie = (body.get("cookie") or "").strip()
            xsrf = (body.get("xsrfToken") or "").strip()
            cfg = load_config()
            test_cfg = {
                "baseUrl": cfg.get("baseUrl"),
                "cookie": cookie or cfg.get("cookie", ""),
                "xsrfToken": xsrf or cfg.get("xsrfToken") or parse_xsrf_from_cookie(cookie or ""),
            }
            if not test_cfg["cookie"]:
                self._json_response({"ok": False, "message": "请先填写 Cookie"}, 400)
                return
            if not test_cfg["xsrfToken"]:
                test_cfg["xsrfToken"] = parse_xsrf_from_cookie(test_cfg["cookie"]) or ""
            if not test_cfg["xsrfToken"]:
                self._json_response({"ok": False, "message": "缺少 XSRF Token"}, 400)
                return
            try:
                status, data = http_request(
                    f"{test_cfg['baseUrl']}/carts/mini",
                    "GET",
                    build_headers(test_cfg),
                )
                ok = status == 200
                self._json_response({
                    "ok": ok,
                    "message": "Cookie 有效，接口可访问" if ok else f"请求返回 HTTP {status}",
                    "status": status,
                    "data": data,
                })
            except Exception as e:
                self._json_response({"ok": False, "message": f"测试失败: {e}"}, 500)
            return

        if self.path != "/api/purchase":
            self.send_error(404)
            return
        body = self._read_json_body()
        qq = (body.get("qq") or "").strip()
        quantity = int(body.get("quantity") or 1)
        if not qq:
            self._json_response({"ok": False, "message": "请填写 QQ 号"}, 400)
            return
        try:
            result = run_purchase(qq, quantity)
            code = 200 if result.get("ok") else 200
            self._json_response(result, code)
        except Exception as e:
            write_log(f"请求异常: {e}")
            self._json_response({"ok": False, "message": str(e)}, 500)

    def _json_response(self, data, code=200):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    import os

    port = int(os.environ.get("PORT", "8765"))
    server = HTTPServer(("0.0.0.0", port), Handler)
    print(f"Q币充值网站已启动，端口 {port}")
    server.serve_forever()
