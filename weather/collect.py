"""기상청 단기예보를 받아 weather.json 한 파일로 정리한다. 인증키는 환경변수로만 받고 화면에 찍지 않는다."""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
API = os.environ.get("KMA_API", "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst")
HERE = os.path.dirname(os.path.abspath(__file__))
KEY = urllib.parse.unquote(os.environ.get("DATA_GO_KR_KEY", "").strip())


class Stop(Exception):
    """다시 시도해도 소용없는 오류"""


def say(msg):
    print(msg, flush=True)
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(msg + "\n\n")


def bases(now):
    """가장 최근 발표부터 세 개. 발표 뒤 10분은 지나야 자료가 나온다."""
    t = (now - timedelta(minutes=11)).replace(minute=0, second=0, microsecond=0)
    out = []
    while len(out) < 3:
        if t.hour % 3 == 2:
            out.append(t)
        t -= timedelta(hours=1)
    return out


def page(base, x, y, no):
    q = urllib.parse.urlencode(dict(serviceKey=KEY, pageNo=no, numOfRows=1000, dataType="JSON",
                                    base_date=base.strftime("%Y%m%d"), base_time=base.strftime("%H%M"), nx=x, ny=y))
    why = ""
    for n in range(4):
        if n:
            time.sleep(2 ** n)
        try:
            with urllib.request.urlopen(f"{API}?{q}", timeout=25) as r:
                body = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code in (401, 403):
                raise Stop(f"인증키가 거절됐습니다(응답 {e.code}). 키를 잘못 넣었거나, 활용신청 직후라 아직 켜지지 않았을 수 있습니다.")
            why = f"응답 {e.code}"
        except Exception as e:
            why = type(e).__name__
            continue
        if "SERVICE_KEY" in body or "SERVICE KEY" in body or "Unauthorized" in body:
            raise Stop("인증키가 거절됐습니다. 키를 잘못 넣었거나, 활용신청 직후라 아직 켜지지 않았을 수 있습니다.")
        if "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS" in body:
            raise Stop("하루 호출 한도를 넘었습니다.")
        try:
            r = json.loads(body)["response"]
            code = r["header"]["resultCode"]
        except Exception:
            why = why or "읽을 수 없는 응답"
            continue
        if code == "00":
            return r["body"]
        if code == "03":
            return None
        why = f"결과코드 {code}"
    raise RuntimeError(why)


