"""M2 설명 품질 비교용 데이터 만들기: 같은 문항·오답·수준·모델에서 RAG 사용 vs 미사용.

사용법 (OPENAI_API_KEY 필요):
    python -m scripts.eval_m2 --cases 20 --level beginner
결과:
    eval_out/m2_blind.csv  채점자용 (A/B 순서 무작위, 방식 숨김)
    eval_out/m2_key.csv    방식 매핑 (채점 후 합칠 때만 열기)
채점 기준(설계안 08): 정확성 0~2, 오답 연관성 0~2, 출처 일치 0~2(RAG만, 별도 보고)
"""
import argparse
import csv
import json
import os
import random
import uuid
from pathlib import Path

os.environ.setdefault("APP_DB_PATH", str(Path("eval_out") / "eval.db"))

from fastapi.testclient import TestClient  # noqa: E402

from app import config  # noqa: E402
from app.main import create_app  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=20)
    ap.add_argument("--level", default="beginner", choices=["beginner", "intermediate"])
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if not config.OPENAI_API_KEY:
        raise SystemExit("OPENAI_API_KEY가 필요합니다")

    Path("eval_out").mkdir(exist_ok=True)
    client = TestClient(create_app())
    rnd = random.Random(args.seed)
    questions = json.loads((config.CONTENT_DIR / "questions.json").read_text(encoding="utf-8"))
    cases = [(q, c) for q in questions for c in q["choices"] if not c["correct"]]
    rnd.shuffle(cases)
    cases = cases[: args.cases]

    blind, key = [], []
    for i, (q, c) in enumerate(cases, 1):
        uid = f"eval-{uuid.uuid4().hex[:8]}"
        client.post("/users", json={"user_id": uid, "level": args.level})
        aid = uuid.uuid4().hex
        client.post("/attempts", json={"user_id": uid, "question_id": q["id"], "choice_id": c["id"],
                                       "attempt_id": aid, "purpose": q["purpose"]})
        outs = {}
        for mode in ("rag", "no_rag"):
            r = client.post("/ask", json={"user_id": uid, "attempt_id": aid, "level": args.level, "mode": mode}).json()
            outs[mode] = r
        order = ["rag", "no_rag"]
        rnd.shuffle(order)
        correct = next(x["text"] for x in q["choices"] if x["correct"])
        row = {"case": i, "question": q["stem"], "wrong_choice": c["text"], "answer": correct}
        for label, mode in zip("AB", order):
            r = outs[mode]
            row[f"{label}_status"] = r.get("status")
            row[f"{label}_explanation"] = r.get("explanation") or f"(보류: {r.get('reason')})"
            row[f"{label}_example"] = r.get("example") or ""
            row[f"{label}_sources"] = " | ".join(f"{x['doc_id']}: {x['quote']}" for x in r.get("citations", []))
            for k in ("accuracy_0_2", "relevance_0_2", "source_0_2"):
                row[f"{label}_{k}"] = ""
        blind.append(row)
        key.append({"case": i, "A": order[0], "B": order[1],
                    "rag_cost_usd": outs["rag"].get("cost_usd"), "no_rag_cost_usd": outs["no_rag"].get("cost_usd"),
                    "rag_latency_ms": outs["rag"].get("latency_ms"), "no_rag_latency_ms": outs["no_rag"].get("latency_ms")})
        print(f"[{i}/{len(cases)}] {q['id']} {c['text']}: rag={outs['rag'].get('status')} no_rag={outs['no_rag'].get('status')}")

    for name, rows in (("m2_blind.csv", blind), ("m2_key.csv", key)):
        with open(Path("eval_out") / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print("eval_out/m2_blind.csv, eval_out/m2_key.csv 생성 완료")


if __name__ == "__main__":
    main()
