"""디트릭스 구조 조사용 (한 번만 실행).

PC에서 디트릭스 페이지를 받아 vault의 data/showtimes/_probe/ 에 저장한다.
Obsidian Git이 올리면 Claude가 읽고 실제 수집기를 만든다. 조사가 끝나면 이 파일과 _probe 폴더는 지운다.
추가 설치 없이 Python 기본 기능만 쓴다.
"""
import re
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

VAULT = Path(__file__).resolve().parent.parent
OUT = VAULT / "data" / "showtimes" / "_probe"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

PAGES = {
    "robots.txt": "https://www.dtryx.com/robots.txt",
    "laika_cinema_main.html": "https://www.dtryx.com/cinema/main.do?cgid=FE8EF4D2-F22D-4802-A39A-D58F23A29C1E&BrandCd=spacedog&CinemaCd=000072",
    "sfc_booking_index.html": "https://www.dtryx.com/booking/index.do?CompanyGuID=E2AFD380-1E53-4DC4-919C-16A72BB33ECC&CinemaCd=000160&EngVerYn=N",
    "sfc_booking_list.html": "https://www.dtryx.com/booking/list.do?CompanyGuID=E2AFD380-1E53-4DC4-919C-16A72BB33ECC&CinemaCd=000160&EngVerYn=N",
}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    log = []
    scripts = set()
    for name, url in PAGES.items():
        try:
            text = get(url)
            (OUT / name).write_text(text[:300000], encoding="utf-8")
            log.append(f"OK   {name} ({len(text)} chars)")
            for src in re.findall(r'<script[^>]+src="([^"]+)"', text):
                full = urljoin(url, src)
                if "dtryx" in full and not re.search(r"jquery|swiper|gsap|bootstrap", full, re.I):
                    scripts.add(full)
        except Exception as e:
            log.append(f"FAIL {name}: {e}")
    for i, url in enumerate(sorted(scripts)[:15]):
        try:
            text = get(url)
            (OUT / f"js_{i:02d}.js").write_text(f"// {url}\n" + text[:300000], encoding="utf-8")
            log.append(f"OK   js_{i:02d}.js {url}")
        except Exception as e:
            log.append(f"FAIL js {url}: {e}")
    (OUT / "_log.txt").write_text("\n".join(log), encoding="utf-8")
    print("\n".join(log))
    print("\n완료. Obsidian Git이 올릴 때까지 기다리거나, Obsidian에서 커밋/푸시를 직접 실행하세요.")


if __name__ == "__main__":
    main()
