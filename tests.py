"""
Phase 5 — Testing suite
প্রতিবার কোড বদলের পর এই ফাইল চালান।
"""
import requests

BASE = "http://127.0.0.1:8000"

TESTS = [
    {"name": "Calculator", "message": "2 + 3 কত?", "expect": ["5"]},
    {"name": "Web search", "message": "২০২৬ সালে AI সাম্প্রতিক খবর?", "expect": []},
    {
        "name": "Excel creation",
        "message": 'এই ডেটা থেকে Excel বানাও: [{"পণ্য":"ল্যাপটপ","দাম":50000}]',
        "expect": ["outputs", ".xlsx"],
    },
    {"name": "Memory save", "message": "আমার নাম করিম, মনে রাখো", "expect": []},
    {"name": "Memory recall", "message": "আমার নাম কী?", "expect": ["করিম"]},
    {"name": "Complex multi-agent", "message": "AI চাকরির খবর খুঁজে Excel বানাও", "expect": [".xlsx"]},
    {"name": "Error handling", "message": "abc * xyz কত?", "expect": []},
]


def run():
    session = "test_session"
    user = "test_user"
    passed, failed = 0, 0

    for t in TESTS:
        print(f"\n🧪 {t['name']}")
        try:
            r = requests.post(
                f"{BASE}/chat",
                json={"message": t["message"], "session_id": session, "user_id": user},
                timeout=180,
            )
            if r.status_code != 200:
                print(f"  ❌ HTTP {r.status_code}")
                failed += 1
                continue
            reply = r.json().get("reply", "")
            print(f"  → {reply[:100]}...")

            missing = [kw for kw in t["expect"] if kw.lower() not in reply.lower()]
            if missing:
                print(f"  ❌ Missing: {missing}")
                failed += 1
            else:
                print("  ✅ Passed")
                passed += 1
        except Exception as e:
            print(f"  ❌ Exception: {e}")
            failed += 1

    print(f"\n{'='*40}")
    print(f"📊 {passed} passed, {failed} failed")
    print(f"{'='*40}")


if __name__ == "__main__":
    run()