"""Launch the grassroots edition using its own server and storage."""
from pathlib import Path
import hashlib
import json
import os
import sys
import winreg

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "_tool" / "pdfblocks"
sys.path.insert(0, str(CORE))

# 11 台电脑互不联网，也不用人工编号。
# 每发一次 AI 请求就换下一把钥匙。本机同时最多 2 个请求，这两个会落到不同的钥匙上。
# 每台电脑用系统里原有的机器标识决定从第几把开始，避免 11 台在同一秒都从第 1 把起步。
KEY_FILE = ROOT / "钥匙.txt"
KEY_COUNT = 3
LOCAL_CONCURRENCY = 2
TOKEN_PLAN_ENV = "ALIYUN_TOKEN_PLAN_API_KEY"


def load_keys(path=None):
    """读取钥匙文件。空行和以 # 开头的说明行不算钥匙。"""
    path = KEY_FILE if path is None else Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    text = None
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return []
    keys = []
    for line in text.splitlines():
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        parts = item.split()
        if len(parts) == 2:
            keys.append((normalize_url(parts[0]), parts[1]))
        else:
            keys.append(("", item))
    return keys


def normalize_url(url):
    """百炼给的地址有的只到 /v1，调用时要补上 /chat/completions。"""
    url = url.strip().rstrip("/")
    if url and not url.endswith("/chat/completions"):
        url += "/chat/completions"
    return url


def machine_offset(key_count=KEY_COUNT):
    """用 Windows 自己的机器标识决定从第几把钥匙开始，不需要用户输入。"""
    # 只有模拟多台电脑的脚本会设置这项。平时双击启动不会设置，仍用本机标识。
    forced = os.environ.get("VETO_MACHINE_ID", "").strip()
    if forced:
        identity = forced
    else:
        identity = ""
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as reg:
                identity, _kind = winreg.QueryValueEx(reg, "MachineGuid")
        except OSError:
            identity = ""
        identity = str(identity or os.environ.get("COMPUTERNAME") or "local").strip()
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return int(digest, 16) % key_count


def keys_problem(keys):
    """钥匙不足、重复或格式不对时，返回给操作员看的一句说明。"""
    if len(keys) < KEY_COUNT:
        return "现在只读到 %d 把，需要 3 把。" % len(keys)
    chosen = keys[:KEY_COUNT]
    if len({key for _url, key in chosen}) < KEY_COUNT:
        return "三行钥匙不能相同，请换成三把不同的钥匙。"
    for number, (url, key) in enumerate(chosen, 1):
        if not key.startswith("sk-"):
            return "第 %d 把钥匙格式不对。每行写「接口地址 空格 密钥」。" % number
        if not url.startswith("https://"):
            return "第 %d 把缺少接口地址，或地址不是 https 开头。每行写「接口地址 空格 密钥」。" % number
    return None


def configure_local_ai():
    """把三把钥匙交给复核程序轮流使用，并限制本机同时最多 2 个 AI 请求。"""
    keys = load_keys()
    problem = keys_problem(keys)
    if problem:
        print("钥匙还没放好，系统先不启动。")
        print("请用记事本打开和启动文件放在一起的「钥匙.txt」。")
        print("写满三行，每行「接口地址 空格 密钥」，保存后重新双击启动。")
        print(problem)
        raise SystemExit(1)
    chosen = keys[:KEY_COUNT]
    offset = machine_offset(len(chosen))
    # 复核程序每次请求读取这份名单，按顺序换钥匙。这里不打印密钥。
    os.environ["VETO_AI_POOL"] = json.dumps(
        [{"url": url, "key": key} for url, key in chosen], ensure_ascii=True)
    os.environ["VETO_AI_POOL_OFFSET"] = str(offset)
    os.environ["VETO_AI_LOCAL_CONCURRENCY"] = str(LOCAL_CONCURRENCY)
    os.environ[TOKEN_PLAN_ENV] = chosen[0][1]
    print("三把密钥会轮流使用，本机从第 %d 把开始。" % (offset + 1))
    print("不需要填写电脑编号。本机同时最多 %d 个请求。" % LOCAL_CONCURRENCY)
    return offset


if __name__ == "__main__":
    configure_local_ai()
    import server

    raise SystemExit(server.main(sys.argv[1:] or ["--host", "127.0.0.1", "--port", "8785", "--open"]))
