"""把浏览器自报的一长串标识缩成“Android 手机，Chrome”。原文不存。存的是中文，显示时用 shown 换成别的语言。"""

from .text import T

SYSTEMS = [("iPhone", "iPhone"), ("iPad", "iPad"), ("HarmonyOS", T("sys.harmony")),
           ("Android", T("sys.android")), ("Windows", T("sys.windows")), ("Macintosh", "Mac"), ("Linux", T("sys.linux"))]
BROWSERS = [("MicroMessenger", T("wechat")), ("Edg", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")]
UNKNOWN = T("no.name")


def _pair(system: str, browser: str) -> str:
    return T("device", system=system, browser=browser) if system and browser else system or browser or UNKNOWN


def device_name(agent: str) -> str:
    return _pair(*(next((name for mark, name in known if mark in agent), "") for known in (SYSTEMS, BROWSERS)))


_ALL = {str(name): name for name in (_pair(s, b) for s in ("", *(n for _, n in SYSTEMS)) for b in ("", *(n for _, n in BROWSERS)))}


def shown(name: str) -> str:
    """存着的设备名称，能换语言的换上。自己起的名字照原样。"""
    return _ALL.get(name, name)
