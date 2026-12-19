"""Check stable OpenWrt patch releases and pin the official ImageBuilder."""
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

PINS = Path("profiles/versions.env")
IMAGE = "openwrt/imagebuilder@sha256:"


def version(value):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError(f"非正式版本 {value!r}")
    return tuple(map(int, value.split(".")))


def validate(data, old=None):
    if not isinstance(data, dict) or set(data) != {"OPENWRT_VERSION", "IMAGEBUILDER_IMAGE"}:
        raise ValueError("OpenWrt 版本记录字段不匹配")
    current = version(data["OPENWRT_VERSION"])
    image = data["IMAGEBUILDER_IMAGE"]
    if not re.fullmatch(re.escape(IMAGE) + "[a-f0-9]{64}", image):
        raise ValueError("ImageBuilder 摘要缺失或无效")
    if old is not None:
        previous = version(old["OPENWRT_VERSION"])
        if current[:2] != previous[:2]:
            raise ValueError("禁止自动切换 OpenWrt 系列")
        if current < previous:
            raise ValueError("禁止自动降级 OpenWrt")
        if current == previous and image != old["IMAGEBUILDER_IMAGE"]:
            raise ValueError("ImageBuilder 同版本摘要发生变化")
    return data


def read():
    return validate(dict(line.split("=", 1) for line in PINS.read_text().splitlines()))


class HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise ValueError("禁止重定向到非 HTTPS 地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def api(url, optional=False):
    request = Request(url, headers={"User-Agent": "openwrt-imagebuilder"})
    opener = build_opener(HTTPSRedirect)
    for attempt in range(4):
        try:
            deadline = time.monotonic() + 180
            with opener.open(request, timeout=15) as response:
                if response.status != 200:
                    raise ValueError(f"{url} HTTP {response.status}")
                body = bytearray()
                while chunk := response.read1(1024 * 1024):
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"下载超时 {url}")
                    body.extend(chunk)
                if response.length:
                    raise ConnectionError(f"下载不完整 {url}")
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError(f"无效响应 {url}")
                return data
        except HTTPError as error:
            error.close()
            if error.code == 404:
                if optional:
                    return None
                raise ValueError(f"未找到 {url}") from error
            if error.code not in (408, 429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (URLError, TimeoutError, ConnectionError, HTTPException):
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)


def resolve(old):
    ow = old["OPENWRT_VERSION"]
    releases = api("https://downloads.openwrt.org/.versions.json")
    latest = releases["stable_version"]
    if version(latest)[:2] > version(ow)[:2]:
        print(f"OpenWrt {latest} 已发布，继续使用 {ow.rsplit('.', 1)[0]}.x")
        latest = max((v for v in releases["versions_list"]
                      if re.fullmatch(r"\d+\.\d+\.\d+", v) and version(v)[:2] == version(ow)[:2]),
                     key=version)
    if version(latest) < version(ow):
        raise ValueError("OpenWrt 版本倒退")
    tags = "https://hub.docker.com/v2/repositories/openwrt/imagebuilder/tags/x86-64-"
    tag = api(tags + latest, optional=latest != ow)
    if tag is None:
        print(f"ImageBuilder {latest} 尚未发布，复核 {ow}")
        latest = ow
        tag = api(tags + ow)
    image = "openwrt/imagebuilder@" + tag["digest"]
    return validate({"OPENWRT_VERSION": latest, "IMAGEBUILDER_IMAGE": image}, old)


def write(data):
    tmp = PINS.with_suffix(".tmp")
    tmp.write_text("".join(f"{key}={value}\n" for key, value in data.items()))
    tmp.replace(PINS)


def update():
    old = read()
    new = resolve(old)
    print(f"OpenWrt  {old['OPENWRT_VERSION']} → {new['OPENWRT_VERSION']}")
    if old != new:
        write(new)


if __name__ == "__main__":
    if sys.argv[1:] != ["update"]:
        sys.exit("usage: python3 scripts/versions.py update")
    update()
