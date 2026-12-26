"""发出去的题。封好交给浏览器带回来，这里只记用过的，所以再多人要题也挤不掉别人的。重启就全部作废。"""
import json
import time
from collections import OrderedDict
from threading import Lock

from cryptography.fernet import Fernet, InvalidToken


class Asked:
    """窗闩的 Keep：put 存一道题，take 取回来，只能成功一次。"""

    def __init__(self, seconds: int = 300, clock=time.time):
        self.seconds, self.clock = seconds, clock
        self._box, self._lock = Fernet(Fernet.generate_key()), Lock()
        self._used: OrderedDict[str, float] = OrderedDict()  # 随机数和记下的时刻

    def put(self, value: tuple[str, str, bytes]) -> str:
        purpose, bind, challenge = value
        return self._box.encrypt_at_time(json.dumps([purpose, bind, challenge.hex()]).encode(), int(self.clock())).decode()

    def take(self, key: str) -> tuple[str, str, bytes] | None:
        now = self.clock()
        try:
            purpose, bind, challenge = json.loads(self._box.decrypt_at_time(key.encode(), self.seconds, int(now)))
        except (InvalidToken, ValueError):  # 过期、改过、不是这里发的
            return None
        with self._lock:
            while self._used and next(iter(self._used.values())) < now - 2 * self.seconds:  # 早就过期的不用再记
                self._used.popitem(last=False)
            if challenge in self._used:  # 认随机数，不认编号：同一个编号能有几种写法
                return None
            self._used[challenge] = now
        return purpose, bind, bytes.fromhex(challenge)
