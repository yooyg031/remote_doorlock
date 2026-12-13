import asyncio
import logging
import httpx
import pytest
from server.notifier import Notifier

@pytest.mark.parametrize("code,ok", [(200,True),(403,False),(401,False)])
def test_notification(monkeypatch,caplog,code,ok):
    client = httpx.AsyncClient
    calls = []
    def handle(r):
        calls.append(r.method)
        return httpx.Response(code,json={"ok":ok})
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:client(transport=httpx.MockTransport(handle),**kw))
    caplog.set_level(logging.INFO,logger="httpx")
    async def check():
        n = Notifier("TEST_SECRET","123")
        n.start()
        n.push("test")
        for _ in range(25):
            if n.sent+n.failed:
                break
            await asyncio.sleep(.01)
        await n.stop()
        assert (n.sent,n.failed)==(int(ok),int(not ok))
    asyncio.run(check())
    assert calls==["POST"]
    assert "TEST_SECRET" not in caplog.text

def test_door_events_are_distinct_from_unlock():
    from server.app import NOTIFY
    assert NOTIFY["DOOR", "문짝 열림"].startswith("문 열림")
    assert NOTIFY["DOOR", "문짝 닫힘"].startswith("문 닫힘")
    assert "50cm 이내" in NOTIFY["ULTRA", "방문객 접근"]
    assert "잠금 해제" in NOTIFY["KEYPAD", "문 열림"]
    assert "재잠금" in NOTIFY["AUTO", "문 닫힘"]
