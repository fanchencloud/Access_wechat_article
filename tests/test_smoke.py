"""测试基建冒烟：验证 pytest 配置与现有纯函数可被导入测试。"""

from src.modules.request.chrome_headers import build_chrome_document_headers


def test_chrome_headers_ua():
    headers = build_chrome_document_headers()
    assert "MicroMessenger" not in headers["User-Agent"]