def point(base, x, y):
    b = page(base, x, y, 1)
    if b is None:
        return None
    items = b["items"]["item"]
    for no in range(2, (int(b["totalCount"]) - 1) // 1000 + 2):
        more = page(base, x, y, no)
        if more:
            items += more["items"]["item"]
    out = {}
    for i in items:
        out.setdefault(i["fcstDate"] + i["fcstTime"][:2], {})[i["category"]] = str(i["fcstValue"]).strip()
    return out


def num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if abs(v) >= 900 else v


def main():
    if not KEY:
        say("아직 인증키가 없습니다. 저장소 비밀 보관함에 DATA_GO_KR_KEY를 넣은 뒤 다시 실행하세요.")
        return 0
    now = datetime.now(KST)
    pts = json.load(open(os.path.join(HERE, "points.json"), encoding="utf-8"))
    grid = sorted({(p["x"], p["y"]) for p in pts})
    try:
        for base in bases(now):
            first = point(base, *grid[0])
            if first:
                break
        else:
            say("최근 발표 세 번의 자료가 모두 비어 있습니다.")
            return 1

        def job(g):
            try:
                return g, (first if g == grid[0] else point(base, *g))
            except RuntimeError as e:
                return g, str(e)

        with ThreadPoolExecutor(6) as ex:
            got = dict(ex.map(job, grid))
    except (Stop, RuntimeError) as e:
        say(str(e))
        return 1
    bad = [g for g, v in got.items() if not isinstance(v, dict)]
    if len(bad) > len(grid) * 0.1:
        say(f"{len(grid)}곳 중 {len(bad)}곳을 받지 못해 이번 자료는 올리지 않습니다. 예: {got[bad[0]]}")
        return 1

    today = now.strftime("%Y%m%d")
    try:
        old = json.load(open(os.environ["OLD"], encoding="utf-8"))
    except Exception:
        old = {"h": [], "r": {}}
    new = sorted({k for v in got.values() if isinstance(v, dict) for k in v})
    keep = [k for k in old["h"] if k[:8] == today and k < new[0]]   # 오늘 이미 지난 시각은 앞선 발표를 이어 쓴다
    hours = keep + new
    pos = {k: i for i, k in enumerate(old["h"])}
    # 3시간 간격으로 오는 마지막 날은 강수량·적설·풍속이 값이 아니라 단계 번호다
    step3 = {k for a, k in zip(new, new[1:])
             if datetime.strptime(k, "%Y%m%d%H") - datetime.strptime(a, "%Y%m%d%H") > timedelta(hours=1)}
    if step3:
        step3 |= {k for k in new if k >= min(step3) or k[:8] == min(step3)[:8]}

    res = {}
    for p in pts:
        g, o = got[(p["x"], p["y"])], old["r"].get(p["id"])
        if not isinstance(g, dict):
            continue
        c = {k: [] for k in "tspoew"}
        rain, snow, day = {}, {}, {}
        for i, h in enumerate(hours):
            if i < len(keep):
                j = pos[h]
                for k in "toew":
                    c[k].append(o[k][j] if o else None)
                for k in "sp":
                    c[k].append(o[k][j] if o else "-")
                for a, b in ((rain, "r"), (snow, "n")):
                    if o and str(j) in o[b]:
                        a[str(i)] = o[b][str(j)]
                continue
            v = g.get(h, {})
            t = num(v.get("TMP"))
            c["t"].append(None if t is None else round(t))
            c["s"].append(v.get("SKY", "-")[:1])
            c["p"].append(v.get("PTY", "-")[:1])
            for k, n in (("o", "POP"), ("e", "REH")):
                x = num(v.get(n))
                c[k].append(None if x is None else round(x))
            coarse = h in step3
            w = num(v.get("WSD"))
            c["w"].append(None if w is None else (-int(w) if coarse else round(w, 1)))   # 음수는 바람 단계 1~3
            for a, n, words in ((rain, "PCP", ("약한 비", "보통 비", "강한 비")), (snow, "SNO", ("보통 눈", "많은 눈"))):
                x = v.get(n, "")
                if not x or x[-2:] == "없음" or x in ("0", "0.0", "-"):
                    continue
                if coarse:
                    x = words[int(x) - 1] if x.isdigit() and 0 < int(x) <= len(words) else ""
                elif num(x) is not None:
                    x += "mm" if n == "PCP" else "cm"
                if x:
                    a[str(i)] = x
            for n, z in (("TMN", 0), ("TMX", 1)):
                x = num(v.get(n))
                if x is not None:
                    day.setdefault(h[:8], [None, None])[z] = round(x)
        if o and today in o["d"]:
            d = day.setdefault(today, [None, None])
            day[today] = [a if a is not None else b for a, b in zip(d, o["d"][today])]
        c["s"], c["p"] = "".join(c["s"]), "".join(c["p"])
        res[p["id"]] = {**c, "r": rain, "n": snow, "d": day}
    out = {"base": base.strftime("%Y%m%d%H"), "made": now.isoformat(timespec="minutes"), "h": hours, "r": res}
    os.makedirs(os.environ.get("OUT", "out"), exist_ok=True)
    with open(os.path.join(os.environ.get("OUT", "out"), "weather.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    say(f"{base:%m월 %d일 %H시} 발표 예보를 {len(res)}개 시군구에 채웠습니다. 받지 못한 지점 {len(bad)}곳.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
