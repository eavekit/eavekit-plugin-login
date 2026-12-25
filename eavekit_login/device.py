"""把浏览器自报的一长串标识缩成“Android 手机，Chrome”。原文不存。"""

SYSTEMS = [("iPhone", "iPhone"), ("iPad", "iPad"), ("HarmonyOS", "鸿蒙设备"),
           ("Android", "Android 设备"), ("Windows", "Windows 电脑"), ("Macintosh", "Mac"), ("Linux", "Linux 电脑")]
BROWSERS = [("MicroMessenger", "微信"), ("Edg", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")]


def device_name(agent: str) -> str:
    parts = [next((name for mark, name in known if mark in agent), "") for known in (SYSTEMS, BROWSERS)]
    return "，".join(p for p in parts if p) or "未知设备"
