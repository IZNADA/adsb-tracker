"""Qt 기반 비동기 HTTP. 외부 라이브러리 없이 윈도우, 맥, 리눅스에서 똑같이 동작."""
from PySide6.QtCore import QObject, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

APP_NAME = "ADSBTracker"
APP_VERSION = "1.0"
USER_AGENT = f"{APP_NAME}/{APP_VERSION}"


class Net(QObject):
    _inst = None

    @classmethod
    def instance(cls) -> "Net":
        if cls._inst is None:
            cls._inst = Net()
        return cls._inst

    def __init__(self):
        super().__init__()
        self.nam = QNetworkAccessManager(self)
        self._replies = set()
        self._closed = False

    def shutdown(self):
        """끝낼 때 진행 중인 요청을 끊고 연결을 닫음.
        안 하면 앱 창이 닫힌 뒤에도 열린 연결 때문에 프로세스가 안 끝나고 남을 수 있음 (윈도우)."""
        self._closed = True
        for r in list(self._replies):
            try:
                r.finished.disconnect()
            except (RuntimeError, TypeError):
                pass
            r.abort()
        self._replies.clear()
        self.nam.clearConnectionCache()

    def get(self, url: str, on_done, headers: dict | None = None, timeout_ms: int = 15000,
            user_agent: str | None = None, with_headers: bool = False, post: bytes | None = None):
        """on_done(status:int, data:bytes, error:str|None)
        with_headers=True 이면 on_done(status, data, error, 응답헤더 dict(소문자 키))
        post 를 주면 POST (폼 데이터)"""
        req = QNetworkRequest(QUrl(url))
        req.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, user_agent or USER_AGENT)
        req.setTransferTimeout(timeout_ms)
        for k, v in (headers or {}).items():
            req.setRawHeader(k.encode(), v.encode())
        if post is not None:
            req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/x-www-form-urlencoded")
            reply = self.nam.post(req, post)
        else:
            reply = self.nam.get(req)
        self._replies.add(reply)

        def finished():
            self._replies.discard(reply)
            if self._closed:
                reply.deleteLater()
                return
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
            data = bytes(reply.readAll().data())
            err = None
            if reply.error() != QNetworkReply.NetworkError.NoError:
                err = reply.errorString()
            hdrs = None
            if with_headers:
                hdrs = {bytes(k).decode("latin-1").lower(): bytes(v).decode("latin-1")
                        for k, v in reply.rawHeaderPairs()}
            reply.deleteLater()
            try:
                if with_headers:
                    on_done(int(status), data, err, hdrs)
                else:
                    on_done(int(status), data, err)
            except Exception as e:  # 콜백 오류로 앱이 죽지 않게
                print("net callback error:", e)

        reply.finished.connect(finished)
        return reply
