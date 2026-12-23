# 사이트 '오류 리포트'로 들어온 신고를 Firestore에서 가져와 리포트/ 노트로 만든다.
# - 비밀 키는 GitHub 비밀값 FIREBASE_SERVICE_ACCOUNT (서비스 계정 JSON 전체)에서만 읽는다.
# - 가져온 신고는 Firestore에서 status를 '가져옴'으로 바꿔 두 번 가져오지 않는다.
# - 노트는 status '접수'로 만든다. 방문자가 쓴 글이라, 주인이 읽고 '새로'로 바꿔야 Claude가 처리한다.
# - 보낸 사람 계정(uid)은 노트에 적지 않는다.
import json, os, re, sys, datetime

CATEGORY = {"상영 정보 오류": "데이터", "영화 정보 오류": "데이터", "페이지 기능 이상": "기능"}
PAGES = {"오늘 극장에서", "개봉 일정", "카드 보관함", "내 Passport", "관람 체크"}
KST = datetime.timezone(datetime.timedelta(hours=9))


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", s or "")
    return re.sub(r"\s+", " ", s).strip()[:40]


def note_text(r, rid, day):
    kind = r.get("kind") or "기타"
    page = r.get("page") or "기타"
    where = [x for x in [
        "페이지: " + page + (" · " + r["part"] if r.get("part") else ""),
        "회차: " + " · ".join(x for x in [r.get("theater"), r.get("film"), r.get("date"), r.get("time")] if x) if (r.get("theater") or r.get("film")) else "",
        "기기: " + r["device"] if r.get("device") else "",
        "주소: " + r["url"] if r.get("url") else "",
    ] if x]
    body = (r.get("text") or "").strip().replace("\r", "")
    fm = {
        "type": "report", "source": "사이트", "report_id": rid,
        "category": CATEGORY.get(kind, ""), "page": page if page in PAGES else "기타",
        "urgency": "보통", "status": "접수", "reported": day, "fixed": "",
    }
    head = "---\n" + "".join(f"{k}: {json.dumps(v, ensure_ascii=False) if v else ''}\n" for k, v in fm.items()) + "---\n"
    return (head +
            "\n> [!note] 사이트 방문자가 보낸 신고입니다. 읽어 보고 고칠 만하면 status를 `새로`로, 아니면 `보류`로 바꿔 주세요.\n\n"
            "## 무슨 일이 있었나요\n" +
            ("종류: " + kind + (" · " + r["field"] if r.get("field") else "") + "\n\n") +
            "```text\n" + body.replace("```", "'''") + "\n```\n\n"
            "## 어디서\n" + "\n".join("- " + x for x in where) + "\n\n"
            "## 원래 기대한 모습\n\n\n## 스크린샷\n\n\n---\n## Claude 답변\n(Claude가 고친 뒤 여기에 씁니다)\n- 원인:\n- 고친 내용:\n- 확인 방법:\n")


def main(vault):
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not raw:
        print("FIREBASE_SERVICE_ACCOUNT 비밀값이 없어 건너뜀"); return
    import firebase_admin
    from firebase_admin import credentials, firestore
    firebase_admin.initialize_app(credentials.Certificate(json.loads(raw)))
    db = firestore.client()
    folder = os.path.join(vault, "리포트")
    os.makedirs(folder, exist_ok=True)
    have = set()
    for f in os.listdir(folder):
        if f.endswith(".md"):
            m = re.search(r"^report_id:\s*\"?([A-Za-z0-9]+)", open(os.path.join(folder, f), encoding="utf-8").read(), re.M)
            if m: have.add(m.group(1))
    n = 0
    for doc in db.collection("reports").where("status", "==", "새로").stream():
        r = doc.to_dict()
        ts = r.get("createdAt")
        day = (ts.astimezone(KST) if ts else datetime.datetime.now(KST)).strftime("%Y-%m-%d")
        if doc.id not in have:
            title = safe_name(" ".join(x for x in [r.get("kind"), r.get("film") or r.get("page")] if x)) or "신고"
            name = f"{day} 사이트 신고 {title} {doc.id[:5]}.md"
            with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
                fh.write(note_text(r, doc.id, day))
            n += 1
        doc.reference.update({"status": "가져옴"})
    print(f"새 신고 {n}건 가져옴")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
